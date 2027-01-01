export type Interval = { start_ts: number; end_ts: number };
export type Tariff = Interval & { price_per_kwh: number };
export type Solar = Interval & { available_w: number; source: "forecast" | "simulation" };
export type Settings = { power_limit_w: number; currency: string; tariffs: Tariff[]; solar: Solar[]; updated_at?: number };
export type Appliance = { id: string; name: string; rated_power_w: number; priority: number; duration_s: number; deadline_ts: number; interruptible: boolean };
export type Job = Appliance & { appliance_id: string; earliest_start_ts: number; status: "pending" | "running" | "completed" | "cancelled" };
export type InputSnapshot = { schema_version: number; settings: Settings | null; appliances: Appliance[]; jobs: Job[] };
export type Inputs = InputSnapshot & { input_revision: string };
export type Entry = Interval & { job_id: string };
export type Alert = { type: string; basis: string; job_id?: string; start_ts?: number; end_ts?: number; planned_w?: number; limit_w?: number; deadline_ts?: number; finish_ts?: number; earliest_finish_ts?: number };
export type Schedule = { id: string; created_at: number; input_revision: string; source: "external" | "simulation"; entries: Entry[]; input_snapshot: InputSnapshot; alerts: Alert[] };
export type AlertResponse = { alerts: Alert[]; schedule_id: string | null; schedule_source: string | null; schedule_stale: boolean };
export type Scenario = { priceMultiplier: number; priceStart: number; priceEnd: number; solarFraction: number; solarStart: number; solarEnd: number; limitW: number; urgentW: number; urgentStart: number; urgentDuration: number; urgentDeadline: number };

// A local illustrative scenario: never submitted as a solver result or persisted.
export function makeDemoSchedule(nowSeconds: number): Schedule {
  const start = Math.ceil(nowSeconds / 3600) * 3600;
  const jobs: Job[] = ["fan", "pump"].map((name, index) => ({ id: `demo-${name}`, appliance_id: `demo-${name}`, name: `SIMULATED ${name}`, rated_power_w: 4, priority: 50 + index, duration_s: 3600, earliest_start_ts: start, deadline_ts: start + 10800, interruptible: false, status: "pending" }));
  return { id: "local-demo", created_at: start, input_revision: "local-demo", source: "simulation", entries: jobs.map((job) => ({ job_id: job.id, start_ts: start + 3600, end_ts: start + 7200 })), input_snapshot: { schema_version: 1, appliances: jobs, jobs, settings: { currency: "INR", power_limit_w: 7, tariffs: [{ start_ts: start, end_ts: start + 3600, price_per_kwh: 6 }, { start_ts: start + 3600, end_ts: start + 14400, price_per_kwh: 12 }], solar: [{ start_ts: start, end_ts: start + 14400, available_w: 1, source: "simulation" }] } }, alerts: [] };
}

export function scenarioPreset(schedule: Schedule, kind: "price" | "solar" | "limit" | "urgent"): Scenario | null {
  if (!schedule.entries.length || !schedule.input_snapshot.settings) return null;
  const start = Math.min(...schedule.entries.map((entry) => entry.start_ts));
  const end = Math.max(...schedule.entries.map((entry) => entry.end_ts));
  const limit = schedule.input_snapshot.settings.power_limit_w;
  return { priceMultiplier: kind === "price" ? 2 : 1, priceStart: start, priceEnd: end, solarFraction: kind === "solar" ? 0.5 : 1, solarStart: start, solarEnd: end, limitW: kind === "limit" ? limit * 0.75 : limit, urgentW: kind === "urgent" ? 2 : 0, urgentStart: start, urgentDuration: kind === "urgent" ? 1800 : 0, urgentDeadline: start + 900 };
}

export function toUtcInput(timestamp: number): string {
  return Number.isFinite(timestamp) && timestamp > 0 ? new Date(timestamp * 1000).toISOString().slice(0, 19) : "";
}

export function fromUtcInput(value: string): number {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/.test(value)) throw new Error("Enter a valid UTC date and time.");
  const normalized = value.length === 16 ? `${value}:00` : value;
  const milliseconds = Date.parse(`${normalized}Z`);
  if (!Number.isFinite(milliseconds) || milliseconds <= 0 || new Date(milliseconds).toISOString().slice(0, 19) !== normalized) throw new Error("Enter a valid UTC date and time after 1970-01-01.");
  return milliseconds / 1000;
}

export function baselineForCompletePlan(jobs: Job[], entries: Entry[]): Entry[] | null {
  const pending = jobs.filter((job) => job.status === "pending").sort((a, b) => a.earliest_start_ts - b.earliest_start_ts || a.id.localeCompare(b.id));
  if (!pending.length || entries.some((entry) => !pending.some((job) => job.id === entry.job_id))) return null;
  if (pending.some((job) => entries.filter((entry) => entry.job_id === job.id).reduce((sum, entry) => sum + entry.end_ts - entry.start_ts, 0) !== job.duration_s)) return null;
  let cursor = 0;
  return pending.map((job) => {
    const start = Math.max(cursor, job.earliest_start_ts);
    cursor = start + job.duration_s;
    return { job_id: job.id, start_ts: start, end_ts: cursor };
  });
}

// Planning-only estimate: missing tariff or solar coverage is unknown, never zero.
export function projectedCost(settings: Settings, jobs: Job[], entries: Entry[], scenario?: Scenario): number | null {
  const byId = new Map(jobs.map((job) => [job.id, job]));
  if (!entries.length || entries.some((entry) => !byId.has(entry.job_id) || entry.end_ts <= entry.start_ts)) return null;
  const urgent = scenario && scenario.urgentW > 0 && scenario.urgentDuration > 0 ? { start_ts: scenario.urgentStart, end_ts: scenario.urgentStart + scenario.urgentDuration } : null;
  const boundaries = [...entries.flatMap((entry) => [entry.start_ts, entry.end_ts]), ...settings.tariffs.flatMap((item) => [item.start_ts, item.end_ts]), ...settings.solar.flatMap((item) => [item.start_ts, item.end_ts]), ...(urgent ? [urgent.start_ts, urgent.end_ts] : []), ...(scenario && scenario.priceMultiplier > 1 ? [scenario.priceStart, scenario.priceEnd] : []), ...(scenario && scenario.solarFraction < 1 ? [scenario.solarStart, scenario.solarEnd] : [])];
  const points = Array.from(new Set(boundaries)).sort((a, b) => a - b);
  let cost = 0;
  for (let index = 0; index < points.length - 1; index++) {
    const start = points[index], end = points[index + 1];
    const load = entries.reduce((sum, entry) => sum + (entry.start_ts <= start && entry.end_ts >= end ? byId.get(entry.job_id)!.rated_power_w : 0), 0) + (urgent && urgent.start_ts <= start && urgent.end_ts >= end ? scenario!.urgentW : 0);
    if (load <= 0) continue;
    const tariff = settings.tariffs.find((item) => item.start_ts <= start && item.end_ts >= end);
    const solar = settings.solar.find((item) => item.start_ts <= start && item.end_ts >= end);
    if (!tariff || !solar) return null;
    const solarFraction = scenario && start >= scenario.solarStart && end <= scenario.solarEnd ? scenario.solarFraction : 1;
    const priceMultiplier = scenario && start >= scenario.priceStart && end <= scenario.priceEnd ? scenario.priceMultiplier : 1;
    const gridW = Math.max(0, load - solar.available_w * solarFraction);
    cost += gridW * (end - start) / 3_600_000 * tariff.price_per_kwh * priceMultiplier;
  }
  return Number.isFinite(cost) ? cost : null;
}

export function scenarioPowerAlerts(jobs: Job[], entries: Entry[], scenario: Scenario): { start_ts: number; end_ts: number; load_w: number }[] | null {
  const byId = new Map(jobs.map((job) => [job.id, job]));
  if (entries.some((entry) => !byId.has(entry.job_id) || entry.end_ts <= entry.start_ts)) return null;
  const urgent = scenario.urgentW > 0 && scenario.urgentDuration > 0 ? { start_ts: scenario.urgentStart, end_ts: scenario.urgentStart + scenario.urgentDuration } : null;
  if (!entries.length && !urgent) return null;
  const points = Array.from(new Set([...entries.flatMap((entry) => [entry.start_ts, entry.end_ts]), ...(urgent ? [urgent.start_ts, urgent.end_ts] : [])])).sort((a, b) => a - b);
  return points.slice(0, -1).flatMap((start, index) => {
    const end = points[index + 1];
    const load = entries.reduce((sum, entry) => sum + (entry.start_ts <= start && entry.end_ts >= end ? byId.get(entry.job_id)!.rated_power_w : 0), 0) + (urgent && urgent.start_ts <= start && urgent.end_ts >= end ? scenario.urgentW : 0);
    return load > scenario.limitW ? [{ start_ts: start, end_ts: end, load_w: load }] : [];
  });
}
