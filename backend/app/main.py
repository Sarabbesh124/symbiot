import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
import time
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import delete, update
from starlette.responses import JSONResponse
from starlette.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .accounts import Accounts, COOKIE
from .bridge import Bridge, Hub
from .broker_admin import HiveMQAdmin
from .config import Settings
from .db import devices as device_table, device_members, sessions
from .models import Claim, Command, NewDevice, Member, TEST_OWNER_ID
from .platform_store import PlatformStore
from .provisioning import Provisioning
from .limits import BodyLimit
from .scheduling import scheduling_router


def create_app(settings: Settings | None = None, admin=None):
    settings = settings or Settings()
    store = PlatformStore(settings.database_url)
    hub = Hub()
    bridge = Bridge(settings, store, hub)
    accounts = Accounts(settings, store)
    admin = admin or HiveMQAdmin(settings)
    provisioning = Provisioning(settings, store, admin)

    @asynccontextmanager
    async def lifespan(app):
        await store.start()
        if settings.open_test_mode:
            await store.ensure_open_operator()
        tasks = [asyncio.create_task(bridge.run())]
        if not settings.open_test_mode:
            tasks.append(asyncio.create_task(provisioning.maintenance()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await admin.close()
            await store.close()

    app = FastAPI(title="SYMBIOT", lifespan=lifespan)
    app.state.bridge, app.state.storage, app.state.hub = bridge, store, hub
    app.state.accounts, app.state.provisioning = accounts, provisioning
    accounts.install(app)
    app.include_router(scheduling_router(store, accounts))
    if settings.https_only:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=list({"localhost", "127.0.0.1", urlsplit(settings.frontend_url).hostname, urlsplit(settings.public_api_url).hostname}))
    app.add_middleware(BodyLimit)
    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["Content-Type", "X-CSRF-Token"])
    buckets = defaultdict(deque)

    @app.middleware("http")
    async def controls(request, call_next):
        if len(buckets) > 10000:
            buckets.clear()
        group = "claim" if request.url.path == "/api/device/claim" else "auth" if request.url.path.startswith("/auth/") else "api"
        key = (request.client.host if request.client else "unknown", group)
        now = time.monotonic()
        bucket = buckets[key]
        while bucket and bucket[0] < now - 60:
            bucket.popleft()
        if len(bucket) >= (20 if group == "claim" else 120 if group == "auth" else 300):
            return JSONResponse({"detail": "Too many requests; wait one minute"}, status_code=429, headers={"Retry-After": "60"})
        bucket.append(now)
        try:
            if int(request.headers.get("content-length", "0")) > 32768:
                return JSONResponse({"detail": "Request too large"}, status_code=413)
        except ValueError:
            return JSONResponse({"detail": "Invalid content length"}, status_code=400)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    def public_device(row):
        return {**row, "device_id": row["id"], "status": bridge.status(row["id"]) if row["lifecycle"] in {"waiting", "active"} else row["lifecycle"]}

    async def notify(device_id, owner, event):
        for user_id in await store.audiences(device_id, owner):
            hub.broadcast(user_id, event)

    @app.get("/health")
    async def health():
        return {"service": "SYMBIOT", "status": "ok"}

    @app.get("/ready")
    async def ready():
        if settings.open_test_mode:
            if not bridge.connected:
                raise HTTPException(503, "MQTT broker is not connected yet")
            try:
                await store.ready()
            except Exception:
                raise HTTPException(503, "Storage is unavailable") from None
            return {"status": "ready", "mode": "open_test"}
        if not bridge.connected or not accounts.configured or not provisioning.configured():
            raise HTTPException(503, "Platform services are not ready")
        try:
            await store.ready()
            await admin.preflight()
        except Exception:
            raise HTTPException(503, "Storage is unavailable") from None
        return {"status": "ready"}

    @app.get("/auth/session")
    async def session(request: Request):
        if settings.open_test_mode:
            return {
                "user": {"id": TEST_OWNER_ID, "name": "Open Test Workspace", "email": None},
                "login_available": False,
                "open_test_mode": True,
            }
        if not request.cookies.get(COOKIE):
            return {"user": None, "login_available": accounts.configured}
        row = await accounts.current(request)
        return {**await accounts.profile(row), "login_available": accounts.configured}

    @app.post("/auth/logout")
    async def logout(request: Request, user=Depends(accounts.current)):
        await accounts.logout(request.cookies.get(COOKIE, ""))
        request.session.clear()
        response = JSONResponse({"status": "signed_out"})
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/api/devices")
    async def devices(user=Depends(accounts.current)):
        return {"mqtt_connected": bridge.connected, "storage_mode": settings.storage_mode,
            "mqtt_host": settings.mqtt_host, "mqtt_port": settings.mqtt_port,
            "mqtt_topic_prefix": settings.mqtt_topic_prefix, "open_test_mode": settings.open_test_mode,
            "provisioning_available": provisioning.configured(),
            "devices": [public_device(row) for row in await store.list_devices(user["owner"])]}

    @app.post("/api/devices", status_code=201)
    async def register(body: NewDevice, user=Depends(accounts.current)):
        return public_device(await provisioning.create(user["owner"], body.name, body.board, body.device_id))

    @app.get("/api/devices/{device_id}")
    async def detail(device_id: str, user=Depends(accounts.current)):
        device = await store.access(device_id, user["owner"])
        return {"device": public_device(device),
            "history": await store.history(device["owner"], device_id, 50),
            "commands": await store.command_history(device_id, device["owner"])}

    @app.get("/api/devices/{device_id}/members")
    async def members(device_id: str, user=Depends(accounts.current)):
        await store.owned(device_id, user["owner"])
        return await store.members(device_id)

    @app.post("/api/devices/{device_id}/members")
    async def share(device_id: str, body: Member, user=Depends(accounts.current)):
        async with provisioning.lock:
            recipient = await store.share(device_id, user["owner"], body.user_id, body.role)
        hub.broadcast(recipient, {"type": "device_updated", "device_id": device_id})
        return {"status": "shared", "user_id": recipient, "role": body.role}

    @app.delete("/api/devices/{device_id}/members/{member_id}")
    async def unshare(device_id: str, member_id: str, user=Depends(accounts.current)):
        async with provisioning.lock:
            await store.owned(device_id, user["owner"])
            await store.execute(delete(device_members).where(device_members.c.device_id == device_id, device_members.c.user_id == member_id))
        hub.broadcast(member_id, {"type": "access_removed", "device_id": device_id})
        return {"status": "removed"}

    @app.patch("/api/devices/{device_id}")
    async def rename(device_id: str, body: NewDevice, user=Depends(accounts.current)):
        await store.owned(device_id, user["owner"])
        await store.execute(update(device_table).where(device_table.c.id == device_id).values(name=body.name))
        return public_device(await store.owned(device_id, user["owner"]))

    @app.get("/api/devices/{device_id}/history")
    async def history(device_id: str, limit: int = Query(50, ge=1, le=500), user=Depends(accounts.current)):
        device = await store.access(device_id, user["owner"])
        return await store.history(device["owner"], device_id, limit)

    @app.post("/api/devices/{device_id}/setup")
    async def setup(device_id: str, user=Depends(accounts.current)):
        return await provisioning.setup(device_id, user["owner"])

    @app.post("/api/devices/{device_id}/rotate")
    async def rotate(device_id: str, user=Depends(accounts.current)):
        return public_device(await provisioning.rotate(device_id, user["owner"]))

    @app.post("/api/devices/{device_id}/revoke")
    async def revoke(device_id: str, user=Depends(accounts.current)):
        result = await provisioning.revoke(device_id, user["owner"])
        await notify(device_id, user["owner"], {"type": "device_updated", "device_id": device_id})
        return result

    @app.delete("/api/devices/{device_id}")
    async def remove(device_id: str, user=Depends(accounts.current)):
        await store.owned(device_id, user["owner"])
        recipients = await store.audiences(device_id, user["owner"])
        result = await provisioning.revoke(device_id, user["owner"], delete=True)
        for recipient in recipients:
            hub.broadcast(recipient, {"type": "access_removed", "device_id": device_id})
        return result

    @app.post("/api/device/claim")
    async def claim(body: Claim):
        # This is a short-lived per-device claim capability, not a browser session.
        return await provisioning.claim(body.device_id, body.token)

    @app.post("/api/devices/{device_id}/commands", status_code=202)
    async def command(device_id: str, body: Command, user=Depends(accounts.current)):
        device = await store.access(device_id, user["owner"], control=True)
        if body.target not in device["targets"]:
            raise HTTPException(422, "Unknown control target")
        try:
            async with provisioning.lock:
                result = await bridge.command(device_id, body, user["owner"])
        except BlockingIOError:
            raise HTTPException(429, "Wait one second between commands") from None
        except ConnectionError:
            raise HTTPException(503, "Device is not online; no command was queued") from None
        await notify(device_id, device["owner"], {"type": "command", "device_id": device_id, "payload": result})
        return result

    @app.websocket("/ws")
    async def live(ws: WebSocket):
        if ws.headers.get("origin") not in settings.allowed_origins:
            await ws.close(code=1008)
            return
        if settings.open_test_mode:
            owner = TEST_OWNER_ID
            raw = ""
        else:
            raw = ws.cookies.get(COOKIE, "")
            try:
                user = await accounts.authenticate(raw)
            except HTTPException:
                await ws.close(code=1008)
                return
            owner = user["owner"]
        if len(hub.listeners.get(owner, ())) >= 4:
            await ws.close(code=1013)
            return
        await ws.accept()
        queue = hub.attach(owner)

        async def sender():
            await ws.send_json({"type": "ready"})
            checked = time.monotonic()
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), 15)
                except TimeoutError:
                    event = {"type": "heartbeat", "mqtt_connected": bridge.connected}
                if not settings.open_test_mode and time.monotonic() - checked >= 15:
                    try:
                        await accounts.authenticate(raw)
                    except HTTPException:
                        await ws.close(code=1008)
                        return
                    checked = time.monotonic()
                if event["type"] == "overflow":
                    await ws.close(code=1013)
                    return
                if event.get("device_id") and event["type"] not in {"access_removed", "device_updated"}:
                    try:
                        await store.access(event["device_id"], owner)
                    except HTTPException:
                        continue
                await asyncio.wait_for(ws.send_json(event), 5)

        async def receiver():
            while True:
                if len(await ws.receive_text()) > 1024:
                    await ws.close(code=1009)
                    return

        tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            pass
        finally:
            hub.detach(owner, queue)
            for task in tasks:
                task.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(*tasks, return_exceptions=True)

    if settings.serve_frontend:
        frontend = Path(__file__).resolve().parents[2] / "frontend" / "out"
        if not (frontend / "index.html").is_file():
            raise RuntimeError("Build the frontend before starting the combined preview")
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app()
