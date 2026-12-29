import asyncio
import json
import logging
import re
import ssl
import time
import uuid

import aiomqtt
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import insert, select, update
from fastapi import HTTPException

from .config import Settings
from .models import Command, Telemetry, Manifest, Capabilities, TEST_OWNER_ID, same_value
from .storage import Storage
from .db import commands

log = logging.getLogger(__name__)


class Hub:
    def __init__(self):
        self.listeners: dict[str, set[asyncio.Queue]] = {}

    def attach(self, owner: str):
        queue = asyncio.Queue(maxsize=100)
        self.listeners.setdefault(owner, set()).add(queue)
        return queue

    def detach(self, owner: str, queue: asyncio.Queue):
        self.listeners.get(owner, set()).discard(queue)

    def broadcast(self, owner: str, event: dict):
        for queue in tuple(self.listeners.get(owner, ())):
            if queue.full():
                # Close a slow subscriber rather than silently losing its events.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait({"type": "overflow"})
            else:
                queue.put_nowait(event)


class Bridge:
    def __init__(self, settings: Settings, storage: Storage, hub: Hub):
        self.settings, self.storage, self.hub = settings, storage, hub
        self.client = None
        self.connected = False
        self.states: dict[str, str] = {}
        self.last_seen: dict[str, int] = {}
        self.latest: dict[str, dict] = {}
        self.command_times: dict[str, float] = {}

    def status(self, device_id: str):
        if not self.connected:
            return "unknown"
        if self.states.get(device_id) == "offline":
            return "offline"
        if time.time() - self.last_seen.get(device_id, 0) <= self.settings.online_ttl:
            return "online"
        return "stale" if device_id in self.last_seen else "unknown"

    async def handle(self, topic: str, payload: bytes, retained: bool = False):
        parts = topic.split("/")
        if len(parts) != 3 or parts[0] != self.settings.mqtt_topic_prefix or parts[2] not in {"telemetry", "status"}:
            return
        device_id, kind = parts[1:]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", device_id) or len(payload) > 8192:
            return
        device = await self.storage.device(device_id)
        auto_registered = False
        if not device and self.settings.open_test_mode and not retained:
            if kind == "telemetry":
                try:
                    decoded_preview = json.loads(payload)
                except ValueError:
                    return
                if isinstance(decoded_preview, dict) and "capabilities" in decoded_preview:
                    if decoded_preview.get("ts") in (None, 0):
                        decoded_preview["ts"] = int(time.time())
                    try:
                        preview = Manifest.model_validate(decoded_preview)
                    except ValidationError:
                        return
                    if preview.device_id != device_id or preview.ts > time.time() + 5 or preview.ts < time.time() - 300:
                        return
                    board = preview.capabilities.board[:32]
                    device = await self.storage.auto_register_device(device_id, TEST_OWNER_ID, device_id, board)
                    auto_registered = bool(device)
            elif kind == "status" and payload.decode("utf-8", errors="ignore") == "online":
                device = await self.storage.auto_register_device(device_id, TEST_OWNER_ID, device_id, "esp32")
                auto_registered = bool(device)
        if not device or device["lifecycle"] not in {"waiting", "active"} or not device["claimed_at"]:
            return
        try:
            if kind == "telemetry":
                if retained:
                    return
                decoded = json.loads(payload)
                if self.settings.open_test_mode and isinstance(decoded, dict) and decoded.get("ts") in (None, 0):
                    decoded["ts"] = int(time.time())
                is_manifest = isinstance(decoded, dict) and "capabilities" in decoded
                packet = Manifest.model_validate(decoded) if is_manifest else Telemetry.model_validate(decoded)
                now = time.time()
                if packet.device_id != device_id or packet.ts > now + 5 or packet.ts < now - 300:
                    return
                value = packet.model_dump(exclude_none=True)
                if is_manifest:
                    kind = "capabilities"
                else:
                    capability = Capabilities.model_validate(device["capabilities"]) if device.get("capabilities") else None
                    if not capability or any(key not in capability.channels or not capability.channels[key].accepts(reading) for key, reading in packet.data.items()):
                        return
            else:
                value = payload.decode("utf-8")
                if value not in {"online", "offline"}:
                    return
        except (ValidationError, ValueError, UnicodeError):
            log.warning("Rejected invalid MQTT packet for a registered device")
            return
        # Commit before broadcasting. Database failures trigger reconnect/backoff.
        event = await self.storage.ingest(device, kind, value)
        if not event:
            return
        if kind in {"telemetry", "capabilities"}:
            if packet.ts >= self.last_seen.get(device_id, 0):
                self.last_seen[device_id] = packet.ts
                if kind == "telemetry": self.latest[device_id] = value
                self.states[device_id] = "online"
        else:
            self.states[device_id] = value
        for user_id in await self.storage.audiences(device_id, device["owner"]):
            if auto_registered:
                self.hub.broadcast(user_id, {"type": "device_updated", "device_id": device_id})
            self.hub.broadcast(user_id, event)

    async def run(self):
        if not self.settings.mqtt_host:
            return
        context = None
        if self.settings.mqtt_use_tls:
            context = ssl.create_default_context(cafile=self.settings.mqtt_ca_file)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
        client_id = self.settings.mqtt_client_id
        if not self.settings.mqtt_username and client_id == "symbiot-backend":
            client_id = f"{client_id}-{self.settings.mqtt_topic_prefix}"
        prefix = self.settings.mqtt_topic_prefix
        delay = 1
        while True:
            try:
                async with aiomqtt.Client(
                    hostname=self.settings.mqtt_host, port=self.settings.mqtt_port,
                    username=self.settings.mqtt_username or None,
                    password=self.settings.mqtt_password.get_secret_value() or None,
                    identifier=client_id, tls_context=context,
                    clean_session=True, keepalive=15, timeout=10,
                    max_queued_incoming_messages=1000,
                ) as client:
                    for topic in (f"{prefix}/+/telemetry", f"{prefix}/+/status"):
                        codes = await client.subscribe(topic, qos=1)
                        if any(getattr(code, "is_failure", False) or int(getattr(code, "value", code)) >= 128 for code in codes):
                            raise aiomqtt.MqttError("Subscription rejected")
                    self.client, self.connected = client, True
                    delay = 1
                    async for message in client.messages:
                        await self.handle(str(message.topic), bytes(message.payload), message.retain)
            except (aiomqtt.MqttError, OSError, SQLAlchemyError):
                # Do not log credentials, connection URLs, or packet contents.
                log.warning("MQTT bridge interrupted; retrying in %s seconds", delay)
            finally:
                self.client, self.connected = None, False
                self.last_seen.clear()
                self.states.clear()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def command(self, device_id: str, command: Command, owner: str):
        if self.settings.open_test_mode:
            raise HTTPException(403, "Commands are unavailable in open test mode")
        device = await self.storage.access(device_id, owner, control=True)
        if device["lifecycle"] != "active" or command.target not in device["targets"]:
            raise HTTPException(409, "Device is not active or target is unavailable")
        capability = Capabilities.model_validate(device["capabilities"])
        channel = capability.channels.get(command.target)
        if not channel or channel.direction != "output" or not channel.accepts(command.state):
            raise HTTPException(422, "Command does not match the project's declared output type or range")
        command_id = command.request_id or str(uuid.uuid4())
        existing = await self.storage.one(select(commands).where(commands.c.id == command_id))
        if existing:
            if existing["owner"] != device["owner"] or existing["device_id"] != device_id or existing["target"] != command.target or not same_value(existing["state"], command.state):
                raise HTTPException(409, "Command request ID was already used")
            return existing
        if not self.client or not self.connected or self.status(device_id) != "online":
            raise ConnectionError("Device is not currently online")
        now = time.monotonic()
        if now - self.command_times.get(device_id, -10) < 1:
            raise BlockingIOError("Wait one second between device commands")
        self.command_times[device_id] = now
        now = int(time.time())
        value = {"id": command_id, "device_id": device_id, "owner": device["owner"], "target": command.target,
            "state": command.state, "status": "queued", "created_at": now, "expires_at": now + 15}
        await self.storage.execute(insert(commands).values(**value))
        wire = {"command_id": command_id, "target": command.target, "state": command.state, "expires_at": now + 15}
        try:
            await self.client.publish(f"{self.settings.mqtt_topic_prefix}/{device_id}/cmd", json.dumps(wire), qos=1, retain=False)
            status = "published"
        except aiomqtt.MqttError:
            # Never silently retry a command whose broker delivery is uncertain.
            status = "delivery_unknown"
        await self.storage.execute(update(commands).where(commands.c.id == command_id, commands.c.status == "queued").values(status=status))
        return await self.storage.one(select(commands).where(commands.c.id == command_id))
