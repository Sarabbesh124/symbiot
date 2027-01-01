import asyncio
import json
import os
from pathlib import Path
import subprocess
import sqlite3
import ssl
import sys
import tempfile
import time
import unittest
from contextlib import closing
import uuid
import datetime
from urllib.parse import parse_qs, urlsplit
import base64
import hashlib
import jwt
import httpx2
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from cryptography.fernet import Fernet
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
from sqlalchemy import insert, select, update, text
from starlette.responses import RedirectResponse
from starlette.websockets import WebSocketDisconnect

from app.accounts import COOKIE
from app.bridge import Bridge, Hub
import aiomqtt
from app.broker_admin import BrokerError, HiveMQAdmin
from app.config import Settings
from app.db import commands, credentials, devices, events, sessions, metadata
from app.main import create_app
from app.secrets import digest

ORIGIN = "http://localhost:3000"


class FakeAdmin:
    configured = True

    def __init__(self):
        self.provision = AsyncMock(side_effect=self.issue)
        self.cleanup = AsyncMock()
        self.preflight = AsyncMock()
        self.close = AsyncMock()

    async def issue(self, device, username, password, refs, journal):
        refs.update(role="123", permissions=["1", "2", "3"], credential=username)
        await journal(refs)
        return refs


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        ca = Path(self.temp.name) / "test-ca.pem"
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test Only CA")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(key, hashes.SHA256())
        ca.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        self.settings = Settings(_env_file=None, local_database_url="sqlite+aiosqlite:///" + (Path(self.temp.name) / "test.db").as_posix(),
            encryption_key=Fernet.generate_key().decode(), session_secret="test-" + "x" * 40,
            mqtt_host="", broker_root_ca_file=str(ca), api_root_ca_file=str(ca),
            oidc_issuer="https://login.example/", oidc_metadata_url="https://login.example/.well-known/openid-configuration",
            oidc_client_id="test-client", oidc_client_secret="test-only", public_api_url="https://api.example")
        self.admin = FakeAdmin()
        self.app = create_app(self.settings, self.admin)
        async def prepare():
            async with self.app.state.storage.engine.begin() as connection:
                await connection.run_sync(metadata.create_all)
                await connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
                await connection.execute(text("INSERT INTO alembic_version VALUES ('0003_scheduling')"))
            await self.app.state.storage.engine.dispose()
        asyncio.run(prepare())
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.store = self.app.state.storage
        self.call = self.client.portal.call
        self.owner = self.call(self.store.identity, "https://login.example/", "alice", "Alice", "alice@example.test")
        self.other = self.call(self.store.identity, "https://login.example/", "bob", "Bob", "bob@example.test")
        self.raw = self.session_for(self.owner)
        self.other_raw = self.session_for(self.other)
        self.client.cookies.set(COOKIE, self.raw)
        self.csrf = self.call(self.store.session, self.raw)["csrf"]
        self.headers = {"origin": ORIGIN, "x-csrf-token": self.csrf}
        # No real broker is contacted; configuration gating remains independently tested.
        self.app.state.provisioning.configured = lambda: True
        self.settings.mqtt_host = "cluster.example.test"

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def session_for(self, owner, expires=None):
        cipher = self.app.state.accounts.vault.seal({"access_token": "test-only", "expires_at": expires or time.time() + 3600})
        return self.call(self.store.new_session, owner, cipher, 3600)

    def post(self, path, body=None):
        return self.client.post(path, headers=self.headers, json=body) if body is not None else self.client.post(path, headers=self.headers)

    def create(self):
        response = self.post("/api/devices", {"name": "Greenhouse", "board": "esp32"})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def claim_fixture(self, device):
        # Test-only access to synthetic material keeps claim/telemetry tests
        # independent of the deliberately disabled HTTP delivery endpoint.
        row = self.call(self.store.credential_rows, device["id"])[0]
        token = self.app.state.provisioning.vault.open(row["secret_cipher"])["claim_token"]
        response = self.client.post("/api/device/claim", json={"device_id": device["id"], "token": token})
        self.assertEqual(response.status_code, 200)
        return {"claim_token": token}

    def setup_device(self):
        device = self.create()
        setup = self.claim_fixture(device)
        self.manifest(device)
        return device, setup

    def manifest(self, device, channels=None):
        packet = {"device_id": device["id"], "ts": int(time.time()), "capabilities": {
            "board": "test-board", "firmware": "test-only", "channels": channels if channels is not None else {
                "v0": {"label": "Test input", "direction": "input", "type": "number"},
                "relay_1": {"label": "Test output", "direction": "output", "type": "integer", "minimum": 0, "maximum": 1}}}}
        self.call(self.app.state.bridge.handle, f"symbiot/{device['id']}/telemetry", json.dumps(packet).encode())

    def telemetry(self, device, **extra):
        packet = {"device_id": device["id"], "ts": int(time.time()), "data": {"v0": 4.25}, **extra}
        self.call(self.app.state.bridge.handle, f"symbiot/{device['id']}/telemetry", json.dumps(packet).encode())
        return packet

    def test_profile_is_cookie_authenticated_and_contains_no_provider_tokens(self):
        response = self.client.get("/auth/session")
        self.assertEqual(response.json()["user"]["name"], "Alice")
        self.assertNotIn("access_token", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_chunked_oversize_request_is_bounded(self):
        response = self.client.post("/api/devices", headers=self.headers, content=(b"x" * 4096 for _ in range(10)))
        self.assertEqual(response.status_code, 413)

    def test_management_preflight_failure_creates_no_orphan_registration(self):
        self.admin.preflight.side_effect = BrokerError("unsupported cluster")
        self.assertEqual(self.post("/api/devices", {"name": "No orphan"}).status_code, 503)
        self.assertEqual(self.call(self.store.list_devices, self.owner), [])

    def test_csrf_and_foreign_origins_are_rejected(self):
        self.assertEqual(self.client.post("/api/devices", json={"name": "No csrf"}).status_code, 403)
        self.assertEqual(self.client.post("/api/devices", headers={**self.headers, "origin": "https://evil.example"}, json={"name": "Wrong origin"}).status_code, 403)

    def test_logout_invalidates_database_session(self):
        self.assertEqual(self.post("/auth/logout").status_code, 200)
        self.assertIsNone(self.call(self.store.session, self.raw))
        self.client.cookies.set(COOKIE, self.raw)
        self.assertEqual(self.client.get("/api/devices").status_code, 401)

    def test_expired_session_cannot_read_or_subscribe(self):
        self.call(self.store.execute, update(sessions).where(sessions.c.id == digest(self.raw)).values(expires_at=1))
        self.assertEqual(self.client.get("/api/devices").status_code, 401)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/ws", headers={"origin": ORIGIN}):
                pass

    def test_oidc_callback_creates_rotated_httponly_session(self):
        token = {"access_token": "private-access-token", "refresh_token": "private-refresh-token", "expires_at": time.time() + 3600,
            "userinfo": {"iss": "https://login.example/", "sub": "new-maker", "name": "New Maker", "email": "new@example.test"}}
        with patch.object(self.app.state.accounts.oauth.identity, "authorize_access_token", new=AsyncMock(return_value=token)):
            response = self.client.get("/auth/callback?code=test-only&state=test-only", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn("HttpOnly", response.headers["set-cookie"])
        self.assertNotIn("private-access", response.headers["set-cookie"])
        self.assertIsNone(self.call(self.store.session, self.raw))

    def test_login_uses_supported_provider_signup_flow(self):
        mock = AsyncMock(return_value=RedirectResponse("https://login.example/authorize"))
        with patch.object(self.app.state.accounts.oauth.identity, "authorize_redirect", new=mock):
            response = self.client.get("/auth/login?signup=true", follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        self.assertEqual(mock.call_args.kwargs["screen_hint"], "signup")

    def test_authlib_full_oidc_roundtrip_checks_pkce_nonce_and_signed_id_token(self):
        key = ec.generate_private_key(ec.SECP256R1())
        jwk = jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
        jwk.update(kid="test-key", use="sig", alg="ES256")
        authorization = {}
        def provider(request):
            path = request.url.path
            if path.endswith("openid-configuration"):
                return httpx2.Response(200, json={"issuer": "https://login.example/", "authorization_endpoint": "https://login.example/authorize", "token_endpoint": "https://login.example/token", "jwks_uri": "https://login.example/jwks", "id_token_signing_alg_values_supported": ["ES256"]})
            if path == "/jwks": return httpx2.Response(200, json={"keys": [jwk]})
            if path == "/token":
                form = parse_qs(request.content.decode())
                challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode()).digest()).rstrip(b"=").decode()
                self.assertEqual(challenge, authorization["code_challenge"][0])
                self.assertEqual(form["client_id"], ["test-client"])
                now = int(time.time())
                token = jwt.encode({"iss": "https://login.example/", "aud": "test-client", "sub": "oidc-roundtrip", "nonce": authorization["nonce"][0], "iat": now, "exp": now + 300}, key, algorithm="ES256", headers={"kid": "test-key"})
                return httpx2.Response(200, json={"access_token": "test-access", "token_type": "Bearer", "expires_in": 300, "id_token": token})
            return httpx2.Response(404)
        self.app.state.accounts.oauth.identity.client_kwargs["transport"] = httpx2.MockTransport(provider)
        login = self.client.get("/auth/login", follow_redirects=False)
        self.assertEqual(login.status_code, 302, login.text)
        authorization.update(parse_qs(urlsplit(login.headers["location"]).query))
        self.assertEqual(authorization["code_challenge_method"], ["S256"])
        callback = self.client.get("/auth/callback", params={"code": "test-code", "state": authorization["state"][0]}, follow_redirects=False)
        self.assertEqual(callback.status_code, 303)
        self.assertNotIn("failed", callback.headers["location"])
        self.assertEqual(self.client.get("/auth/session").json()["user"]["name"], "Maker")

    def test_expired_access_token_refresh_is_server_side(self):
        raw = self.call(self.store.new_session, self.owner, self.app.state.accounts.vault.seal({"access_token": "old", "refresh_token": "refresh", "expires_at": 1}), 3600)
        refreshed = {"access_token": "new-private-token", "refresh_token": "rotated-refresh", "expires_at": time.time() + 3600}
        with patch.object(self.app.state.accounts.oauth.identity, "load_server_metadata", new=AsyncMock(return_value={"token_endpoint": "https://login.example/token"})):
            with patch("app.accounts.AsyncOAuth2Client.refresh_token", new=AsyncMock(return_value=refreshed)):
                row = self.call(self.app.state.accounts.authenticate, raw)
        self.assertEqual(self.app.state.accounts.vault.open(row["token_cipher"])["access_token"], "old")
        stored = self.call(self.store.session, raw)
        self.assertEqual(self.app.state.accounts.vault.open(stored["token_cipher"])["access_token"], "new-private-token")

    def test_device_registration_is_persistent_and_secrets_are_not_in_listing(self):
        device = self.create()
        self.assertEqual(self.call(self.store.device, device["id"])["owner"], self.owner)
        listing = self.client.get("/api/devices").json()
        self.assertEqual(listing["devices"][0]["name"], "Greenhouse")
        self.assertNotIn("secret_cipher", json.dumps(listing))
        self.assertNotIn("mqtt_password", json.dumps(listing))

    def test_claim_retry_does_not_change_owner(self):
        device, setup = self.setup_device()
        self.assertEqual(self.call(self.store.device, device["id"])["owner"], self.owner)
        bad = self.client.post("/api/device/claim", json={"device_id": device["id"], "token": "x" * 43})
        self.assertEqual(bad.status_code, 401)
        # A lost HTTPS response can be retried until first telemetry consumes the capability.
        good = self.client.post("/api/device/claim", json={"device_id": device["id"], "token": setup["claim_token"]})
        self.assertEqual(good.status_code, 200)
        self.telemetry(device)
        self.assertEqual(self.client.post("/api/device/claim", json={"device_id": device["id"], "token": setup["claim_token"]}).status_code, 401)

    def test_setup_fails_closed_without_consuming_material(self):
        self.settings.mqtt_port = 9883
        self.settings.mqtt_topic_prefix = "factory_lab-1"
        device = self.create()
        before = self.call(self.store.credential_rows, device["id"])[0]
        with patch.object(self.app.state.provisioning.vault, "open", side_effect=AssertionError("setup must not decrypt material")):
            for _ in range(2):
                response = self.post(f"/api/devices/{device['id']}/setup")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"detail": "Device setup is unavailable: no trusted device-delivery channel is configured"})
                self.assertEqual(response.headers["cache-control"], "no-store")
        after = self.call(self.store.credential_rows, device["id"])[0]
        for key in ("secret_cipher", "claim_hash", "claim_expires", "revealed", "state"):
            self.assertTrue(before[key] == after[key], f"{key} changed")
        listing = self.client.get("/api/devices").json()
        self.assertEqual(listing["mqtt_port"], 9883)
        self.assertEqual(listing["mqtt_topic_prefix"], "factory_lab-1")
        self.assertEqual(listing["devices"][0]["id"], device["id"])
        self.assertEqual(self.client.post(f"/api/devices/{device['id']}/setup").status_code, 403)
        self.client.cookies.clear()
        self.assertEqual(self.client.post(f"/api/devices/{device['id']}/setup", headers=self.headers).status_code, 401)

    def test_cross_user_device_apis_and_setup_are_isolated(self):
        device = self.create()
        self.client.cookies.set(COOKIE, self.other_raw)
        headers = {"origin": ORIGIN, "x-csrf-token": self.call(self.store.session, self.other_raw)["csrf"]}
        self.assertEqual(self.client.get("/api/devices").json()["devices"], [])
        for path in [f"/api/devices/{device['id']}", f"/api/devices/{device['id']}/history"]:
            self.assertEqual(self.client.get(path).status_code, 404)
        for action in ["setup", "rotate", "revoke", "commands"]:
            response = self.client.post(f"/api/devices/{device['id']}/{action}", headers=headers, json={"target": "relay_1", "state": 1})
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.delete(f"/api/devices/{device['id']}", headers=headers).status_code, 404)

    def test_partial_provisioning_failure_cleans_up_and_never_releases_secret(self):
        self.admin.provision.side_effect = BrokerError("test interruption")
        response = self.post("/api/devices", {"name": "Failure"})
        self.assertEqual(response.status_code, 503)
        self.admin.cleanup.assert_awaited()
        device = self.call(self.store.list_devices, self.owner)[0]
        self.assertEqual(device["lifecycle"], "provision_failed")
        self.assertIsNone(self.call(self.store.credential_rows, device["id"])[0]["secret_cipher"])

    def test_revocation_blocks_ingestion_even_when_broker_cleanup_fails(self):
        device, _ = self.setup_device()
        self.admin.cleanup.side_effect = BrokerError("offline")
        self.assertEqual(self.post(f"/api/devices/{device['id']}/revoke").json()["status"], "cleanup_pending")
        self.telemetry(device)
        self.assertEqual(self.call(self.store.history, self.owner, device["id"], 50), [])
        self.assertEqual(self.call(self.store.device, device["id"])["lifecycle"], "revoked")

    def test_pending_cleanup_recovers_after_broker_restoration(self):
        device, _ = self.setup_device()
        self.admin.cleanup.side_effect = BrokerError("offline")
        self.post(f"/api/devices/{device['id']}/revoke")
        self.admin.cleanup.side_effect = None
        self.call(self.app.state.provisioning.recover_once)
        self.assertTrue(all(row["state"] == "revoked" for row in self.call(self.store.credential_rows, device["id"])))

    def test_expired_unclaimed_setup_is_revoked_by_recovery(self):
        device = self.create()
        self.call(self.store.execute, update(credentials).where(credentials.c.device_id == device["id"]).values(claim_expires=1))
        self.call(self.app.state.provisioning.recover_once)
        self.assertEqual(self.call(self.store.device, device["id"])["lifecycle"], "provision_failed")
        self.assertIsNone(self.call(self.store.credential_rows, device["id"])[0]["secret_cipher"])

    def test_tls_port_parses_from_actual_environment_file(self):
        path = Path(self.temp.name) / "settings.env"
        path.write_text("SYMBIOT_MQTT_PORT=8883\n")
        self.assertEqual(Settings(_env_file=path).mqtt_port, 8883)

    def test_rotation_cleans_old_credentials_before_issuing_new(self):
        device, _ = self.setup_device()
        response = self.post(f"/api/devices/{device['id']}/rotate")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["version"], 2)
        rows = self.call(self.store.credential_rows, device["id"])
        self.assertEqual({row["state"] for row in rows}, {"revoked", "active"})

    def test_delete_purges_history_and_credentials_after_cleanup(self):
        device, _ = self.setup_device()
        self.telemetry(device)
        response = self.client.delete(f"/api/devices/{device['id']}", headers=self.headers)
        self.assertEqual(response.json()["status"], "deleted")
        self.assertIsNone(self.call(self.store.device, device["id"]))
        self.assertEqual(self.call(self.store.credential_rows, device["id"]), [])
        self.assertEqual(self.call(self.store.history, self.owner, device["id"], 10), [])

    def test_telemetry_persists_before_owner_scoped_live_delivery(self):
        device, _ = self.setup_device()
        with self.client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
            self.assertEqual(ws.receive_json()["type"], "ready")
            bob = self.call(self.app.state.hub.attach, self.other)
            self.telemetry(device)
            self.assertEqual(ws.receive_json()["device_id"], device["id"])
            self.assertTrue(bob.empty())
            self.assertEqual(len(self.call(self.store.history, self.owner, device["id"], 10)), 1)

    def test_invalid_unclaimed_retained_mismatched_and_stale_packets_are_rejected(self):
        device = self.create()
        self.telemetry(device)
        self.assertEqual(self.call(self.store.history, self.owner, device["id"], 10), [])
        self.claim_fixture(device)
        self.manifest(device)
        for payload, retained in [(b"invalid", False), (json.dumps({"device_id": "wrong", "ts": int(time.time()), "data": {"v0": 1}}).encode(), False), (json.dumps({"device_id": device["id"], "ts": 1, "data": {"v0": 1}}).encode(), False), (json.dumps({"device_id": device["id"], "ts": int(time.time()), "data": {"v0": True}}).encode(), False), (json.dumps({"device_id": device["id"], "ts": int(time.time()), "data": {"v0": 1}}).encode(), True)]:
            self.call(self.app.state.bridge.handle, f"symbiot/{device['id']}/telemetry", payload, retained)
        self.assertEqual(self.call(self.store.history, self.owner, device["id"], 10), [])

    def test_command_ids_delivery_ack_correlation_and_duplicate_request(self):
        device, _ = self.setup_device()
        bridge = self.app.state.bridge
        bridge.connected = True; bridge.client = SimpleNamespace(publish=AsyncMock())
        self.telemetry(device)
        request_id = str(uuid.uuid4())
        body = {"request_id": request_id, "target": "relay_1", "state": 1}
        response = self.post(f"/api/devices/{device['id']}/commands", body)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["status"], "published")
        wire = json.loads(bridge.client.publish.call_args.args[1])
        self.assertEqual(wire["command_id"], request_id)
        self.assertEqual(bridge.client.publish.call_args.kwargs, {"qos": 1, "retain": False})
        self.post(f"/api/devices/{device['id']}/commands", body)
        bridge.client.publish.assert_awaited_once()
        self.telemetry(device, ack={"command_id": request_id, "target": "relay_1", "state": 1, "result": "applied"})
        row = self.call(self.store.one, select(commands).where(commands.c.id == request_id))
        self.assertEqual(row["status"], "acknowledged")
        self.assertEqual(self.post(f"/api/devices/{device['id']}/commands", {**body, "state": 0}).status_code, 409)

    def test_expired_or_wrong_ack_cannot_confirm_command(self):
        device, _ = self.setup_device()
        bridge = self.app.state.bridge; bridge.connected = True; bridge.client = SimpleNamespace(publish=AsyncMock())
        self.telemetry(device)
        result = self.post(f"/api/devices/{device['id']}/commands", {"target": "relay_1", "state": 1}).json()
        self.telemetry(device, ack={"command_id": result["id"], "target": "relay_1", "state": 0, "result": "applied"})
        self.assertEqual(self.call(self.store.one, select(commands).where(commands.c.id == result["id"]))["status"], "published")
        self.call(self.store.execute, update(commands).where(commands.c.id == result["id"]).values(expires_at=int(time.time()) - 1))
        self.telemetry(device, ack={"command_id": result["id"], "target": "relay_1", "state": 1, "result": "applied"})
        self.assertEqual(self.call(self.store.one, select(commands).where(commands.c.id == result["id"]))["status"], "expired")

    def test_retained_online_and_reconnect_do_not_allow_stale_commands(self):
        device, _ = self.setup_device()
        bridge = self.app.state.bridge; bridge.connected = True
        bridge.last_seen.clear()
        self.call(bridge.handle, f"symbiot/{device['id']}/status", b"online", True)
        self.assertEqual(bridge.status(device["id"]), "unknown")
        self.telemetry(device)
        bridge.last_seen.clear()
        self.assertEqual(bridge.status(device["id"]), "unknown")

    def test_storage_failure_does_not_broadcast(self):
        device, _ = self.setup_device()
        queue = self.call(self.app.state.hub.attach, self.owner)
        with patch.object(self.store, "ingest", new=AsyncMock(side_effect=RuntimeError("database unavailable"))):
            with self.assertRaises(RuntimeError): self.telemetry(device)
        self.assertTrue(queue.empty())

    def test_slow_subscriber_is_closed_explicitly(self):
        queue = self.call(self.app.state.hub.attach, self.owner)
        for _ in range(101): self.app.state.hub.broadcast(self.owner, {"type": "telemetry"})
        self.assertEqual(queue.get_nowait()["type"], "overflow")

    def test_websocket_foreign_origin_is_rejected(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/ws", headers={"origin": "https://evil.example"}): pass

    def test_registration_has_no_assumed_channels_and_accepts_other_board_models(self):
        device = self.post("/api/devices", {"name": "Existing project", "board": "ESP32-S3"}).json()
        self.assertEqual(device["board"], "ESP32-S3")
        self.assertEqual(device["targets"], [])
        self.assertIsNone(device["capabilities"])
        self.assertIsNone(device["telemetry"])

    def test_project_declared_types_and_limits_replace_binary_output_assumptions(self):
        device, _ = self.setup_device()
        self.manifest(device, {
            "position": {"label": "Position", "direction": "output", "type": "number", "minimum": -10, "maximum": 90},
            "mode": {"label": "Operating mode", "direction": "output", "type": "enum", "options": ["idle", "run"]},
            "enabled": {"label": "Enabled", "direction": "output", "type": "boolean"},
            "message": {"label": "Message", "direction": "input", "type": "string"}})
        bridge = self.app.state.bridge
        bridge.connected = True; bridge.client = SimpleNamespace(publish=AsyncMock())
        for target, value in [("position", 37.5), ("mode", "run"), ("enabled", True)]:
            bridge.command_times.clear()
            response = self.post(f"/api/devices/{device['id']}/commands", {"target": target, "state": value})
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["state"], value)
            self.assertIs(type(response.json()["state"]), type(value))
        for target, value in [("position", 100), ("position", True), ("mode", "unknown"), ("enabled", 1), ("message", "write")]:
            bridge.command_times.clear()
            self.assertEqual(self.post(f"/api/devices/{device['id']}/commands", {"target": target, "state": value}).status_code, 422)
        bridge.client.publish.assert_awaited()
        self.assertEqual(bridge.client.publish.await_count, 3)

    def test_manifest_required_before_readings_and_no_values_generated(self):
        device = self.create()
        self.claim_fixture(device)
        self.telemetry(device)
        self.assertIsNone(self.call(self.store.device, device["id"])["telemetry"])
        self.manifest(device, {})
        self.telemetry(device, data={})
        stored = self.call(self.store.device, device["id"])
        self.assertEqual(stored["telemetry"]["data"], {})
        self.assertEqual(stored["targets"], [])

    def test_shared_view_and_control_and_revocation(self):
        device, _ = self.setup_device()
        bridge = self.app.state.bridge
        bridge.connected = True; bridge.client = SimpleNamespace(publish=AsyncMock())
        share = self.post(f"/api/devices/{device['id']}/members", {"user_id": self.other, "role": "viewer"})
        self.assertEqual(share.status_code, 200, share.text)
        bob_headers = {"origin": ORIGIN, "x-csrf-token": self.call(self.store.session, self.other_raw)["csrf"]}
        self.client.cookies.set(COOKIE, self.other_raw)
        self.assertEqual(self.client.get(f"/api/devices/{device['id']}").json()["device"]["access_role"], "viewer")
        self.assertEqual(self.client.get("/api/devices").json()["devices"][0]["id"], device["id"])
        body = {"target": "relay_1", "state": 1}
        self.assertEqual(self.client.post(f"/api/devices/{device['id']}/commands", headers=bob_headers, json=body).status_code, 403)
        self.assertEqual(self.client.post(f"/api/devices/{device['id']}/revoke", headers=bob_headers).status_code, 404)
        self.assertEqual(self.client.get(f"/api/devices/{device['id']}/members").status_code, 404)
        self.client.cookies.set(COOKIE, self.raw)
        self.post(f"/api/devices/{device['id']}/members", {"user_id": self.other, "role": "controller"})
        with self.client.websocket_connect("/ws", headers={"origin": ORIGIN}) as alice:
            self.assertEqual(alice.receive_json()["type"], "ready")
            self.client.cookies.set(COOKIE, self.other_raw)
            with self.client.websocket_connect("/ws", headers={"origin": ORIGIN}) as bob:
                self.assertEqual(bob.receive_json()["type"], "ready")
                response = self.client.post(f"/api/devices/{device['id']}/commands", headers=bob_headers, json=body)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(alice.receive_json()["type"], "command")
                self.assertEqual(bob.receive_json()["type"], "command")
                self.client.cookies.set(COOKIE, self.raw)
                self.assertEqual(self.client.delete(f"/api/devices/{device['id']}/members/{self.other}", headers=self.headers).status_code, 200)
                self.assertEqual(bob.receive_json()["type"], "access_removed")
        self.client.cookies.set(COOKIE, self.other_raw)
        self.assertEqual(self.client.get(f"/api/devices/{device['id']}").status_code, 404)
        self.assertEqual(self.client.post(f"/api/devices/{device['id']}/commands", headers=bob_headers, json=body).status_code, 404)

    def test_manifest_and_readings_are_sent_to_shared_accounts(self):
        device, _ = self.setup_device()
        self.post(f"/api/devices/{device['id']}/members", {"user_id": self.other, "role": "viewer"})
        queue = self.call(self.app.state.hub.attach, self.other)
        self.manifest(device, {"label": {"label": "Project status", "direction": "input", "type": "string"}})
        self.assertEqual(queue.get_nowait()["type"], "capabilities")
        self.telemetry(device, data={"label": "ready"})
        self.assertEqual(queue.get_nowait()["payload"]["data"], {"label": "ready"})
        self.telemetry(device, data={"undeclared": 9})
        self.assertTrue(queue.empty())

    def test_numeric_ack_representation_is_equivalent_but_boolean_is_distinct(self):
        device, _ = self.setup_device()
        self.manifest(device, {"setpoint": {"label": "Setpoint", "direction": "output", "type": "number"}})
        bridge = self.app.state.bridge
        bridge.connected = True; bridge.client = SimpleNamespace(publish=AsyncMock())
        response = self.post(f"/api/devices/{device['id']}/commands", {"target": "setpoint", "state": 1.0})
        self.assertEqual(response.status_code, 202)
        command_id = response.json()["id"]
        self.telemetry(device, data={}, ack={"command_id": command_id, "target": "setpoint", "state": True, "result": "applied"})
        self.assertEqual(self.call(self.store.one, select(commands).where(commands.c.id == command_id))["status"], "published")
        self.telemetry(device, data={}, ack={"command_id": command_id, "target": "setpoint", "state": 1, "result": "applied"})
        self.assertEqual(self.call(self.store.one, select(commands).where(commands.c.id == command_id))["status"], "acknowledged")


class PublicPreviewTests(unittest.TestCase):
    def settings(self, **changes):
        changes.setdefault("local_database_url", "sqlite+aiosqlite:///:memory:")
        return Settings(_env_file=None, https_only=True, frontend_url="https://preview.example", public_api_url="https://preview.example",
            session_secret="preview-test-" + "x" * 40, encryption_key=Fernet.generate_key().decode(), **changes)

    def test_https_preview_keeps_local_storage_and_secure_oauth_cookie(self):
        from starlette.middleware.sessions import SessionMiddleware
        settings = self.settings()
        self.assertEqual(settings.storage_mode, "local")
        app = create_app(settings)
        middleware = next(item for item in app.user_middleware if item.cls is SessionMiddleware)
        self.assertTrue(middleware.kwargs["https_only"])
        with TestClient(app, base_url="https://preview.example") as client:
            response = client.get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["x-frame-options"], "DENY")
            self.assertEqual(client.get("/health", headers={"host": "untrusted.example"}).status_code, 400)
            self.assertFalse(client.get("/auth/session").json()["login_available"])

    def test_combined_site_preserves_api_routes_and_does_not_serve_private_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "frontend" / "out"
            output.mkdir(parents=True)
            (output / "index.html").write_text("<h1>Public preview</h1>")
            (root / "private.txt").write_text("private-test-fixture")
            settings = self.settings(serve_frontend=True, local_database_url="sqlite+aiosqlite:///:memory:")
            with patch("app.main.Path") as location:
                location.return_value.resolve.return_value.parents = {2: root}
                app = create_app(settings)
            with TestClient(app, base_url="https://preview.example") as client:
                self.assertIn("Public preview", client.get("/").text)
                self.assertEqual(client.get("/health").json()["status"], "ok")
                self.assertEqual(client.get("/private.txt").status_code, 404)
                self.assertEqual(client.get("/api/devices").status_code, 401)

    def test_public_preview_rejects_http_and_credential_bearing_origins(self):
        from pydantic import ValidationError
        for url in ("http://preview.example", "https://user:password@preview.example", "https://preview.example/nested"):
            with self.assertRaises(ValidationError):
                Settings(_env_file=None, https_only=True, frontend_url=url, public_api_url=url)


class BrokerContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_acl_request_contract_and_role_verification(self):
        permissions, roles = [], []
        received = []
        def transport(request):
            path = request.url.path; received.append((request.method, path, json.loads(request.content) if request.content else None))
            if request.method == "POST" and path.endswith("/mqtt/roles"): return httpx.Response(200, json={"roleInfo": {"id": "7"}})
            if request.method == "POST" and path.endswith("/mqtt/permissions"):
                value = json.loads(request.content)["permission"]; value["id"] = str(len(permissions) + 1); permissions.append(value)
                return httpx.Response(200, json={"permissionInfo": value})
            if path.endswith("/roles/7/attach"): roles.append({"roleId": "7"})
            if request.method == "GET" and "/user/" in path: return httpx.Response(200, json={"roleRefs": roles})
            if request.method == "GET" and path.endswith("/roles/7/permissions"): return httpx.Response(200, json={"permissions": [{"permissionInfo": p} for p in permissions]})
            return httpx.Response(200, json={})
        config = Settings(_env_file=None, hivemq_api_url="https://api.example", hivemq_org_id="abc123", hivemq_cluster_id=str(uuid.uuid4()), hivemq_api_token="test-only", hivemq_plan="starter")
        admin = HiveMQAdmin(config, httpx.MockTransport(transport))
        refs = {}; journal = AsyncMock()
        await admin.provision("esp32_abc", "esp32_abc_v1", "secret-only-for-test", refs, journal)
        self.assertEqual({p["topic"] for p in permissions}, {"symbiot/esp32_abc/telemetry", "symbiot/esp32_abc/status", "symbiot/esp32_abc/cmd"})
        command = next(p for p in permissions if p["topic"].endswith("/cmd"))
        self.assertFalse(command["publishAllowed"]); self.assertFalse(command["retainedMsgsAllowed"]); self.assertTrue(command["subscribeAllowed"])
        self.assertNotIn("#", json.dumps(permissions)); self.assertNotIn("+", json.dumps(permissions))
        await admin.close()

    async def test_acl_uses_configured_nondefault_topic_prefix(self):
        permissions, roles = [], []
        def transport(request):
            path = request.url.path
            if request.method == "POST" and path.endswith("/mqtt/roles"):
                return httpx.Response(200, json={"roleInfo": {"id": "7"}})
            if request.method == "POST" and path.endswith("/mqtt/permissions"):
                permission = json.loads(request.content)["permission"]
                permission["id"] = str(len(permissions) + 1)
                permissions.append(permission)
                return httpx.Response(200, json={"permissionInfo": permission})
            if path.endswith("/roles/7/attach"):
                roles.append({"roleId": "7"})
            if request.method == "GET" and "/user/" in path:
                return httpx.Response(200, json={"roleRefs": roles})
            if request.method == "GET" and path.endswith("/roles/7/permissions"):
                return httpx.Response(200, json={"permissions": [{"permissionInfo": item} for item in permissions]})
            return httpx.Response(200, json={})
        config = Settings(_env_file=None, mqtt_topic_prefix="factory_lab-1", hivemq_api_url="https://api.example", hivemq_org_id="abc123", hivemq_cluster_id=str(uuid.uuid4()), hivemq_api_token="test-only", hivemq_plan="starter")
        admin = HiveMQAdmin(config, httpx.MockTransport(transport))
        try:
            await admin.provision("esp32_abc", "esp32_abc_v1", "test-only", {}, AsyncMock())
            self.assertEqual({item["topic"] for item in permissions}, {
                "factory_lab-1/esp32_abc/telemetry", "factory_lab-1/esp32_abc/cmd", "factory_lab-1/esp32_abc/status",
            })
            self.assertTrue(all("#" not in item["topic"] and "+" not in item["topic"] for item in permissions))
        finally:
            await admin.close()

    async def test_topic_prefix_rejects_mqtt_wildcards(self):
        for prefix in ("factory/#", "factory+", "factory/device"):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                Settings(_env_file=None, mqtt_topic_prefix=prefix)

    async def test_unconfigured_management_never_uses_shared_credentials(self):
        admin = HiveMQAdmin(Settings(_env_file=None))
        with self.assertRaises(BrokerError): await admin.request("POST", "/mqtt/credentials")
        await admin.close()


class MigrationTests(unittest.TestCase):
    def test_real_migration_then_idempotent_upgrade(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "SYMBIOT_STORAGE_MODE": "local", "SYMBIOT_LOCAL_DATABASE_URL": "sqlite+aiosqlite:///" + (Path(directory) / "migration.db").as_posix()}
            for _ in range(2):
                result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_baseline_preserves_legacy_telemetry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, owner VARCHAR(128) NOT NULL, device_id VARCHAR(64) NOT NULL, kind VARCHAR(16) NOT NULL, received_at INTEGER NOT NULL, payload JSON NOT NULL)")
                connection.execute("INSERT INTO events VALUES (1, 'legacy-owner', 'old-board', 'status', 1, '\"offline\"')")
                connection.commit()
            env = {**os.environ, "SYMBIOT_STORAGE_MODE": "local", "SYMBIOT_LOCAL_DATABASE_URL": "sqlite+aiosqlite:///" + path.as_posix()}
            result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)


class ReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_mqtt_disconnect_clears_presence_then_resubscribes_with_verified_tls(self):
        config = Settings(_env_file=None, mqtt_host="cluster.example", mqtt_username="backend", mqtt_password="test-only")
        bridge = Bridge(config, SimpleNamespace(), Hub())
        bridge.last_seen["old-device"] = int(time.time())
        connected_again = asyncio.Event()
        calls, subscriptions = [], []

        class Client:
            def __init__(self, number): self.number = number
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def subscribe(self, topic, qos):
                from paho.mqtt.packettypes import PacketTypes
                from paho.mqtt.reasoncodes import ReasonCode
                subscriptions.append((self.number, topic, qos))
                if self.number == 2 and topic.endswith("status"): connected_again.set()
                return [ReasonCode(PacketTypes.SUBACK, identifier=1)]
            @property
            def messages(self):
                async def stream():
                    if self.number == 1: raise aiomqtt.MqttError("test disconnect")
                    await asyncio.Future()
                    yield None
                return stream()

        def factory(**kwargs):
            calls.append(kwargs)
            return Client(len(calls))

        with patch("app.bridge.aiomqtt.Client", side_effect=factory):
            task = asyncio.create_task(bridge.run())
            await asyncio.wait_for(connected_again.wait(), 4)
            self.assertEqual(bridge.last_seen, {})
            self.assertTrue(bridge.connected)
            self.assertEqual(len(subscriptions), 4)
            self.assertEqual(calls[0]["port"], 8883)
            self.assertTrue(calls[0]["tls_context"].check_hostname)
            self.assertEqual(calls[0]["tls_context"].verify_mode, ssl.CERT_REQUIRED)
            self.assertEqual(calls[0]["tls_context"].minimum_version, ssl.TLSVersion.TLSv1_2)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class MqttTransportSettingsTests(unittest.TestCase):
    def test_production_rejects_disabled_tls_even_without_broker(self):
        settings = dict(_env_file=None, environment="production", storage_mode="cloud",
            cloud_database_url="postgresql+psycopg://test:test@example.test/db?sslmode=verify-full",
            frontend_url="https://app.example.test", public_api_url="https://api.example.test",
            session_secret="test-" + "x" * 40, encryption_key=Fernet.generate_key().decode())
        self.assertTrue(Settings(**settings, mqtt_use_tls=True).mqtt_use_tls)
        with self.assertRaisesRegex(ValueError, "Production MQTT requires TLS"):
            Settings(**settings, mqtt_use_tls=False)

    def test_plaintext_requires_loopback_development_open_mode(self):
        local = Settings(_env_file=None, environment="development", open_test_mode=True,
            bind_host="127.0.0.1", mqtt_host="broker.hivemq.com", mqtt_use_tls=False)
        self.assertFalse(local.mqtt_use_tls)
        with self.assertRaisesRegex(ValueError, "local open test mode"):
            Settings(_env_file=None, environment="development", open_test_mode=False, mqtt_use_tls=False)
        with self.assertRaisesRegex(ValueError, "local development listener"):
            Settings(_env_file=None, environment="development", open_test_mode=True, bind_host="0.0.0.0", mqtt_use_tls=False)


class OpenTestModeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(
            _env_file=None,
            open_test_mode=True,
            local_database_url="sqlite+aiosqlite:///" + (Path(self.temp.name) / "open.db").as_posix(),
            mqtt_host="",
            mqtt_port=1883,
            mqtt_use_tls=False,
            mqtt_topic_prefix="symbiot-test123",
        )
        self.app = create_app(self.settings)

        async def prepare():
            async with self.app.state.storage.engine.begin() as connection:
                await connection.run_sync(metadata.create_all)
                await connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
                await connection.execute(text("INSERT INTO alembic_version VALUES ('0003_scheduling')"))
            await self.app.state.storage.engine.dispose()

        asyncio.run(prepare())
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.settings.mqtt_host = "broker.hivemq.com"
        self.call = self.client.portal.call

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def test_open_test_mode_auto_registers_but_blocks_commands(self):
        session = self.client.get("/auth/session").json()
        self.assertTrue(session["open_test_mode"])
        self.assertIsNotNone(session["user"])

        listing = self.client.get("/api/devices").json()
        self.assertEqual(listing["mqtt_host"], "broker.hivemq.com")
        self.assertEqual(listing["mqtt_port"], 1883)
        self.assertEqual(listing["mqtt_topic_prefix"], "symbiot-test123")
        self.assertEqual(listing["devices"], [])

        bridge = self.app.state.bridge
        bridge.connected = True
        bridge.client = SimpleNamespace(publish=AsyncMock())

        manifest = {
            "device_id": "esp32-desk-1",
            "ts": 0,
            "capabilities": {
                "board": "ESP32-D0WD",
                "firmware": "2.1.0-open-test",
                "channels": {
                    "led": {"label": "Built-in LED (GPIO 2)", "direction": "output", "type": "boolean"},
                    "rssi": {"label": "Wi-Fi Signal", "direction": "input", "type": "integer", "unit": "dBm"},
                },
            },
        }
        self.call(bridge.handle, "symbiot-test123/esp32-desk-1/telemetry", json.dumps(manifest).encode())

        devices_after = self.client.get("/api/devices").json()["devices"]
        self.assertEqual(len(devices_after), 1)
        self.assertEqual(devices_after[0]["id"], "esp32-desk-1")
        self.assertEqual(devices_after[0]["status"], "online")

        request_id = str(uuid.uuid4())
        cmd_res = self.client.post(
            "/api/devices/esp32-desk-1/commands",
            headers={"origin": ORIGIN},
            json={"target": "led", "state": True, "request_id": request_id},
        )
        self.assertEqual(cmd_res.status_code, 403, cmd_res.text)
        bridge.client.publish.assert_not_awaited()

        telemetry = {"device_id": "esp32-desk-1", "ts": 0, "data": {"led": True, "rssi": -55}, "ack": {"command_id": request_id, "target": "led", "state": True, "result": "applied"}}
        self.call(bridge.handle, "symbiot-test123/esp32-desk-1/telemetry", json.dumps(telemetry).encode())
        detail = self.client.get("/api/devices/esp32-desk-1").json()
        self.assertEqual(detail["commands"], [])
        self.assertIs(detail["device"]["telemetry"]["data"]["led"], True)

        del_res = self.client.delete("/api/devices/esp32-desk-1", headers={"origin": ORIGIN})
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(self.client.get("/api/devices").json()["devices"], [])

    def test_checked_in_firmware_manifest_and_readings_reach_api_and_websocket(self):
        bridge = self.app.state.bridge
        bridge.connected = True
        topic = "symbiot-test123/esp32-device-1/telemetry"
        manifest = {"device_id": "esp32-device-1", "ts": 0, "capabilities": {
            "board": "ESP32", "firmware": "2.1.0-universal",
            "specifications": {"cores": 2, "flash_bytes": 4194304, "sdk": "test"},
            "channels": {
                "rssi": {"label": "Wi-Fi Signal", "direction": "input", "type": "integer", "unit": "dBm"},
                "uptime_s": {"label": "Uptime", "direction": "input", "type": "integer", "unit": "s"},
            },
        }}
        with self.client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
            self.assertEqual(ws.receive_json()["type"], "ready")
            self.call(bridge.handle, topic, json.dumps(manifest).encode())
            self.assertEqual(ws.receive_json()["type"], "device_updated")
            self.assertEqual(ws.receive_json()["type"], "capabilities")
            packet = {"device_id": "esp32-device-1", "ts": 0, "data": {"rssi": -55, "uptime_s": 10}}
            self.call(bridge.handle, topic, json.dumps(packet).encode())
            self.assertEqual(ws.receive_json()["payload"]["data"], packet["data"])
            row = self.client.get("/api/devices/esp32-device-1").json()["device"]
            self.assertEqual(row["telemetry"]["data"], packet["data"])
            self.assertEqual(row["status"], "online")
            self.assertNotIn("port1_relay_feedback", row["capabilities"]["channels"])
            invalid = {**packet, "data": {"rssi": "not an integer"}}
            self.call(bridge.handle, topic, json.dumps(invalid).encode())
            self.assertEqual(self.client.get("/api/devices/esp32-device-1").json()["device"]["telemetry"]["data"], packet["data"])
            self.call(bridge.handle, "symbiot-test123/esp32-device-1/status", b"offline", True)
            self.assertEqual(ws.receive_json()["payload"], "offline")
            self.assertEqual(self.client.get("/api/devices/esp32-device-1").json()["device"]["status"], "offline")

    def test_main_supply_readings_can_be_zero_or_omitted_and_invalid_packets_are_rejected(self):
        bridge = self.app.state.bridge
        bridge.connected = True
        topic = "symbiot-test123/main-device/telemetry"
        channels = {
            name: {"label": name, "direction": "input", "type": "number", "unit": unit}
            for name, unit in (("main_voltage", "V"), ("main_current", "mA"), ("main_power", "W"))
        }
        manifest = {"device_id": "main-device", "ts": 0, "capabilities": {
            "board": "ESP32", "firmware": "test", "channels": channels,
        }}
        self.call(bridge.handle, topic, json.dumps(manifest).encode())
        packet = {"device_id": "main-device", "ts": 0, "data": {
            "main_voltage": 12.0, "main_current": 0.0, "main_power": 0.0,
        }}
        self.call(bridge.handle, topic, json.dumps(packet).encode())
        row = self.client.get("/api/devices/main-device").json()["device"]
        self.assertEqual(row["telemetry"]["data"], packet["data"])
        invalid = {**packet, "data": {"main_voltage": "invalid"}}
        self.call(bridge.handle, topic, json.dumps(invalid).encode())
        self.assertEqual(self.client.get("/api/devices/main-device").json()["device"]["telemetry"]["data"], packet["data"])
        self.call(bridge.handle, topic, json.dumps({**packet, "data": {}}).encode())
        self.assertEqual(self.client.get("/api/devices/main-device").json()["device"]["telemetry"]["data"], {})

    def test_invalid_manifest_does_not_auto_register(self):
        packet = {"device_id": "wrong-id", "ts": 0, "capabilities": {"board": "ESP32", "firmware": "test", "channels": {}}}
        self.call(self.app.state.bridge.handle, "symbiot-test123/esp32-device-1/telemetry", json.dumps(packet).encode())
        self.assertEqual(self.client.get("/api/devices").json()["devices"], [])

    def test_null_and_list_capabilities_do_not_register_or_abort_bridge(self):
        topic = "symbiot-test123/esp32-device-1/telemetry"
        for malformed in (None, [], ["not a manifest"]):
            with self.subTest(capabilities=malformed):
                packet = {"device_id": "esp32-device-1", "ts": 0, "capabilities": malformed}
                self.call(self.app.state.bridge.handle, topic, json.dumps(packet).encode())
                self.assertEqual(self.client.get("/api/devices").json()["devices"], [])
        manifest = {"device_id": "esp32-device-1", "ts": 0, "capabilities": {
            "board": "ESP32", "firmware": "test", "channels": {},
        }}
        self.call(self.app.state.bridge.handle, topic, json.dumps(manifest).encode())
        self.assertEqual(self.client.get("/api/devices").json()["devices"][0]["id"], "esp32-device-1")

    def test_late_backend_requires_device_reconnect_if_manifest_not_stored(self):
        bridge = self.app.state.bridge
        bridge.connected = True
        base = "symbiot-test123/esp32-device-1"
        packet = {"device_id": "esp32-device-1", "ts": 0, "data": {"rssi": -55}}
        # A retained online message and periodic data cannot invent a manifest.
        self.call(bridge.handle, f"{base}/status", b"online", True)
        self.call(bridge.handle, f"{base}/telemetry", json.dumps(packet).encode())
        self.assertEqual(self.client.get("/api/devices").json()["devices"], [])
        # The live online message and non-retained manifest arrive on reconnect.
        self.call(bridge.handle, f"{base}/status", b"online", False)
        self.call(bridge.handle, f"{base}/telemetry", json.dumps(packet).encode())
        row = self.client.get("/api/devices/esp32-device-1").json()["device"]
        self.assertIsNone(row["capabilities"])
        self.assertIsNone(row["telemetry"])
        manifest = {"device_id": "esp32-device-1", "ts": 0, "capabilities": {
            "board": "ESP32", "firmware": "2.1.0-universal", "channels": {
                "rssi": {"label": "Wi-Fi Signal", "direction": "input", "type": "integer", "unit": "dBm"},
            },
        }}
        self.call(bridge.handle, f"{base}/telemetry", json.dumps(manifest).encode())
        self.call(bridge.handle, f"{base}/telemetry", json.dumps(packet).encode())
        row = self.client.get("/api/devices/esp32-device-1").json()["device"]
        self.assertEqual(list(row["capabilities"]["channels"]), ["rssi"])
        self.assertEqual(row["telemetry"]["data"], {"rssi": -55})

    def test_plaintext_and_open_mode_are_limited_to_local_development(self):
        with self.assertRaises(ValueError):
            Settings(_env_file=None, mqtt_host="broker.hivemq.com", mqtt_use_tls=False)
        with self.assertRaises(ValueError):
            Settings(_env_file=None, mqtt_host="BROKER.HIVEMQ.COM.", mqtt_use_tls=True, mqtt_username="test", mqtt_password="test")
        with self.assertRaises(ValueError):
            Settings(_env_file=None, open_test_mode=True, bind_host="0.0.0.0")
        with self.assertRaises(ValueError):
            Settings(_env_file=None, open_test_mode=True, mqtt_host="broker.hivemq.com", mqtt_use_tls=False, mqtt_username="test", mqtt_password="test")


if __name__ == "__main__": unittest.main()
