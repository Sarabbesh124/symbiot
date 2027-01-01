import copy
import contextlib
import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pulp

from app.milp_solver import SolverInputError, api_client, main, solve


START = 1800000000
HOUR = 3600


def job(name, power, duration=HOUR, earliest=START, deadline=START + 4 * HOUR,
        priority=50, interruptible=False):
    return {"id": name, "name": name, "status": "pending", "rated_power_w": power,
            "duration_s": duration, "earliest_start_ts": earliest, "deadline_ts": deadline,
            "priority": priority, "interruptible": interruptible}


def inputs(jobs, prices=None, solar=None, limit=7):
    return {"schema_version": 1, "input_revision": "a" * 64, "jobs": jobs, "appliances": [],
            "settings": {"power_limit_w": limit, "currency": "INR",
                         "tariffs": prices if prices is not None else [{"start_ts": START, "end_ts": START + 4 * HOUR, "price_per_kwh": 6}],
                         "solar": solar if solar is not None else [{"start_ts": START, "end_ts": START + 4 * HOUR, "available_w": 0, "source": "simulation"}]}}


class MilpSolverTests(unittest.TestCase):
    def solve(self, snapshot, **kwargs):
        return solve(snapshot, START, START + 4 * HOUR, HOUR, **kwargs)

    def test_fan_pump_led_under_7_w_and_overlap(self):
        snapshot = inputs([job("fan", 3, duration=2 * HOUR), job("pump", 4), job("led", 4)])
        result = self.solve(snapshot)
        self.assertEqual(result["status"], "optimal")
        self.assertEqual({entry["job_id"] for entry in result["entries"]}, {"fan", "pump", "led"})
        self.assertTrue(all(entry["end_ts"] - entry["start_ts"] == next(j["duration_s"] for j in snapshot["jobs"] if j["id"] == entry["job_id"]) for entry in result["entries"]))
        for slot in range(4):
            t = START + slot * HOUR
            load = sum(next(j["rated_power_w"] for j in snapshot["jobs"] if j["id"] == e["job_id"]) for e in result["entries"] if e["start_ts"] <= t < e["end_ts"])
            self.assertLessEqual(load, 7)
        self.assertTrue(any(a["job_id"] != b["job_id"] and max(a["start_ts"], b["start_ts"]) < min(a["end_ts"], b["end_ts"]) for a in result["entries"] for b in result["entries"]))
        self.assertEqual(result["late_jobs"], [])

    def test_price_spike_and_solar_drop_change_schedule(self):
        prices = [{"start_ts": START, "end_ts": START + HOUR, "price_per_kwh": 20},
                  {"start_ts": START + HOUR, "end_ts": START + 4 * HOUR, "price_per_kwh": 2}]
        result = self.solve(inputs([job("fan", 4)], prices=prices))
        self.assertGreaterEqual(result["entries"][0]["start_ts"], START + HOUR)
        sunshine = [{"start_ts": START, "end_ts": START + HOUR, "available_w": 0, "source": "simulation"},
                    {"start_ts": START + HOUR, "end_ts": START + 2 * HOUR, "available_w": 4, "source": "simulation"},
                    {"start_ts": START + 2 * HOUR, "end_ts": START + 4 * HOUR, "available_w": 0, "source": "simulation"}]
        result = self.solve(inputs([job("led", 4)], solar=sunshine))
        self.assertEqual(result["entries"][0]["start_ts"], START + HOUR)
        self.assertAlmostEqual(result["energy_cost"], 0)
        dropped = copy.deepcopy(sunshine)
        dropped[1]["available_w"] = 0
        result = self.solve(inputs([job("led", 4)], solar=dropped))
        self.assertEqual(result["entries"][0]["start_ts"], START)
        self.assertAlmostEqual(result["energy_cost"], 0.024)

    def test_urgent_priority_prefers_earlier_completion(self):
        snapshot = inputs([job("ordinary", 7, priority=0), job("urgent", 7, priority=100)])
        result = self.solve(snapshot)
        starts = {entry["job_id"]: entry["start_ts"] for entry in result["entries"]}
        self.assertEqual(result["status"], "optimal")
        self.assertLess(starts["urgent"], starts["ordinary"])

    def test_interruptible_job_can_split_but_continuous_cannot(self):
        prices = [{"start_ts": START, "end_ts": START + HOUR, "price_per_kwh": 1},
                  {"start_ts": START + HOUR, "end_ts": START + 2 * HOUR, "price_per_kwh": 100},
                  {"start_ts": START + 2 * HOUR, "end_ts": START + 3 * HOUR, "price_per_kwh": 1},
                  {"start_ts": START + 3 * HOUR, "end_ts": START + 4 * HOUR, "price_per_kwh": 100}]
        snapshot = inputs([job("fan", 7, duration=2 * HOUR, interruptible=True)], prices=prices)
        result = self.solve(snapshot)
        self.assertEqual([(e["start_ts"], e["end_ts"]) for e in result["entries"]], [(START, START + HOUR), (START + 2 * HOUR, START + 3 * HOUR)])
        snapshot["jobs"][0]["interruptible"] = False
        result = self.solve(snapshot)
        self.assertEqual(len(result["entries"]), 1)
        self.assertEqual(result["entries"][0]["end_ts"] - result["entries"][0]["start_ts"], 2 * HOUR)

    def test_impossible_deadline_is_infeasible_or_explicitly_late(self):
        snapshot = inputs([job("urgent", 4, duration=2 * HOUR, deadline=START + HOUR)])
        self.assertEqual(self.solve(snapshot)["status"], "infeasible")
        late = self.solve(snapshot, allow_late=True)
        self.assertEqual(late["status"], "optimal_late")
        self.assertEqual(late["late_jobs"], [{"job_id": "urgent", "late_seconds": HOUR}])

    def test_infeasible_power_and_missing_coverage_are_distinct(self):
        self.assertEqual(self.solve(inputs([job("pump", 8)]))["status"], "infeasible")
        with self.assertRaisesRegex(SolverInputError, "Missing available_w"):
            self.solve(inputs([job("pump", 4)], solar=[]))
        with self.assertRaisesRegex(SolverInputError, "multiples"):
            self.solve(inputs([job("pump", 4, duration=HOUR + 1)]))

    def test_partial_interval_energy_price(self):
        prices = [{"start_ts": START, "end_ts": START + 1800, "price_per_kwh": 2},
                  {"start_ts": START + 1800, "end_ts": START + 4 * HOUR, "price_per_kwh": 4}]
        solar = [{"start_ts": START, "end_ts": START + 900, "available_w": 2, "source": "simulation"},
                 {"start_ts": START + 900, "end_ts": START + 4 * HOUR, "available_w": 0, "source": "simulation"}]
        result = solve(inputs([job("fan", 4, deadline=START + HOUR)], prices=prices, solar=solar), START, START + HOUR, HOUR)
        self.assertAlmostEqual(result["energy_cost"], 0.011)

    def test_time_limited_incumbent_is_not_reported_optimal(self):
        def stopped_with_incumbent(model, *args, **kwargs):
            model.status = pulp.LpStatusOptimal
            model.sol_status = pulp.LpSolutionIntegerFeasible
        with patch.object(pulp.LpProblem, "solve", stopped_with_incumbent):
            result = self.solve(inputs([job("fan", 4)]))
        self.assertEqual(result["status"], "not_solved")
        self.assertEqual(result["entries"], [])

    def test_http_client_uses_loopback_and_does_not_follow_redirects(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://example.com/")
                    self.end_headers()
                else:
                    payload = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = api_client(f"http://127.0.0.1:{server.server_port}")
            self.assertEqual(client("/check"), {"ok": True})
            with self.assertRaisesRegex(SolverInputError, "HTTP 302"):
                client("/redirect")
            with self.assertRaisesRegex(SolverInputError, "local HTTP"):
                api_client("https://example.com")
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_solver_submits_through_real_backend_validation_and_rejects_stale_revision(self):
        # Reuse the backend's isolated authenticated in-memory API fixture.
        import test_scheduling
        fixture = test_scheduling.SchedulingTests(methodName="test_auth_csrf_and_owner_isolation")
        fixture.setUp()
        try:
            settings = inputs([])["settings"]
            self.assertEqual(fixture.patch("/settings", settings).status_code, 200)
            for name, watts in (("fan", 3), ("pump", 4), ("led", 4)):
                appliance = fixture.appliance(name, watts, HOUR, START + 4 * HOUR)
                fixture.job(appliance, earliest=START)
            submitted = []

            def api(path, method="GET", payload=None, csrf=""):
                if method == "GET":
                    response = fixture.client.get(path)
                else:
                    submitted.append(payload)
                    response = fixture.client.post(path, json=payload, headers=fixture.headers)
                self.assertLess(response.status_code, 400, response.text)
                return response.json()

            out = io.StringIO()
            with patch("app.milp_solver.api_client", return_value=api), contextlib.redirect_stdout(out):
                status = main(["--start", str(START), "--end", str(START + 4 * HOUR), "--slot-seconds", str(HOUR), "--submit"])
            result = json.loads(out.getvalue())
            self.assertEqual(status, 0)
            self.assertEqual(result["status"], "optimal")
            self.assertEqual(result["projected_alerts"], [])
            self.assertEqual(submitted[0]["source"], "external")
            self.assertEqual(len(submitted[0]["entries"]), 3)
            self.assertIsNone(fixture.call(fixture.store.one, test_scheduling.select(test_scheduling.commands)))
            fixture.patch("/jobs/" + submitted[0]["entries"][0]["job_id"], {"priority": 42})
            self.assertEqual(fixture.post("/schedules", submitted[0]).status_code, 409)
        finally:
            fixture.tearDown()


if __name__ == "__main__":
    unittest.main()
