import asyncio
import logging
from pathlib import Path
import secrets
import time
import uuid
import ssl

from fastapi import HTTPException
from sqlalchemy import delete, insert, select, update

from .broker_admin import BrokerError
from .db import credentials, devices, sessions
from .secrets import Vault, digest

log = logging.getLogger(__name__)


class Provisioning:
    def __init__(self, settings, store, admin):
        self.settings, self.store, self.admin = settings, store, admin
        self.vault = Vault(settings.encryption_key.get_secret_value())
        self.lock = asyncio.Lock()  # Single replica; serialize mutation sagas.

    def configured(self):
        if self.settings.open_test_mode:
            return True
        return bool(self.admin.configured and self.settings.mqtt_host and self.vault.fernet and self.settings.broker_root_ca_file and self.settings.api_root_ca_file)

    def ca(self, path):
        try:
            text = Path(path).read_text()
            if "-----BEGIN CERTIFICATE-----" not in text:
                raise ValueError()
            ssl.create_default_context(cadata=text)
            return text
        except (OSError, ValueError, ssl.SSLError):
            raise HTTPException(503, "Platform certificate bundles are not configured") from None

    async def create(self, owner, name, board, requested_id=None):
        if self.settings.open_test_mode:
            async with self.lock:
                if len(await self.store.list_devices(owner)) >= self.settings.max_devices_per_user:
                    raise HTTPException(409, "Device limit reached; remove an unused device first")
                device_id = requested_id or ("esp_" + uuid.uuid4().hex[:20])
                existing = await self.store.one(select(devices).where(devices.c.id == device_id))
                if existing:
                    if existing["lifecycle"] != "deleted":
                        raise HTTPException(409, "Device ID is already registered")
                    await self.store.hard_delete(device_id)
                now = int(time.time())
                await self.store.execute(insert(devices).values(
                    id=device_id, owner=owner, name=name, board=board,
                    lifecycle="waiting", version=1, created_at=now, claimed_at=now, targets=[]))
                return await self.store.device(device_id, owner)
        if not self.configured():
            raise HTTPException(503, "Device provisioning is not configured by the platform operator yet")
        self.ca(self.settings.broker_root_ca_file)
        self.ca(self.settings.api_root_ca_file)
        try:
            await self.admin.preflight()
        except BrokerError:
            raise HTTPException(503, "Broker management capabilities are not ready. The platform operator must verify its plan, API privileges, and client-search support.") from None
        async with self.lock:
            if len(await self.store.list_devices(owner)) >= self.settings.max_devices_per_user:
                raise HTTPException(409, "Device limit reached; remove an unused device first")
            device_id = "esp_" + uuid.uuid4().hex[:20]
            await self.store.execute(insert(devices).values(id=device_id, owner=owner, name=name, board=board,
                lifecycle="provisioning", version=1, created_at=int(time.time()), targets=[]))
            await self._issue(device_id, 1)
            return await self.store.device(device_id, owner)

    async def _issue(self, device_id, version):
        username = f"{device_id}_v{version}"
        password, claim = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        secret = self.vault.seal({"password": password, "claim_token": claim})
        refs = {}
        await self.store.execute(insert(credentials).values(username=username, device_id=device_id, version=version,
            state="provisioning", refs=refs, secret_cipher=secret, claim_hash=digest(claim), claim_expires=int(time.time()) + 900, revealed=False))

        async def journal(value):
            await self.store.execute(update(credentials).where(credentials.c.username == username).values(refs=dict(value)))

        try:
            await self.admin.provision(device_id, username, password, refs, journal)
            await self.store.execute(update(credentials).where(credentials.c.username == username).values(state="active"))
            await self.store.execute(update(devices).where(devices.c.id == device_id).values(lifecycle="waiting", version=version, claimed_at=None, last_seen=None, status=None, telemetry=None, targets=[], capabilities=None))
        except Exception:
            await self.store.execute(update(credentials).where(credentials.c.username == username).values(state="cleanup_pending", secret_cipher=None, claim_hash=None))
            await self.store.execute(update(devices).where(devices.c.id == device_id).values(lifecycle="provision_failed"))
            try:
                await self.cleanup_one(device_id, username, refs)
            except BrokerError:
                log.warning("Broker cleanup pending for an interrupted provisioning operation")
            raise HTTPException(503, "Device setup was interrupted. Open device settings to retry; no credentials were released.") from None

    async def cleanup_one(self, device_id, username, refs):
        await self.admin.cleanup(device_id, username, refs)
        await self.store.execute(update(credentials).where(credentials.c.username == username).values(state="revoked", secret_cipher=None, claim_hash=None))

    async def revoke(self, device_id, owner, delete=False):
        if self.settings.open_test_mode:
            async with self.lock:
                await self.store.owned(device_id, owner)
                if delete:
                    await self.store.hard_delete(device_id)
                    return {"status": "deleted"}
                await self.store.execute(update(devices).where(devices.c.id == device_id).values(lifecycle="revoked", status="revoked", telemetry=None, last_seen=None))
                return {"status": "revoked"}
        async with self.lock:
            await self.store.owned(device_id, owner)
            # Revoke application access first, even if the broker is unavailable.
            await self.store.execute(update(devices).where(devices.c.id == device_id).values(lifecycle="deleting" if delete else "revoked", status="revoked", telemetry=None, last_seen=None))
            for row in await self.store.credential_rows(device_id):
                if row["state"] == "revoked":
                    continue
                await self.store.execute(update(credentials).where(credentials.c.username == row["username"]).values(state="cleanup_pending", secret_cipher=None, claim_hash=None))
                try:
                    await self.cleanup_one(device_id, row["username"], row["refs"])
                except BrokerError:
                    pass
            rows = await self.store.credential_rows(device_id)
            pending = any(row["state"] != "revoked" for row in rows)
            if delete and not pending:
                await self.store.purge_deleted(device_id)
            return {"status": "cleanup_pending" if pending else "deleted" if delete else "revoked"}

    async def rotate(self, device_id, owner):
        result = await self.revoke(device_id, owner)
        if result["status"] == "cleanup_pending":
            raise HTTPException(409, "Broker cleanup is pending; retry after connectivity recovers")
        if not self.configured():
            raise HTTPException(503, "Device provisioning is not configured")
        async with self.lock:
            device = await self.store.owned(device_id, owner)
            await self._issue(device_id, device["version"] + 1)
        return await self.store.device(device_id, owner)

    async def setup(self, device_id, owner):
        async with self.lock:
            device = await self.store.owned(device_id, owner)
            row = await self.store.one(select(credentials).where(credentials.c.device_id == device_id, credentials.c.version == device["version"], credentials.c.state == "active"))
            if device["lifecycle"] != "waiting" or not row or row["revealed"] or not row["secret_cipher"]:
                raise HTTPException(409, "Setup was already downloaded. Rotate credentials to start again.")
            if row["claim_expires"] < int(time.time()):
                raise HTTPException(409, "Setup expired. Rotate credentials to create a new setup file.")
            value = self.vault.open(row["secret_cipher"])
            result = {"device_id": device_id, "mqtt_host": self.settings.mqtt_host, "mqtt_port": 8883, "mqtt_username": row["username"],
                "mqtt_password": value["password"], "claim_token": value["claim_token"], "api_url": self.settings.public_api_url,
                "broker_ca": self.ca(self.settings.broker_root_ca_file), "api_ca": self.ca(self.settings.api_root_ca_file)}
            await self.store.execute(update(credentials).where(credentials.c.username == row["username"]).values(revealed=True, secret_cipher=None))
            return result

    async def claim(self, device_id, token):
        async with self.lock:
            row = await self.store.one(select(credentials).where(credentials.c.device_id == device_id, credentials.c.state == "active", credentials.c.claim_hash == digest(token), credentials.c.claim_expires >= int(time.time())))
            device = await self.store.device(device_id)
            if not row or not device or device["lifecycle"] not in {"waiting", "active"} or row["version"] != device["version"]:
                raise HTTPException(401, "Setup expired, already claimed, or revoked")
            if device["claimed_at"]:
                return {"status": "claimed", "device_id": device_id}
            async with self.store.engine.begin() as connection:
                await connection.execute(update(devices).where(devices.c.id == device_id).values(claimed_at=int(time.time())))
            return {"status": "claimed", "device_id": device_id}

    async def recover_once(self):
        async with self.lock:
            await self.store.execute(delete(sessions).where(sessions.c.expires_at < int(time.time())))
            # Expired, unclaimed setup must not retain unused broker credentials forever.
            async with self.store.engine.connect() as connection:
                expired = [dict(row) for row in (await connection.execute(select(credentials).join(devices, credentials.c.device_id == devices.c.id).where(credentials.c.state == "active", credentials.c.claim_expires < int(time.time()), devices.c.claimed_at.is_(None), devices.c.lifecycle == "waiting"))).mappings()]
            for row in expired:
                await self.store.execute(update(credentials).where(credentials.c.username == row["username"]).values(state="cleanup_pending", secret_cipher=None, claim_hash=None))
                await self.store.execute(update(devices).where(devices.c.id == row["device_id"]).values(lifecycle="provision_failed"))
            # Repair crashes between credential activation and device activation,
            # and finish tombstones whose broker cleanup already committed.
            async with self.store.engine.connect() as connection:
                interrupted = [dict(row) for row in (await connection.execute(select(devices).where(devices.c.lifecycle.in_(["provisioning", "deleting"])))).mappings()]
            for device in interrupted:
                rows = await self.store.credential_rows(device["id"])
                if device["lifecycle"] == "provisioning":
                    await self.store.execute(update(credentials).where(credentials.c.device_id == device["id"], credentials.c.state != "revoked").values(state="cleanup_pending", secret_cipher=None, claim_hash=None))
                    await self.store.execute(update(devices).where(devices.c.id == device["id"]).values(lifecycle="provision_failed"))
                elif all(row["state"] == "revoked" for row in rows):
                    await self.store.purge_deleted(device["id"])
            async with self.store.engine.connect() as connection:
                rows = [dict(row) for row in (await connection.execute(select(credentials).where(credentials.c.state.in_(["provisioning", "cleanup_pending"])))).mappings()]
            for row in rows:
                await self.store.execute(update(credentials).where(credentials.c.username == row["username"]).values(state="cleanup_pending", secret_cipher=None, claim_hash=None))
                try:
                    await self.cleanup_one(row["device_id"], row["username"], row["refs"])
                except BrokerError:
                    log.warning("A broker cleanup remains pending")
                    continue
                device = await self.store.device(row["device_id"])
                if device and device["lifecycle"] == "deleting" and all(c["state"] == "revoked" for c in await self.store.credential_rows(device["id"])):
                    await self.store.purge_deleted(device["id"])

    async def maintenance(self):
        while True:
            try:
                await self.recover_once()
            except Exception:
                log.warning("Provisioning recovery deferred; check storage and broker management availability")
            await asyncio.sleep(30)
