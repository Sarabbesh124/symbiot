"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApplianceForm, JobForm, PlanForm, SettingsForm } from "./scheduling-forms";
import { CostAndScenario, IntervalChart, Timeline } from "./scheduling-visuals";
import { makeDemoSchedule, projectedCost, scenarioPowerAlerts, toUtcInput, type Alert, type AlertResponse, type Appliance, type Inputs, type Job, type Schedule } from "./scheduling-model";

type Request = (path: string, options?: RequestInit) => Promise<unknown>;
type Data = { inputs: Inputs; schedules: Schedule[]; alerts: AlertResponse };
const when = (timestamp: number) => `${toUtcInput(timestamp).replace("T", " ")} UTC`;

function AlertItem({ alert, jobs }: { alert: Alert; jobs: Job[] }) {
  const job = jobs.find((item) => item.id === alert.job_id);
  return <li><strong>{alert.type.replaceAll("_", " ")}</strong> · {alert.basis}{job ? ` · ${job.name} (${job.id.slice(0, 8)})` : alert.job_id ? ` · ${alert.job_id}` : ""}{alert.deadline_ts ? ` · deadline ${when(alert.deadline_ts)}` : ""}{alert.finish_ts ? ` · planned finish ${when(alert.finish_ts)}` : ""}{alert.earliest_finish_ts ? ` · earliest finish ${when(alert.earliest_finish_ts)}` : ""}{alert.start_ts && alert.end_ts ? ` · ${when(alert.start_ts)} to ${when(alert.end_ts)}` : ""}{alert.planned_w !== undefined ? ` · ${alert.planned_w} W / ${alert.limit_w} W limit` : ""}</li>;
}

export default function SchedulingDashboard({ request, onCostChange }: { request: Request; onCostChange?: (value: { value: string; context: string } | null) => void }) {
  const [data, setData] = useState<Data | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [warning, setWarning] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [applianceEdit, setApplianceEdit] = useState<Appliance | null>(null);
  const [jobEdit, setJobEdit] = useState<Job | null>(null);
  const [selectedPlan, setSelectedPlan] = useState("");
  const [demo, setDemo] = useState<Schedule | null>(null);
  const [settingsFormVersion, setSettingsFormVersion] = useState(0);
  const requestId = useRef(0);
  const busyRef = useRef(false);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    const id = ++requestId.current;
    try {
      const [inputs, schedules, alerts] = await Promise.all([
        request("/api/scheduling/inputs", { signal }),
        request("/api/scheduling/schedules", { signal }),
        request("/api/scheduling/alerts", { signal }),
      ]);
      const typedInputs = inputs as Inputs;
      const typedAlerts = alerts as AlertResponse;
      if (!typedInputs || typedInputs.schema_version !== 1 || typeof typedInputs.input_revision !== "string" ||
          !Array.isArray(typedInputs.appliances) || !Array.isArray(typedInputs.jobs) ||
          !Array.isArray(schedules) || !typedAlerts || !Array.isArray(typedAlerts.alerts)) {
        throw new Error("Unsupported or invalid scheduling API response");
      }
      if (signal?.aborted || id !== requestId.current) return;
      setData({ inputs: typedInputs, schedules: schedules as Schedule[], alerts: typedAlerts });
      setWarning("");
      setLoading(false);
    } catch (cause) {
      if (signal?.aborted || id !== requestId.current) return;
      const message = cause instanceof Error ? cause.message : String(cause);
      setWarning(`Could not load scheduling data: ${message}. Displayed planning data may be outdated.`);
      setLoading(false);
      throw cause;
    }
  }, [request]);

  useEffect(() => {
    const abort = new AbortController();
    const initial = setTimeout(() => { void refresh(abort.signal).catch(() => {}); }, 0);
    const interval = setInterval(() => { void refresh(abort.signal).catch(() => {}); }, 30000);
    return () => { abort.abort(); clearTimeout(initial); clearInterval(interval); };
  }, [refresh]);

  const save = useCallback(async (path: string, method: "POST" | "PATCH", body: unknown): Promise<boolean> => {
    if (busyRef.current || warning) return false;
    busyRef.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await request(`/api/scheduling${path}`, { method, body: JSON.stringify(body) });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
      busyRef.current = false;
      setBusy(false);
      return false;
    }
    setNotice("Planning data saved. No device command was sent.");
    try { await refresh(); } catch { setWarning("The change was saved, but refresh failed. Retry loading before making another change."); }
    busyRef.current = false;
    setBusy(false);
    return true;
  }, [request, refresh, warning]);

  const chosen = data?.schedules.find((item) => item.id === selectedPlan) ?? data?.schedules[0] ?? null;
  const stale = !!chosen && chosen.input_revision !== data?.inputs.input_revision;
  const latestPlan = data?.schedules[0] ?? null;
  useEffect(() => {
    if (!onCostChange) return;
    if (!chosen?.input_snapshot.settings) { onCostChange(null); return; }
    const settings = chosen.input_snapshot.settings;
    const cost = projectedCost(settings, chosen.input_snapshot.jobs, chosen.entries);
    const value = cost === null ? "Unavailable" : settings.currency === "INR" ? `₹${cost.toFixed(3)}` : `${settings.currency} ${cost.toFixed(3)}`;
    const context = `${chosen.source === "simulation" ? "Simulated plan" : "External plan"}${stale ? " · historical" : ""}${warning ? " · refresh failed" : ""}`;
    onCostChange({ value, context });
  }, [chosen, stale, warning, onCostChange]);
  const alertMismatch = !!data && (data.alerts.schedule_id !== (latestPlan?.id ?? null) ||
    (!!latestPlan && !data.alerts.schedule_stale && latestPlan.input_revision !== data.inputs.input_revision));
  const visibleAlerts = data?.alerts.alerts.filter((alert) => !alertMismatch || alert.basis !== "planned") ?? [];
  const blocked = busy || !!warning;
  const setFormError = (message: string) => { setNotice(""); setError(message); };
  return <section className="gridmend scheduling" aria-labelledby="schedule-title">
    <div className="gridmend-heading"><div><span className="eyebrow">GRIDMEND / PLANNING</span><h2 id="schedule-title">Appliance scheduling</h2><p className="muted">Account planning data · separate from live ESP32 telemetry and relay control.</p></div><button type="button" className="btn-secondary" disabled={busy} onClick={() => void refresh().catch(() => {})}>Refresh planning data</button></div>
    {loading && <div className="dashboard-section scheduling-notice" role="status">Loading planning data…</div>}
    {warning && <div className="dashboard-section scheduling-notice"><p className="banner banner-error" role="alert">{warning}</p><button type="button" onClick={() => void refresh().catch(() => {})}>Retry</button></div>}
    {error && <div className="dashboard-section scheduling-notice"><p className="banner banner-error" role="alert">{error}</p></div>}
    {notice && <div className="dashboard-section scheduling-notice"><p className="banner" role="status">{notice}</p></div>}
    {data && <>
      <div className="dashboard-section schedule-timeline-section"><div className="section-heading"><div><h3>Schedule timeline</h3><p>Saved plans are advisory and never dispatch relay commands.</p></div><span className="data-label">SAVED PLANS</span></div>
        {!data.schedules.length ? <p className="muted">No schedule has been saved. An external solver may submit one, or enter a manual simulation below.</p> : <><label className="field">Saved plan<select value={chosen?.id ?? ""} onChange={(e) => setSelectedPlan(e.target.value)}>{data.schedules.map((schedule) => <option key={schedule.id} value={schedule.id}>{schedule.source === "simulation" ? "Simulation" : "External plan"} · {when(schedule.created_at)} · {schedule.id.slice(0, 8)}</option>)}</select></label>{chosen && <><p className="muted">Source: {chosen.source === "simulation" ? "manual/simulated plan" : "externally submitted plan (reported source)"}. {stale ? "Historical: inputs have changed since this plan was saved." : "Based on current planning inputs."}</p><Timeline schedule={chosen} />{chosen.alerts.length > 0 && <><h4>Alerts saved with this plan</h4><ul className="schedule-alerts">{chosen.alerts.map((alert, index) => <AlertItem key={index} alert={alert} jobs={chosen.input_snapshot.jobs} />)}</ul></>}</>}</>}
        <details className="schedule-details"><summary>Enter a manual simulation plan</summary><p className="muted">Enter segments for pending jobs. The server checks duration and constraints and returns projected alerts; this does not run a solver or control devices.</p><PlanForm jobs={data.inputs.jobs} revision={data.inputs.input_revision} save={save} busy={blocked} onError={setFormError} /></details>
      </div>
      <div className="dashboard-section analytics-section" id="analytics"><div className="section-heading"><div><h3>Projected cost &amp; scenarios</h3><p>Estimates use the selected plan’s stored assumptions, never live meter data.</p></div><span className="demo-label">ESTIMATE / WHAT-IF</span></div>{chosen ? <CostAndScenario key={chosen.id} schedule={chosen} /> : <p className="muted">Save or receive a plan to compare projected costs and test scenarios.</p>}</div>
    </>}
    <div className="dashboard-section"><div className="section-heading"><div><h3>Hackathon demo</h3><p>Illustrative INR tariffs and simulated loads. Runs only in this browser; it does not change saved planning data or devices.</p></div><span className="demo-label">LOCAL SIMULATION</span></div>
      <div className="actions"><button type="button" onClick={() => setDemo(makeDemoSchedule(Date.now() / 1000))}>Load simulated demo</button>{demo && <button type="button" className="btn-secondary" onClick={() => setDemo(null)}>Close demo</button>}</div>
      {demo && demo.input_snapshot.settings && <div><p className="banner">SIMULATED DEMO · A manually constructed example, not a solver result. Times are generated automatically in UTC. The 7 W limit is planning data only.</p><div className="schedule-charts"><IntervalChart title="Illustrative demo tariff" unit="₹/kWh" intervals={demo.input_snapshot.settings.tariffs.map((item) => ({ ...item, value: item.price_per_kwh }))} /><IntervalChart title="Simulated solar" unit="W" intervals={demo.input_snapshot.settings.solar.map((item) => ({ ...item, value: item.available_w, label: "simulation" }))} /></div><h4>Example timeline</h4><Timeline schedule={demo} /><p>Projected demo load: 8 W against a 7 W simulated limit. {scenarioPowerAlerts(demo.input_snapshot.jobs, demo.entries, { priceMultiplier: 1, priceStart: 0, priceEnd: 0, solarFraction: 1, solarStart: 0, solarEnd: 0, limitW: 7, urgentW: 0, urgentStart: 0, urgentDuration: 0, urgentDeadline: 0 })?.length ? "Projected limit exceeded." : ""}</p><CostAndScenario key={demo.created_at} schedule={demo} /></div>}
    </div>
    {data && <>
      <div className="dashboard-section"><div className="section-heading"><div><h3>Shared power, tariffs &amp; solar</h3><p>Planning assumptions, not live measurements. Limit applies to total rated load.</p></div><span className="data-label">PLANNING INPUTS</span></div>
        {!data.inputs.settings && <p className="muted">No shared power limit configured yet.</p>}
        <SettingsForm key={settingsFormVersion} settings={data.inputs.settings} save={save} busy={blocked} onError={setFormError} onReload={() => setSettingsFormVersion((value) => value + 1)} />
        {data.inputs.settings && <div className="schedule-charts"><IntervalChart title="Electricity tariff" unit={`${data.inputs.settings.currency === "INR" ? "₹" : data.inputs.settings.currency}/kWh`} intervals={data.inputs.settings.tariffs.map((item) => ({ ...item, value: item.price_per_kwh }))} /><IntervalChart title="Solar availability" unit="W" intervals={data.inputs.settings.solar.map((item) => ({ ...item, value: item.available_w, label: item.source }))} /></div>}
      </div>
      <div className="dashboard-section"><div className="section-heading"><div><h3>Appliances</h3><p>Values are planning estimates; editing an appliance does not change existing jobs.</p></div><span className="data-label">PLANNING INPUTS</span></div>
        {!data.inputs.appliances.length ? <p className="muted">No appliances configured.</p> : <ul className="schedule-list">{data.inputs.appliances.map((item) => <li key={item.id}><div><strong>{item.name}</strong> · {item.rated_power_w} W · priority {item.priority} · {item.duration_s} s · deadline {when(item.deadline_ts)} · {item.interruptible ? "interruptible" : "continuous"}</div><button type="button" className="btn-secondary" disabled={blocked} onClick={() => setApplianceEdit(item)}>Edit appliance</button></li>)}</ul>}
        <h4>{applianceEdit ? `Edit ${applianceEdit.name}` : "Add an appliance"}</h4><ApplianceForm key={applianceEdit?.id ?? "new"} item={applianceEdit} save={save} busy={blocked} onDone={() => setApplianceEdit(null)} onError={setFormError} />
      </div>
      <div className="dashboard-section"><div className="section-heading"><div><h3>Jobs</h3><p>Status is user-reported planning state; cancellation does not control hardware.</p></div><span className="data-label">PLANNING DATA</span></div>
        {!data.inputs.jobs.length ? <p className="muted">No jobs yet. Configure an appliance to create one.</p> : <ul className="schedule-list">{data.inputs.jobs.map((job) => <li key={job.id}><div><strong>{job.name}</strong> · <span className="pill">{job.status}</span> · {job.rated_power_w} W · {job.duration_s} s · release {when(job.earliest_start_ts)} · deadline {when(job.deadline_ts)}</div><div className="actions">{job.status === "pending" && <><button type="button" className="btn-secondary" disabled={blocked} onClick={() => setJobEdit(job)}>Edit job</button><button type="button" className="btn-secondary" disabled={blocked} onClick={() => void save(`/jobs/${job.id}`, "PATCH", { status: "running" })}>Mark running (reported)</button></>}{job.status === "running" && <button type="button" className="btn-secondary" disabled={blocked} onClick={() => void save(`/jobs/${job.id}`, "PATCH", { status: "completed" })}>Mark completed (reported)</button>}{["pending", "running"].includes(job.status) && <button type="button" className="btn-danger" disabled={blocked} onClick={() => void save(`/jobs/${job.id}/cancel`, "POST", {})}>Cancel job</button>}</div></li>)}</ul>}
        <h4>{jobEdit ? `Edit ${jobEdit.name} job` : "Create a job"}</h4><JobForm key={jobEdit?.id ?? "new"} appliances={data.inputs.appliances} item={jobEdit} save={save} busy={blocked} onDone={() => setJobEdit(null)} onError={setFormError} />
      </div>
      <div className="dashboard-section" id="projected-alerts"><div className="section-heading"><div><h3>Projected alerts</h3><p>Computed from user-reported job status and the latest saved planning snapshot, not measured overload.</p></div><span className="demo-label">PROJECTED</span></div>
        {data.alerts.schedule_stale && <p className="banner">The latest plan is stale; its old projected alerts are not included. Fetch or submit a new plan.</p>}
        {alertMismatch && <p className="banner">Planning data changed during refresh. Saved-plan alerts are hidden until the next consistent refresh.</p>}
        {data.alerts.schedule_source && <p className="muted">Latest plan source: {data.alerts.schedule_source === "simulation" ? "manual/simulated plan" : "externally submitted plan (reported source)"}.</p>}
        {!visibleAlerts.length ? <p className="muted">{alertMismatch ? "Saved-plan alerts are unavailable during this refresh." : "No current projected alerts. This is not a physical safety assessment."}</p> : <ul className="schedule-alerts">{visibleAlerts.map((alert, index) => <AlertItem key={index} alert={alert} jobs={data.inputs.jobs} />)}</ul>}
      </div>
    </>}
  </section>;
}
