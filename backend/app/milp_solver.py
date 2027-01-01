"""Local advisory MILP scheduler. This module never sends device commands."""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pulp


class SolverInputError(ValueError):
    """The requested model cannot be constructed from the supplied inputs."""


def _intervals(items, start, end, value_key):
    """Return exact coverage pieces; a gap is unknown, never implicitly zero."""
    result = []
    cursor = start
    for item in sorted(items, key=lambda value: value["start_ts"]):
        left, right = max(start, item["start_ts"]), min(end, item["end_ts"])
        if right <= left:
            continue
        if left != cursor:
            raise SolverInputError(f"Missing or overlapping {value_key} coverage in planning horizon")
        value = item[value_key]
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise SolverInputError(f"Invalid {value_key} value")
        result.append((left, right, float(value)))
        cursor = right
    if cursor != end:
        raise SolverInputError(f"Missing {value_key} coverage in planning horizon")
    return result


def _pieces(tariffs, solar, start, end):
    """Split on both sources' boundaries so solar offset is calculated exactly."""
    prices = _intervals(tariffs, start, end, "price_per_kwh")
    sunshine = _intervals(solar, start, end, "available_w")
    points = sorted({start, end, *(point for left, right, _ in prices + sunshine for point in (left, right))})
    return [(left, right,
             next(v for a, b, v in prices if a <= left and right <= b),
             next(v for a, b, v in sunshine if a <= left and right <= b))
            for left, right in zip(points, points[1:])]


def solve(inputs, start_ts, end_ts, slot_seconds=900, allow_late=False,
          priority_cost_per_hour=0.001, deadline_penalty_per_hour=100.0,
          time_limit=30):
    """Solve all pending jobs; feasibility is relative to the requested time grid.

    The objective is grid-energy cost plus weighted completion time and, only
    when explicitly enabled, weighted tardiness. Currency weights are per hour.
    Solar offsets grid import, not the total rated-load power limit.
    """
    if inputs.get("schema_version") != 1 or not inputs.get("settings"):
        raise SolverInputError("Scheduling schema 1 and configured settings are required")
    if not isinstance(start_ts, int) or not isinstance(end_ts, int) or start_ts <= 0 or end_ts <= start_ts:
        raise SolverInputError("Provide a positive UTC start and a later UTC end")
    if not isinstance(slot_seconds, int) or slot_seconds <= 0 or (end_ts - start_ts) % slot_seconds:
        raise SolverInputError("The horizon must contain a whole number of positive-length slots")
    count = (end_ts - start_ts) // slot_seconds
    if count > 672:
        raise SolverInputError("Horizon exceeds 672 slots; choose a coarser grid or shorter horizon")
    if not all(math.isfinite(v) and v >= 0 for v in (priority_cost_per_hour, deadline_penalty_per_hour)):
        raise SolverInputError("Objective weights must be finite and nonnegative")
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise SolverInputError("Time limit must be positive")
    settings = inputs["settings"]
    limit = settings.get("power_limit_w")
    if not isinstance(limit, (int, float)) or not math.isfinite(limit) or limit <= 0:
        raise SolverInputError("A positive finite shared power limit is required")
    jobs = [job for job in inputs.get("jobs", []) if job.get("status") == "pending"]
    if not jobs:
        return {"status": "no_jobs", "entries": [], "message": "No pending jobs to schedule."}
    if len(jobs) > 100 or len({job.get("id") for job in jobs}) != len(jobs):
        raise SolverInputError("At most 100 uniquely identified pending jobs are supported")
    for job in jobs:
        if not isinstance(job.get("id"), str) or not job["id"]:
            raise SolverInputError("Every pending job needs an ID")
        if not isinstance(job.get("duration_s"), int) or job["duration_s"] <= 0 or job["duration_s"] % slot_seconds:
            raise SolverInputError("Job durations must be positive multiples of slot_seconds")
        if not isinstance(job.get("earliest_start_ts"), int) or not isinstance(job.get("deadline_ts"), int):
            raise SolverInputError("Job release and deadline must be UTC seconds")
        if not isinstance(job.get("interruptible"), bool) or not isinstance(job.get("priority"), int) or not 0 <= job["priority"] <= 100:
            raise SolverInputError("Job interruptibility or priority is invalid")
        if not isinstance(job.get("rated_power_w"), (int, float)) or not math.isfinite(job["rated_power_w"]) or job["rated_power_w"] <= 0:
            raise SolverInputError("Job power must be positive and finite")

    pieces = [_pieces(settings.get("tariffs", []), settings.get("solar", []),
                      start_ts + t * slot_seconds, start_ts + (t + 1) * slot_seconds)
              for t in range(count)]
    model = pulp.LpProblem("gridmend_advisory_schedule", pulp.LpMinimize)
    running = {(j, t): pulp.LpVariable(f"running_{j}_{t}", cat="Binary")
               for j in range(len(jobs)) for t in range(count)}
    costs, urgency, late_costs = [], [], []
    for j, job in enumerate(jobs):
        length = job["duration_s"] // slot_seconds
        for t in range(count):
            left, right = start_ts + t * slot_seconds, start_ts + (t + 1) * slot_seconds
            if left < job["earliest_start_ts"] or (not allow_late and right > job["deadline_ts"]):
                model += running[j, t] == 0
        model += pulp.lpSum(running[j, t] for t in range(count)) == length
        if not job["interruptible"]:
            starts = {t: pulp.LpVariable(f"start_{j}_{t}", cat="Binary") for t in range(max(0, count - length + 1))}
            model += pulp.lpSum(starts.values()) == 1
            for t in range(count):
                model += running[j, t] == pulp.lpSum(var for begin, var in starts.items() if begin <= t < begin + length)
        completion = pulp.LpVariable(f"completion_{j}", lowBound=0, upBound=(end_ts - start_ts) / 3600)
        for t in range(count):
            model += completion >= ((t + 1) * slot_seconds / 3600) * running[j, t]
        weight = 1 + job["priority"] / 100
        urgency.append(priority_cost_per_hour * weight * completion)
        if allow_late:
            lateness = pulp.LpVariable(f"lateness_{j}", lowBound=0)
            model += lateness >= completion - (job["deadline_ts"] - start_ts) / 3600
            late_costs.append(deadline_penalty_per_hour * weight * lateness)
    for t in range(count):
        load = pulp.lpSum(job["rated_power_w"] * running[j, t] for j, job in enumerate(jobs))
        model += load <= limit
        for k, (left, right, price, solar) in enumerate(pieces[t]):
            grid = pulp.LpVariable(f"grid_{t}_{k}", lowBound=0)
            model += grid >= load - solar
            costs.append(grid * price * (right - left) / 3_600_000)
    model += pulp.lpSum(costs + urgency + late_costs)
    try:
        model.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit, threads=1))
    except pulp.PulpSolverError as exc:
        return {"status": "error", "entries": [], "message": f"MILP solver unavailable: {exc}"}
    status = pulp.LpStatus[model.status]
    # CBC can report an integer incumbent as Optimal after a time limit. Require
    # PuLP's distinct solution status to confirm proven optimality.
    if status != "Optimal" or model.sol_status != pulp.LpSolutionOptimal:
        return {"status": "infeasible" if status == "Infeasible" else "not_solved", "entries": [],
                "message": f"{status} for the chosen grid and horizon; no schedule submitted."}

    entries, late = [], []
    for j, job in enumerate(jobs):
        selected = [t for t in range(count) if pulp.value(running[j, t]) > 0.5]
        begin = previous = selected[0]
        for t in selected[1:] + [None]:
            if t is not None and t == previous + 1:
                previous = t
                continue
            entries.append({"job_id": job["id"], "start_ts": start_ts + begin * slot_seconds,
                            "end_ts": start_ts + (previous + 1) * slot_seconds})
            if t is not None:
                begin = previous = t
        finish = start_ts + (selected[-1] + 1) * slot_seconds
        if finish > job["deadline_ts"]:
            late.append({"job_id": job["id"], "late_seconds": finish - job["deadline_ts"]})
    if len(entries) > 500:
        raise SolverInputError("Solution exceeds the API limit of 500 segments; choose a coarser grid")
    # Recompute actual energy cost rather than relying on unconstrained grid
    # variables during zero-price intervals.
    energy_cost = 0.0
    for t in range(count):
        load = sum(job["rated_power_w"] for j, job in enumerate(jobs) if pulp.value(running[j, t]) > 0.5)
        for left, right, price, solar in pieces[t]:
            energy_cost += max(0, load - solar) * price * (right - left) / 3_600_000
    return {"status": "optimal_late" if late else "optimal", "entries": entries, "late_jobs": late,
            "energy_cost": energy_cost, "currency": settings["currency"],
            "objective": pulp.value(model.objective), "input_revision": inputs.get("input_revision")}


def api_client(base_url, cookie_file=None, origin="http://localhost:3000"):
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"} or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise SolverInputError("API URL must be a local HTTP origin without a path or credentials")
    cookies = http.cookiejar.MozillaCookieJar()
    if cookie_file:
        cookies.load(cookie_file, ignore_discard=True, ignore_expires=False)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    # Never forward a local session or schedule payload to a redirected host.
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPCookieProcessor(cookies))
    base = base_url.rstrip("/")

    def call(path, method="GET", payload=None, csrf=""):
        headers = {"Accept": "application/json", "Origin": origin}
        if payload is not None:
            headers.update({"Content-Type": "application/json", "X-CSRF-Token": csrf})
        req = urllib.request.Request(base + path, data=None if payload is None else json.dumps(payload).encode(), headers=headers, method=method)
        try:
            with opener.open(req, timeout=15) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            raise SolverInputError(f"API request failed with HTTP {exc.code}; refresh inputs or check your session") from None
        except urllib.error.URLError:
            raise SolverInputError("Local scheduling API is unreachable") from None
    return call


def main(argv=None):
    parser = argparse.ArgumentParser(description="Solve GridMend advisory schedules; no device commands are sent.")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--origin", default="http://localhost:3000")
    parser.add_argument("--cookie-file", help="Existing Mozilla-format session cookie file; never printed")
    parser.add_argument("--start", type=int, help="UTC Unix seconds; defaults to the next slot")
    parser.add_argument("--end", type=int, required=True, help="Planning horizon end in UTC Unix seconds")
    parser.add_argument("--slot-seconds", type=int, default=900)
    parser.add_argument("--allow-late", action="store_true", help="Permit explicitly labelled deadline violations")
    parser.add_argument("--priority-cost-per-hour", type=float, default=0.001)
    parser.add_argument("--deadline-penalty-per-hour", type=float, default=100.0)
    parser.add_argument("--time-limit", type=float, default=30)
    parser.add_argument("--submit", action="store_true", help="Store the resulting advisory external schedule")
    args = parser.parse_args(argv)
    try:
        if args.slot_seconds <= 0:
            raise SolverInputError("Slot length must be positive")
        start = args.start if args.start is not None else math.ceil(time.time() / args.slot_seconds) * args.slot_seconds
        api = api_client(args.api, args.cookie_file, args.origin)
        session = api("/auth/session")
        if not session.get("user"):
            raise SolverInputError("An authenticated local session or open-test mode is required")
        inputs = api("/api/scheduling/inputs")
        result = solve(inputs, start, args.end, args.slot_seconds, args.allow_late,
                       args.priority_cost_per_hour, args.deadline_penalty_per_hour, args.time_limit)
        if args.submit and result["status"] in {"optimal", "optimal_late"}:
            body = {"input_revision": inputs["input_revision"], "source": "external", "entries": result["entries"]}
            saved = api("/api/scheduling/schedules", "POST", body, session.get("csrf", ""))
            result["submitted_schedule_id"] = saved["id"]
            result["projected_alerts"] = saved["alerts"]
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result["status"] in {"optimal", "optimal_late", "no_jobs"} else 2
    except (SolverInputError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
