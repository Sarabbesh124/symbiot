import secrets
import time
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, insert, select, update, or_
from sqlalchemy.exc import IntegrityError

from .db import commands, credentials, devices, device_members, events, sessions, users
from .models import Capabilities, TEST_OWNER_ID, same_value
from .secrets import digest
from .storage import Storage


class PlatformStore(Storage):
    async def one(self, query):
        async with self.engine.connect() as connection:
            row = (await connection.execute(query)).mappings().first()
            return dict(row) if row else None

    async def execute(self, query):
        async with self.engine.begin() as connection:
            return await connection.execute(query)

    async def identity(self, issuer: str, subject: str, name: str, email: str | None):
        existing = await self.one(select(users).where(users.c.issuer == issuer, users.c.subject == subject))
        if existing:
            await self.execute(update(users).where(users.c.id == existing["id"]).values(name=name[:255], email=email))
            return existing["id"]
        user_id = str(uuid.uuid4())
        await self.execute(insert(users).values(id=user_id, issuer=issuer, subject=subject, name=name[:255], email=email, created_at=int(time.time())))
        return user_id

    async def new_session(self, owner: str, token_cipher: str, lifetime: int):
        raw = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        await self.execute(insert(sessions).values(id=digest(raw), owner=owner, csrf=csrf,
            expires_at=int(time.time()) + lifetime, token_cipher=token_cipher))
        return raw

    async def session(self, raw: str):
        if not raw or len(raw) > 128:
            return None
        return await self.one(select(sessions).where(sessions.c.id == digest(raw), sessions.c.expires_at > int(time.time())))

    async def device(self, device_id: str, owner: str | None = None):
        query = select(devices).where(devices.c.id == device_id, devices.c.lifecycle != "deleted")
        if owner is not None:
            query = query.where(devices.c.owner == owner)
        return await self.one(query)

    async def owned(self, device_id: str, owner: str):
        row = await self.device(device_id, owner)
        if not row:
            raise HTTPException(404, "Device not found")
        return row

    async def list_devices(self, owner: str):
        async with self.engine.connect() as connection:
            rows = await connection.execute(select(devices, device_members.c.role.label("member_role")).outerjoin(device_members,
                (device_members.c.device_id == devices.c.id) & (device_members.c.user_id == owner)).where(
                or_(devices.c.owner == owner, device_members.c.user_id == owner), devices.c.lifecycle != "deleted").order_by(devices.c.created_at.desc()))
            return [{**dict(row), "access_role": "owner" if row["owner"] == owner else row["member_role"]} for row in rows.mappings()]

    async def access(self, device_id: str, user_id: str, control=False):
        device = await self.device(device_id)
        if not device:
            raise HTTPException(404, "Device not found")
        role = "owner" if device["owner"] == user_id else None
        if not role:
            member = await self.one(select(device_members).where(device_members.c.device_id == device_id, device_members.c.user_id == user_id))
            role = member["role"] if member else None
        if not role:
            raise HTTPException(404, "Device not found")
        if control and role == "viewer":
            raise HTTPException(403, "This account has view-only access")
        return {**device, "access_role": role}

    async def audiences(self, device_id: str, owner: str):
        async with self.engine.connect() as connection:
            result = await connection.execute(select(device_members.c.user_id).where(device_members.c.device_id == device_id))
            return {owner, *result.scalars()}

    async def members(self, device_id: str):
        async with self.engine.connect() as connection:
            result = await connection.execute(select(users.c.id, users.c.name, users.c.email, device_members.c.role).join(
                device_members, device_members.c.user_id == users.c.id).where(device_members.c.device_id == device_id))
            return [dict(row) for row in result.mappings()]

    async def share(self, device_id: str, owner: str, user_id: str, role: str):
        await self.owned(device_id, owner)
        async with self.engine.begin() as connection:
            recipient = (await connection.execute(select(users).where(users.c.id == user_id))).mappings().first()
            if not recipient:
                raise HTTPException(409, "Recipient must first sign in and provide their account ID")
            if recipient["id"] == owner:
                raise HTTPException(409, "Owner already has full access")
            await connection.execute(delete(device_members).where(device_members.c.device_id == device_id, device_members.c.user_id == recipient["id"]))
            await connection.execute(insert(device_members).values(device_id=device_id, user_id=recipient["id"], role=role))
        return recipient["id"]

    async def credential_rows(self, device_id: str):
        async with self.engine.connect() as connection:
            result = await connection.execute(select(credentials).where(credentials.c.device_id == device_id))
            return [dict(row) for row in result.mappings()]

    async def ingest(self, device: dict, kind: str, value):
        event = {"type": kind, "device_id": device["id"], "payload": value, "received_at": int(time.time())}
        async with self.engine.begin() as connection:
            current = (await connection.execute(select(devices).where(devices.c.id == device["id"]).with_for_update())).mappings().first()
            if not current or current["lifecycle"] not in {"waiting", "active"} or not current["claimed_at"]:
                return None
            if kind != "capabilities":
                await connection.execute(insert(events).values(owner=current["owner"], device_id=device["id"], kind=kind, payload=value, received_at=event["received_at"]))
            if kind == "capabilities":
                capability = Capabilities.model_validate(value["capabilities"])
                targets = [key for key, channel in capability.channels.items() if channel.direction == "output"]
                await connection.execute(update(devices).where(devices.c.id == device["id"]).values(
                    capabilities=capability.model_dump(), targets=targets, telemetry=None,
                    last_seen=value["ts"], status="online", status_at=event["received_at"], lifecycle="active"))
            elif kind == "telemetry":
                await connection.execute(update(credentials).where(credentials.c.device_id == device["id"], credentials.c.state == "active").values(claim_hash=None))
                if value["ts"] >= (current["last_seen"] or 0):
                    await connection.execute(update(devices).where(devices.c.id == device["id"]).values(last_seen=value["ts"], telemetry=value, status="online", status_at=event["received_at"], lifecycle="active"))
                ack = value.get("ack")
                if ack:
                    command = (await connection.execute(select(commands).where(commands.c.id == ack["command_id"], commands.c.device_id == device["id"]).with_for_update())).mappings().first()
                    if command and command["status"] in {"queued", "published", "delivery_unknown"} and command["target"] == ack["target"] and same_value(command["state"], ack["state"]):
                        state = "expired" if command["expires_at"] < value["ts"] or command["expires_at"] < int(time.time()) else {"applied": "acknowledged", "expired": "expired", "rejected": "rejected", "failed": "failed"}[ack["result"]]
                        await connection.execute(update(commands).where(commands.c.id == command["id"]).values(status=state, ack_at=event["received_at"], reported_state=ack["state"]))
                        event["command"] = {"id": command["id"], "status": state, "reported_state": ack["state"]}
            else:
                await connection.execute(update(devices).where(devices.c.id == device["id"]).values(status=value, status_at=event["received_at"]))
        return event

    async def command_history(self, device_id: str, owner: str):
        await self.execute(update(commands).where(commands.c.device_id == device_id, commands.c.owner == owner, commands.c.expires_at < int(time.time()), commands.c.status.in_(["queued", "published", "delivery_unknown"])).values(status="expired"))
        async with self.engine.connect() as connection:
            rows = await connection.execute(select(commands).where(commands.c.device_id == device_id, commands.c.owner == owner).order_by(commands.c.created_at.desc()).limit(50))
            return [dict(row) for row in rows.mappings()]

    async def ensure_open_operator(self):
        existing = await self.one(select(users).where(users.c.id == TEST_OWNER_ID))
        if existing:
            return existing["id"]
        try:
            await self.execute(insert(users).values(
                id=TEST_OWNER_ID, issuer="open-test", subject="operator",
                name="Open Test Workspace", email=None, created_at=int(time.time())))
        except IntegrityError:
            pass
        return TEST_OWNER_ID

    async def auto_register_device(self, device_id: str, owner: str, name: str, board: str):
        async with self.engine.begin() as connection:
            existing = (await connection.execute(select(devices).where(devices.c.id == device_id))).mappings().first()
            if existing:
                if existing["lifecycle"] == "deleted":
                    await connection.execute(delete(devices).where(devices.c.id == device_id))
                else:
                    return dict(existing)
            now = int(time.time())
            row = {
                "id": device_id,
                "owner": owner,
                "name": (name or device_id)[:80],
                "board": (board or "esp32")[:32],
                "lifecycle": "waiting",
                "version": 1,
                "created_at": now,
                "claimed_at": now,
                "last_seen": None,
                "status": "online",
                "status_at": now,
                "telemetry": None,
                "targets": [],
                "capabilities": None,
            }
            try:
                await connection.execute(insert(devices).values(**row))
                return row
            except IntegrityError:
                found = (await connection.execute(select(devices).where(devices.c.id == device_id))).mappings().first()
                return dict(found) if found else None

    async def hard_delete(self, device_id: str):
        async with self.engine.begin() as connection:
            await connection.execute(delete(device_members).where(device_members.c.device_id == device_id))
            await connection.execute(delete(events).where(events.c.device_id == device_id))
            await connection.execute(delete(commands).where(commands.c.device_id == device_id))
            await connection.execute(delete(credentials).where(credentials.c.device_id == device_id))
            await connection.execute(delete(devices).where(devices.c.id == device_id))

    async def purge_deleted(self, device_id: str):
        async with self.engine.begin() as connection:
            await connection.execute(delete(device_members).where(device_members.c.device_id == device_id))
            await connection.execute(delete(events).where(events.c.device_id == device_id))
            await connection.execute(delete(commands).where(commands.c.device_id == device_id))
            await connection.execute(delete(credentials).where(credentials.c.device_id == device_id))
            # Tombstone keeps the identity unclaimable; no secret or telemetry remains.
            await connection.execute(update(devices).where(devices.c.id == device_id).values(lifecycle="deleted", name="Deleted device", telemetry=None, capabilities=None, targets=[], last_seen=None, status="revoked"))
