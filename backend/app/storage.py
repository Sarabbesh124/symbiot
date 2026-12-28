import time

from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from .db import metadata, events


class Storage:
    def __init__(self, url: str):
        self.engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)

    async def start(self):
        if self.engine.url.database == ":memory:":
            # Isolated unit-test databases only. Real databases require migrations.
            async with self.engine.begin() as connection:
                await connection.run_sync(metadata.create_all)
        else:
            async with self.engine.connect() as connection:
                revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
                if revision != "0002_project_capabilities":
                    raise RuntimeError("Run alembic upgrade head before starting SYMBIOT")

    async def ready(self):
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def save(self, owner: str, device_id: str, kind: str, payload: dict | str):
        event = {"type": kind, "device_id": device_id, "payload": payload, "received_at": int(time.time())}
        async with self.engine.begin() as connection:
            await connection.execute(insert(events).values(
                owner=owner, device_id=device_id, kind=kind,
                payload=payload, received_at=event["received_at"],
            ))
        return event

    async def history(self, owner: str, device_id: str, limit: int):
        query = select(events).where(
            events.c.owner == owner, events.c.device_id == device_id,
        ).order_by(events.c.id.desc()).limit(limit)
        async with self.engine.connect() as connection:
            return [dict(row) for row in (await connection.execute(query)).mappings()]

    async def close(self):
        await self.engine.dispose()
