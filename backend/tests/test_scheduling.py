import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import AsyncMock

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.accounts import COOKIE
from app.config import Settings
from app.db import commands
from app.main import create_app


ORIGIN = "http://localhost:3000"
BASE = "/api/scheduling"


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        settings = Settings(_env_file=None, local_database_url="sqlite+aiosqlite:///:memory:",
                            mqtt_host="", encryption_key=Fernet.generate_key().decode(),
                            session_secret="test-" + "x" * 40)
        self.app = create_app(settings)
        self.app.state.provisioning.maintenance = AsyncMock()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.call = self.client.portal.call
        self.store = self.app.state.storage
        self.alice = self.call(self.store.identity, "https://issuer.test", "alice", "Alice", None)
        self.bob = self.call(self.store.identity, "https://issuer.test", "bob", "Bob", None)
        self.alice_session, self.alice_headers = self.make_session(self.alice)
        self.bob_session, self.bob_headers = self.make_session(self.bob)
        self.use_alice()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def make_session(self, owner):
        token = self.app.state.accounts.vault.seal({"access_token": "test", "expires_at": time.time() + 3600})
        raw = self.call(self.store.new_session, owner, token, 3600)
        csrf = self.call(self.store.session, raw)["csrf"]
        return raw, {"origin": ORIGIN, "x-csrf-token": csrf}

    def use_alice(self):
        self.client.cookies.set(COOKIE, self.alice_session)
        self.headers = self.alice_headers

    def use_bob(self):
        self.client.cookies.set(COOKIE, self.bob_session)
        self.headers = self.bob_headers

    def patch(self, path, body):
        return self.client.patch(BASE + path, json=body, headers=self.headers)

    def post(self, path, body):
        return self.client.post(BASE + path, json=body, headers=self.headers)

    def settings(self):
        return {"power_limit_w": 2000.0, "currency": "USD",
                "tariffs": [{"start_ts": 1000, "end_ts": 2000, "price_per_kwh": 0.2}],
                "solar": [{"start_ts": 1000, "end_ts": 2000, "available_w": 300.0, "source": "simulation"}]}

    def appliance(self, name="Appliance", power=1500.0, duration=1200, deadline=3600, interruptible=False):
        response = self.post("/appliances", {"name": name, "rated_power_w": power, "priority": 2,
                              "duration_s": duration, "deadline_ts": deadline, "interruptible": interruptible})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def job(self, appliance, earliest=1000):
        response = self.post("/jobs", {"appliance_id": appliance["id"], "earliest_start_ts": earliest})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_auth_csrf_and_owner_isolation(self):
        self.assertEqual(self.client.patch(BASE + "/settings", json=self.settings()).status_code, 403)
        appliance = self.appliance()
        job = self.job(appliance)
        self.use_bob()
        self.assertEqual(self.client.get(BASE + "/appliances").json(), [])
        self.assertEqual(self.client.get(BASE + "/jobs").json(), [])
        self.assertEqual(self.post("/jobs", {"appliance_id": appliance["id"], "earliest_start_ts": 1000}).status_code, 404)
        self.assertEqual(self.patch("/jobs/" + job["id"], {"priority": 3}).status_code, 404)
        self.client.cookies.clear()
        self.assertEqual(self.client.get(BASE + "/inputs").status_code, 401)

    def test_settings_validate_intervals_and_record_forecast_provenance(self):
        values = self.settings()
        self.assertEqual(self.patch("/settings", values).status_code, 200)
        self.assertEqual(self.client.get(BASE + "/settings").json()["solar"][0]["source"], "simulation")
        values["tariffs"].append({"start_ts": 1500, "end_ts": 2500, "price_per_kwh": 0.3})
        self.assertEqual(self.patch("/settings", values).status_code, 422)
        values = self.settings()
        values["solar"][0]["source"] = "actual"
        self.assertEqual(self.patch("/settings", values).status_code, 422)
        values = self.settings()
        values["power_limit_w"] = 0
        self.assertEqual(self.patch("/settings", values).status_code, 422)

    def test_job_snapshot_edit_cancel_and_status_transitions(self):
        appliance = self.appliance()
        job = self.job(appliance)
        changed = {"name": "Updated", "rated_power_w": 1200.0, "priority": 3,
                   "duration_s": 600, "deadline_ts": 4000, "interruptible": True}
        self.assertEqual(self.patch("/appliances/" + appliance["id"], changed).status_code, 200)
        self.assertEqual(self.client.get(BASE + "/jobs").json()[0]["rated_power_w"], 1500.0)
        self.assertEqual(self.patch("/jobs/" + job["id"], {"duration_s": 700}).json()["duration_s"], 700)
        self.assertEqual(self.patch("/jobs/" + job["id"], {"deadline_ts": 999}).status_code, 422)
        self.assertEqual(self.patch("/jobs/" + job["id"], {"status": "completed"}).status_code, 409)
        self.assertEqual(self.patch("/jobs/" + job["id"], {"status": "running"}).json()["status"], "running")
        self.assertEqual(self.patch("/jobs/" + job["id"], {"priority": 4}).status_code, 409)
        self.assertEqual(self.post("/jobs/" + job["id"] + "/cancel", {}).json()["status"], "cancelled")
        self.assertEqual(self.post("/jobs/" + job["id"] + "/cancel", {}).json()["status"], "cancelled")
        self.assertEqual(self.patch("/jobs/" + job["id"], {"status": "completed"}).status_code, 409)

    def test_external_schedule_alerts_stale_revision_and_provenance(self):
        self.assertEqual(self.patch("/settings", self.settings()).status_code, 200)
        first = self.job(self.appliance("First", 1500, 1200, 3600))
        second = self.job(self.appliance("Second", 1000, 1800, 3600))
        inputs = self.client.get(BASE + "/inputs").json()
        self.assertEqual(inputs["schema_version"], 1)
        body = {"input_revision": inputs["input_revision"], "source": "simulation", "entries": [
            {"job_id": first["id"], "start_ts": 1000, "end_ts": 2200},
            {"job_id": second["id"], "start_ts": 1900, "end_ts": 3700}]}
        response = self.post("/schedules", body)
        self.assertEqual(response.status_code, 201, response.text)
        schedule = response.json()
        self.assertIsNone(self.call(self.store.one, select(commands)))
        self.assertEqual({item["type"] for item in schedule["alerts"]}, {"deadline_violation", "power_limit"})
        self.assertTrue(all(item["basis"] == "planned" for item in schedule["alerts"]))
        self.assertEqual(self.client.get(BASE + "/schedules/" + schedule["id"]).json()["source"], "simulation")
        alerts = self.client.get(BASE + "/alerts").json()
        self.assertEqual(alerts["schedule_source"], "simulation")
        self.assertFalse(alerts["schedule_stale"])
        self.assertEqual(self.patch("/jobs/" + first["id"], {"priority": 5}).status_code, 200)
        self.assertEqual(self.post("/schedules", body).status_code, 409)
        alerts = self.client.get(BASE + "/alerts").json()
        self.assertTrue(alerts["schedule_stale"])
        self.assertFalse(any(item["basis"] == "planned" for item in alerts["alerts"]))
        self.use_bob()
        self.assertEqual(self.client.get(BASE + "/schedules/" + schedule["id"]).status_code, 404)

    def test_schedule_validation_and_deadline_alerts(self):
        self.assertEqual(self.patch("/settings", self.settings()).status_code, 200)
        job = self.job(self.appliance(duration=1200, deadline=3600))
        rev = self.client.get(BASE + "/inputs").json()["input_revision"]
        body = {"input_revision": rev, "source": "external", "entries": [
            {"job_id": job["id"], "start_ts": 1000, "end_ts": 1500},
            {"job_id": job["id"], "start_ts": 1500, "end_ts": 2200}]}
        self.assertEqual(self.post("/schedules", body).status_code, 422)  # non-interruptible
        body["entries"] = [{"job_id": job["id"], "start_ts": 999, "end_ts": 2199}]
        self.assertEqual(self.post("/schedules", body).status_code, 422)
        body["entries"] = [{"job_id": job["id"], "start_ts": 1000, "end_ts": 1100}]
        self.assertEqual(self.post("/schedules", body).status_code, 422)
        self.assertTrue(any(alert["type"] == "deadline_expired" for alert in self.client.get(BASE + "/alerts").json()["alerts"]))

    def test_interruptible_segments_and_early_deadline_projection(self):
        self.assertEqual(self.patch("/settings", self.settings()).status_code, 200)
        now = int(time.time())
        job = self.job(self.appliance(duration=1200, deadline=now + 600, interruptible=True), earliest=now)
        alert_types = {alert["type"] for alert in self.client.get(BASE + "/alerts").json()["alerts"]}
        self.assertIn("deadline_unachievable", alert_types)
        rev = self.client.get(BASE + "/inputs").json()["input_revision"]
        body = {"input_revision": rev, "source": "external", "entries": [
            {"job_id": job["id"], "start_ts": now, "end_ts": now + 600},
            {"job_id": job["id"], "start_ts": now + 500, "end_ts": now + 1100}]}
        self.assertEqual(self.post("/schedules", body).status_code, 422)  # overlapping segments
        body["entries"][1] = {"job_id": job["id"], "start_ts": now + 600, "end_ts": now + 1200}
        self.assertEqual(self.post("/schedules", body).status_code, 201)


class SchedulingMigrationTests(unittest.TestCase):
    def test_upgrade_existing_0002_database_preserves_devices_and_adds_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "migration.db"
            env = {**os.environ, "SYMBIOT_STORAGE_MODE": "local",
                   "SYMBIOT_LOCAL_DATABASE_URL": "sqlite+aiosqlite:///" + path.as_posix()}
            backend = Path(__file__).parents[1]
            initial = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0002_project_capabilities"],
                                     cwd=backend, env=env, capture_output=True, text=True)
            self.assertEqual(initial.returncode, 0, initial.stderr)
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("INSERT INTO devices (id, owner, name, board, lifecycle, version, created_at, targets) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                   ("test-device", "owner", "Existing", "esp32", "waiting", 1, 1, "[]"))
                connection.commit()
            result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                                    cwd=backend, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("SELECT name FROM devices WHERE id = ?", ("test-device",)).fetchone()[0], "Existing")
                self.assertEqual(connection.execute("SELECT version_num FROM alembic_version").fetchone()[0], "0003_scheduling")
                found = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                self.assertTrue({"scheduling_settings", "scheduling_appliances", "scheduling_jobs", "scheduling_schedules"} <= found)


if __name__ == "__main__":
    unittest.main()
