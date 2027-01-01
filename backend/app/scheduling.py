"""Owner-scoped planning APIs. They never dispatch device commands."""
import asyncio
import hashlib
import json
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import insert, select, update

from .db import appliances, jobs, schedules, scheduling_settings


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Interval(StrictModel):
    start_ts: int = Field(gt=0, le=253402300799)
    end_ts: int = Field(gt=0, le=253402300799)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_ts <= self.start_ts:
            raise ValueError("end_ts must be after start_ts")
        return self


class Tariff(Interval):
    price_per_kwh: float = Field(ge=0, le=1000000)


class Solar(Interval):
    available_w: float = Field(ge=0, le=1000000000)
    source: Literal["forecast", "simulation"]


class SettingsInput(StrictModel):
    power_limit_w: float = Field(gt=0, le=1000000000)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    tariffs: list[Tariff] = Field(default_factory=list, max_length=200)
    solar: list[Solar] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def no_overlaps(self):
        for intervals in (self.tariffs, self.solar):
            ordered = sorted(intervals, key=lambda item: item.start_ts)
            if any(right.start_ts < left.end_ts for left, right in zip(ordered, ordered[1:])):
                raise ValueError("Intervals of the same type cannot overlap")
        return self


class ApplianceInput(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    rated_power_w: float = Field(gt=0, le=1000000000)
    priority: int = Field(ge=0, le=100)
    duration_s: int = Field(gt=0, le=31536000)
    deadline_ts: int = Field(gt=0, le=253402300799)
    interruptible: bool

    @model_validator(mode="after")
    def nonblank(self):
        if not self.name.strip():
            raise ValueError("Name cannot be blank")
        self.name = self.name.strip()
        return self


class JobCreate(StrictModel):
    appliance_id: str = Field(min_length=1, max_length=36)
    earliest_start_ts: int = Field(gt=0, le=253402300799)


class JobPatch(StrictModel):
    earliest_start_ts: int | None = Field(default=None, gt=0, le=253402300799)
    deadline_ts: int | None = Field(default=None, gt=0, le=253402300799)
    duration_s: int | None = Field(default=None, gt=0, le=31536000)
    priority: int | None = Field(default=None, ge=0, le=100)
    rated_power_w: float | None = Field(default=None, gt=0, le=1000000000)
    interruptible: bool | None = None
    status: Literal["running", "completed"] | None = None

    @model_validator(mode="after")
    def no_nulls(self):
        if not self.model_fields_set or any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Provide non-null fields to update")
        return self


class Slot(Interval):
    job_id: str = Field(min_length=1, max_length=36)


class ScheduleInput(StrictModel):
    input_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    source: Literal["external", "simulation"]
    entries: list[Slot] = Field(max_length=500)


def visible(row):
    return {key: value for key, value in row.items() if key != "owner"}


def revision(snapshot):
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def evaluate_schedule(snapshot, slots):
    """Validate structural rules and report projected, never measured, violations."""
    job_map = {job["id"]: job for job in snapshot["jobs"] if job["status"] == "pending"}
    by_job = {}
    for slot in slots:
        job = job_map.get(slot["job_id"])
        if not job:
            raise HTTPException(422, "Each entry must reference an owned pending job")
        if slot["start_ts"] < job["earliest_start_ts"]:
            raise HTTPException(422, "An entry starts before its job's earliest start")
        by_job.setdefault(slot["job_id"], []).append(slot)

    alerts = []
    changes = {}
    for job_id, job_slots in by_job.items():
        job = job_map[job_id]
        ordered = sorted(job_slots, key=lambda item: item["start_ts"])
        if any(right["start_ts"] < left["end_ts"] for left, right in zip(ordered, ordered[1:])):
            raise HTTPException(422, "A job's entries cannot overlap")
        if not job["interruptible"] and len(ordered) != 1:
            raise HTTPException(422, "A non-interruptible job needs one continuous entry")
        if sum(item["end_ts"] - item["start_ts"] for item in ordered) != job["duration_s"]:
            raise HTTPException(422, "Scheduled duration must equal the job duration")
        finish = ordered[-1]["end_ts"]
        if finish > job["deadline_ts"]:
            alerts.append({"type": "deadline_violation", "basis": "planned", "job_id": job_id,
                           "deadline_ts": job["deadline_ts"], "finish_ts": finish})
        for slot in ordered:
            changes[slot["start_ts"]] = changes.get(slot["start_ts"], 0) + job["rated_power_w"]
            changes[slot["end_ts"]] = changes.get(slot["end_ts"], 0) - job["rated_power_w"]
    instants = sorted(changes)
    power = 0.0
    for index, instant in enumerate(instants[:-1]):
        power += changes[instant]
        if power > snapshot["settings"]["power_limit_w"] + 1e-9:
            alerts.append({"type": "power_limit", "basis": "planned", "start_ts": instant,
                           "end_ts": instants[index + 1], "planned_w": round(power, 6),
                           "limit_w": snapshot["settings"]["power_limit_w"]})
    return alerts


def scheduling_router(store, accounts):
    router = APIRouter(prefix="/api/scheduling", tags=["scheduling"])
    # The deployment is intentionally single-process; serialize planning writes and snapshots.
    lock = asyncio.Lock()

    async def rows(table, owner):
        async with store.engine.connect() as connection:
            result = await connection.execute(select(table).where(table.c.owner == owner).order_by(table.c.id))
            return [visible(dict(row)) for row in result.mappings()]

    async def owned(table, item_id, owner):
        row = await store.one(select(table).where(table.c.id == item_id, table.c.owner == owner))
        if not row:
            raise HTTPException(404, "Scheduling record not found")
        return row

    async def snapshot(owner):
        settings = await store.one(select(scheduling_settings).where(scheduling_settings.c.owner == owner))
        return {"schema_version": 1, "settings": visible(settings) if settings else None,
                "appliances": await rows(appliances, owner), "jobs": await rows(jobs, owner)}

    @router.get("/settings")
    async def get_settings(user=Depends(accounts.current)):
        row = await store.one(select(scheduling_settings).where(scheduling_settings.c.owner == user["owner"]))
        return visible(row) if row else {"configured": False}

    @router.patch("/settings")
    async def set_settings(body: SettingsInput, user=Depends(accounts.current)):
        owner = user["owner"]
        values = {**body.model_dump(), "updated_at": int(time.time())}
        # Canonical order avoids revisions changing solely because inputs were reordered.
        values["tariffs"].sort(key=lambda item: item["start_ts"])
        values["solar"].sort(key=lambda item: item["start_ts"])
        async with lock, store.engine.begin() as connection:
            found = await connection.scalar(select(scheduling_settings.c.owner).where(scheduling_settings.c.owner == owner))
            if found:
                await connection.execute(update(scheduling_settings).where(scheduling_settings.c.owner == owner).values(**values))
            else:
                await connection.execute(insert(scheduling_settings).values(owner=owner, **values))
        return values

    @router.get("/appliances")
    async def list_appliances(user=Depends(accounts.current)):
        return await rows(appliances, user["owner"])

    @router.post("/appliances", status_code=201)
    async def create_appliance(body: ApplianceInput, user=Depends(accounts.current)):
        row = {"id": str(uuid.uuid4()), "owner": user["owner"], **body.model_dump()}
        async with lock:
            await store.execute(insert(appliances).values(**row))
        return visible(row)

    @router.get("/appliances/{item_id}")
    async def get_appliance(item_id: str, user=Depends(accounts.current)):
        return visible(await owned(appliances, item_id, user["owner"]))

    @router.patch("/appliances/{item_id}")
    async def update_appliance(item_id: str, body: ApplianceInput, user=Depends(accounts.current)):
        async with lock:
            await owned(appliances, item_id, user["owner"])
            await store.execute(update(appliances).where(appliances.c.id == item_id, appliances.c.owner == user["owner"]).values(**body.model_dump()))
            return visible(await owned(appliances, item_id, user["owner"]))

    @router.get("/jobs")
    async def list_jobs(user=Depends(accounts.current)):
        return await rows(jobs, user["owner"])

    @router.post("/jobs", status_code=201)
    async def create_job(body: JobCreate, user=Depends(accounts.current)):
        async with lock:
            appliance = await owned(appliances, body.appliance_id, user["owner"])
            if body.earliest_start_ts >= appliance["deadline_ts"]:
                raise HTTPException(422, "Earliest start must precede deadline")
            now = int(time.time())
            row = {"id": str(uuid.uuid4()), "owner": user["owner"], "appliance_id": appliance["id"],
                   **{key: appliance[key] for key in ("name", "rated_power_w", "priority", "duration_s", "deadline_ts", "interruptible")},
                   "earliest_start_ts": body.earliest_start_ts, "status": "pending", "created_at": now, "updated_at": now}
            await store.execute(insert(jobs).values(**row))
            return visible(row)

    @router.get("/jobs/{item_id}")
    async def get_job(item_id: str, user=Depends(accounts.current)):
        return visible(await owned(jobs, item_id, user["owner"]))

    @router.patch("/jobs/{item_id}")
    async def update_job(item_id: str, body: JobPatch, user=Depends(accounts.current)):
        async with lock:
            row = await owned(jobs, item_id, user["owner"])
            changes = body.model_dump(exclude_unset=True)
            if row["status"] in {"completed", "cancelled"}:
                raise HTTPException(409, "Terminal jobs cannot be changed")
            if row["status"] != "pending" and any(key != "status" for key in changes):
                raise HTTPException(409, "Only pending jobs can be edited")
            if "status" in changes and (row["status"], changes["status"]) not in {("pending", "running"), ("running", "completed")}:
                raise HTTPException(409, "Invalid job status transition")
            if changes.get("earliest_start_ts", row["earliest_start_ts"]) >= changes.get("deadline_ts", row["deadline_ts"]):
                raise HTTPException(422, "Earliest start must precede deadline")
            changes["updated_at"] = int(time.time())
            await store.execute(update(jobs).where(jobs.c.id == item_id, jobs.c.owner == user["owner"]).values(**changes))
            return visible(await owned(jobs, item_id, user["owner"]))

    @router.post("/jobs/{item_id}/cancel")
    async def cancel_job(item_id: str, user=Depends(accounts.current)):
        async with lock:
            row = await owned(jobs, item_id, user["owner"])
            if row["status"] == "completed":
                raise HTTPException(409, "Completed jobs cannot be cancelled")
            if row["status"] != "cancelled":
                await store.execute(update(jobs).where(jobs.c.id == item_id, jobs.c.owner == user["owner"]).values(status="cancelled", updated_at=int(time.time())))
            return visible(await owned(jobs, item_id, user["owner"]))

    @router.get("/inputs")
    async def get_inputs(user=Depends(accounts.current)):
        async with lock:
            value = await snapshot(user["owner"])
            return {"input_revision": revision(value), **value}

    @router.post("/schedules", status_code=201)
    async def create_schedule(body: ScheduleInput, user=Depends(accounts.current)):
        async with lock:
            current = await snapshot(user["owner"])
            if not current["settings"]:
                raise HTTPException(409, "Configure the shared power limit first")
            if revision(current) != body.input_revision:
                raise HTTPException(409, "Scheduling inputs changed; fetch a fresh snapshot")
            entries = [entry.model_dump() for entry in body.entries]
            alerts = evaluate_schedule(current, entries)
            row = {"id": str(uuid.uuid4()), "owner": user["owner"], "created_at": time.time(),
                   "input_revision": body.input_revision, "source": body.source, "entries": entries,
                   "input_snapshot": current, "alerts": alerts}
            await store.execute(insert(schedules).values(**row))
            return visible(row)

    @router.get("/schedules")
    async def list_schedules(user=Depends(accounts.current)):
        async with store.engine.connect() as connection:
            result = await connection.execute(select(schedules).where(schedules.c.owner == user["owner"]).order_by(schedules.c.created_at.desc(), schedules.c.id.desc()).limit(100))
            return [visible(dict(row)) for row in result.mappings()]

    @router.get("/schedules/{item_id}")
    async def get_schedule(item_id: str, user=Depends(accounts.current)):
        return visible(await owned(schedules, item_id, user["owner"]))

    @router.get("/alerts")
    async def get_alerts(user=Depends(accounts.current)):
        async with lock:
            current = await snapshot(user["owner"])
            now = int(time.time())
            alerts = [{"type": "deadline_expired", "basis": "job_status", "job_id": job["id"],
                       "deadline_ts": job["deadline_ts"]} for job in current["jobs"]
                      if job["status"] in {"pending", "running"} and job["deadline_ts"] < now]
            alerts.extend({"type": "deadline_unachievable", "basis": "projection", "job_id": job["id"],
                           "deadline_ts": job["deadline_ts"],
                           "earliest_finish_ts": max(now, job["earliest_start_ts"]) + job["duration_s"]}
                          for job in current["jobs"] if job["status"] == "pending" and job["deadline_ts"] >= now
                          and max(now, job["earliest_start_ts"]) + job["duration_s"] > job["deadline_ts"])
            latest = await store.one(select(schedules).where(schedules.c.owner == user["owner"]).order_by(schedules.c.created_at.desc(), schedules.c.id.desc()).limit(1))
            if latest:
                stale = latest["input_revision"] != revision(current)
                return {"alerts": alerts + ([] if stale else latest["alerts"]), "schedule_id": latest["id"],
                        "schedule_source": latest["source"], "schedule_stale": stale}
            return {"alerts": alerts, "schedule_id": None, "schedule_source": None, "schedule_stale": False}

    return router
