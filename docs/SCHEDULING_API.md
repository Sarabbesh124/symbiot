# Scheduling API and external solver contract

This is an **advisory planning foundation**, not an optimizer, dispatcher, live
meter, or appliance controller. It never sends MQTT commands. Appliance power,
tariffs, solar and job statuses are user-supplied planning inputs. Solar entries
must identify themselves as `forecast` or `simulation`; neither is real telemetry.
Schedule `source` must be `external` or `simulation`, and all schedule alerts are
projections, not observations. Existing device telemetry stays in its existing
API and database tables.

All routes below are under `/api/scheduling`, use the existing session and CSRF
rules, and are scoped to the current account. In open-test mode the existing
local test identity applies. Scheduling records are personal to that account;
device sharing does not grant access to another person's scheduling records.
There is no appliance-to-device mapping or automatic execution. `PUMP ON`, relay
commands, and other physical actions are outside this API. Cancelling a job or
setting its status does not stop, start, or verify an appliance.

## Units and conventions

- Timestamps ending in `_ts` are integer Unix **UTC seconds**; intervals are
  half-open `[start_ts, end_ts)`. `created_at` and `updated_at` are Unix seconds;
  schedule `created_at` may contain a fractional part.
- Power is watts, durations are seconds, and tariff prices are currency units
  per kWh. Currency is a three-letter uppercase code supplied by the user.
- Priority is an integer from 0 to 100, with a higher number meaning greater
  priority. This API does not impose an optimization objective.
- `power_limit_w` is a maximum **sum of rated appliance load**, not grid import.
  Solar availability is an input for an external optimizer; it is not subtracted
  from the load limit. Tariff and solar intervals cannot overlap within their
  respective lists. Gaps are unspecified, not zero or free electricity.
- The API does not infer power, duration, deadline, priority, interruptibility,
  tariff, or solar values from firmware or device telemetry.

## Inputs and jobs

`GET /settings` returns the saved settings or `{"configured": false}`.
`PATCH /settings` replaces the complete settings object:

```json
{
  "power_limit_w": 2000,
  "currency": "USD",
  "tariffs": [{"start_ts": 1800000000, "end_ts": 1800003600, "price_per_kwh": 0.25}],
  "solar": [{"start_ts": 1800000000, "end_ts": 1800003600, "available_w": 400, "source": "forecast"}]
}
```

`GET /appliances`, `GET /appliances/{id}`, and `POST /appliances` list, read,
and create appliance definitions. `PATCH /appliances/{id}` replaces the full
definition. Example:

```json
{"name":"Fan", "rated_power_w":30, "priority":50, "duration_s":1800,
 "deadline_ts":1800003600, "interruptible":false}
```

`POST /jobs` takes `{"appliance_id":"...", "earliest_start_ts":1800000000}`.
It copies the appliance's current parameters into a new `pending` job. Later
appliance edits do not silently alter existing jobs. `GET /jobs` and
`GET /jobs/{id}` return jobs. `PATCH /jobs/{id}` edits pending jobs using any of
`earliest_start_ts`, `deadline_ts`, `duration_s`, `priority`, `rated_power_w`,
or `interruptible`. The same route accepts `status`: the permitted manual
transitions are `pending` → `running` → `completed`. `POST /jobs/{id}/cancel`
marks a pending or running job `cancelled`; repeating cancellation is safe.
Completed and cancelled jobs are immutable. These statuses are user-reported
planning state, not confirmed device or physical state.

## External MILP scheduler handoff

1. Fetch `GET /inputs`. It returns `schema_version: 1`, `settings`, `appliances`,
   `jobs`, and an opaque `input_revision`. Settings may be `null` until configured. Use only
   `pending` jobs for a schedule. Inputs include no live telemetry.
2. Solve externally. The team implementing the solver owns the objective,
   discretization, tariff and solar interpretation, infeasibility handling, and
   any additional constraints. The backend does not invoke a solver.
3. Submit `POST /schedules` with the exact revision and explicit provenance:

```json
{
  "input_revision": "<64-character input_revision from GET /inputs>",
  "source": "external",
  "entries": [{"job_id":"<pending job id>", "start_ts":1800000000, "end_ts":1800001800}]
}
```

The API returns `409` if the input revision is stale or settings are absent.
It returns `422` for malformed intervals, foreign or non-pending jobs, starts
before release, overlapping segments for the same job, split non-interruptible
jobs, or a scheduled job whose total segment duration differs from its required
duration. Jobs may be omitted; an empty schedule is permitted. A job finishing
after its deadline or a projected total rated load above the shared limit is
stored with an alert rather than silently accepted as feasible. Slots touching
at an endpoint do not overlap. The external scheduler must inspect `alerts`;
the response is not a feasibility certificate. Prices, solar, missing jobs,
device mapping, real demand, and physical constraints are not validated as an
optimization solution. Stored schedules are immutable snapshots of their inputs.

`GET /schedules` returns up to 100 newest schedules and `GET /schedules/{id}`
returns the complete stored snapshot, entries, source, and projected alerts.
The same entries can be submitted with `source: "simulation"`; simulations are
only planning records and are never merged with telemetry.

## Alerts

`GET /alerts` returns user-reported unfinished jobs with past deadlines
(`deadline_expired`, basis `job_status`), pending jobs that cannot finish by
their deadline even if started immediately (`deadline_unachievable`, basis
`projection`), and deadline or power-limit violations from the newest schedule
(`deadline_violation` and `power_limit`, basis `planned`). It returns the
schedule ID and source. If current inputs differ from that schedule's snapshot,
`schedule_stale` is true and its old planned alerts are omitted; the historical
alerts remain available in the stored schedule. No alert represents an actual
measured overload or independently confirmed physical execution.

The API uses the existing single-process deployment assumption. Its in-process
lock serializes scheduling snapshots and writes within that process; multiple
API workers or external database writers require database-level coordination
before production use.

## Local MILP solver

The optional local client in `backend/app/milp_solver.py` uses PuLP and its
bundled CBC solver. Install `backend/requirements-solver.txt` in a Python
environment alongside the backend dependencies. From `backend/`, for example:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-solver.txt
.\.venv\Scripts\python.exe -m app.milp_solver --start 1800000000 --end 1800014400 --slot-seconds 900
```

Times are UTC Unix seconds. The dry run reads `/auth/session` and `/inputs`,
then prints an advisory result without writing anything. To store an optimal
result, add `--submit`: the client posts `source: "external"`, the exact input
revision and generated segments to `/api/scheduling/schedules`. A `409` means
inputs changed; fetch and solve again. No commands or MQTT operations are made.
The URL is restricted to loopback HTTP. Open-test mode works without a session;
for a commissioned local session, `--cookie-file` accepts a Mozilla-format
cookie jar and `--origin` must match an allowed frontend origin. Cookie files
are sensitive: store them privately and never commit or paste their contents.

All pending jobs must be scheduled. Every job duration must be an exact multiple
of the selected slot length; the horizon must be an exact number of slots and
is limited to 672 slots and 100 jobs. Release times are rounded **up** by only
allowing slots starting after release; hard deadlines are respected by only
allowing slots ending by the deadline. Consequently, `infeasible` means
infeasible **on that grid and horizon**, not necessarily in continuous time.
Choose a finer grid when alignment matters. The client rejects missing tariff
or solar coverage, including gaps, instead of assuming zero. A known zero solar
interval must be supplied explicitly. Tariff and solar boundaries inside a slot
are evaluated separately. Solar offsets purchased energy but does not reduce
the shared rated-load limit, and exports have no credit.

The objective adds energy cost to `priority_cost_per_hour × (1 + priority/100)`
times each job's completion time measured from horizon start. The default
priority weight is 0.001 currency units per hour. It is a trade-off, not a
strict priority ordering. By default deadlines are hard constraints. Explicit
`--allow-late` permits late completion within the horizon and adds
`deadline_penalty_per_hour × (1 + priority/100)` per late hour (default 100
currency units). Late plans are returned as `optimal_late`, with late jobs and
the backend's projected alerts if submitted. Set the weights with the matching
CLI flags. Neither weights nor resulting costs represent measured bills.

`optimal` and `optimal_late` require CBC to report proven optimality. An
infeasible model returns no entries; a time limit or solver failure returns
`not_solved` or `error`, and never submits an incumbent as an optimal result.
The output energy cost excludes the priority and deadline penalty terms, which
are included in `objective`. Rerun after changes to planning inputs. This is
an advisory optimizer, not a dispatcher or physical protection system.
