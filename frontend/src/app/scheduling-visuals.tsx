"use client";

import { useState, type FormEvent } from "react";
import { motion, useReducedMotion } from "motion/react";
import { baselineForCompletePlan, fromUtcInput, projectedCost, scenarioPowerAlerts, scenarioPreset, toUtcInput, type Interval, type Scenario, type Schedule } from "./scheduling-model";

const showTime = (ts: number) => `${toUtcInput(ts).replace("T", " ")} UTC`;

export function IntervalChart({ title, intervals, unit }: { title: string; intervals: (Interval & { value: number; label?: string })[]; unit: string }) {
  if (!intervals.length) return <div className="schedule-chart"><h4>{title}</h4><p className="muted">No intervals configured.</p></div>;
  const start = Math.min(...intervals.map((item) => item.start_ts));
  const end = Math.max(...intervals.map((item) => item.end_ts));
  const peak = Math.max(...intervals.map((item) => item.value), 0);
  const max = peak || 1;
  return <div className="schedule-chart"><h4>{title}</h4><div className="chart-scale"><span>Peak: {peak} {unit}</span><span>UTC</span></div><svg viewBox="0 0 600 105" role="img" aria-label={`${title}, ${intervals.length} intervals. Exact values are listed below.`} preserveAspectRatio="none">
    <line x1="0" y1="90" x2="600" y2="90" stroke="currentColor" />
    {intervals.map((item, index) => <rect key={index} x={(item.start_ts - start) / (end - start) * 600} y={90 - item.value / max * 75} width={Math.max(1, (item.end_ts - item.start_ts) / (end - start) * 600)} height={Math.max(0, item.value / max * 75)} className="schedule-chart-bar"><title>{`${showTime(item.start_ts)} – ${showTime(item.end_ts)}: ${item.value} ${unit}${item.label ? ` (${item.label})` : ""}`}</title></rect>)}
  </svg><ul className="schedule-data-list">{intervals.map((item, index) => <li key={index}>{showTime(item.start_ts)} – {showTime(item.end_ts)}: <strong>{item.value} {unit}</strong>{item.label ? ` · ${item.label}` : ""}</li>)}</ul></div>;
}

export function Timeline({ schedule }: { schedule: Schedule }) {
  if (!schedule.entries.length) return <p className="muted">This saved plan contains no segments.</p>;
  const start = Math.min(...schedule.entries.map((item) => item.start_ts));
  const end = Math.max(...schedule.entries.map((item) => item.end_ts));
  const jobs = new Map(schedule.input_snapshot.jobs.map((job) => [job.id, job]));
  return <div className="timeline-display"><p className="muted">{showTime(start)} to {showTime(end)}</p><div className="timeline-axis" aria-hidden="true"><span>START</span><span>MIDPOINT</span><span>END</span></div><ol className="timeline-list">{schedule.entries.slice().sort((a, b) => a.start_ts - b.start_ts).map((entry, index) => <li key={`${entry.job_id}:${entry.start_ts}:${index}`}><div className="timeline-caption"><strong>{jobs.get(entry.job_id)?.name ?? entry.job_id}</strong> <span className="muted">{showTime(entry.start_ts)} – {showTime(entry.end_ts)}</span></div><div className="timeline-track" aria-hidden="true"><span style={{ marginLeft: `${(entry.start_ts - start) / (end - start) * 100}%`, width: `${(entry.end_ts - entry.start_ts) / (end - start) * 100}%` }} /></div></li>)}</ol></div>;
}

export function CostAndScenario({ schedule }: { schedule: Schedule }) {
  const settings = schedule.input_snapshot.settings;
  const jobs = schedule.input_snapshot.jobs;
  const baseline = baselineForCompletePlan(jobs, schedule.entries);
  const [scenario, setScenario] = useState<Scenario | null>(null);
  const [error, setError] = useState("");
  const reducedMotion = useReducedMotion();
  if (!settings) return <p className="muted">No planning settings were saved with this plan.</p>;
  const planCost = projectedCost(settings, jobs, schedule.entries);
  const baselineCost = baseline ? projectedCost(settings, jobs, baseline) : null;
  const whatIf = scenario ? projectedCost(settings, jobs, schedule.entries, scenario) : null;
  const whatIfBaseline = scenario && baseline ? projectedCost(settings, jobs, baseline, scenario) : null;
  const alerts = scenario ? scenarioPowerAlerts(jobs, schedule.entries, scenario) : null;
  const money = (value: number | null) => value === null ? "Unavailable" : settings.currency === "INR" ? `${value < 0 ? "-" : ""}₹${Math.abs(value).toFixed(3)}` : `${settings.currency} ${value.toFixed(3)}`;
  const first = schedule.entries.length ? Math.min(...schedule.entries.map((entry) => entry.start_ts)) : 0;
  const last = schedule.entries.length ? Math.max(...schedule.entries.map((entry) => entry.end_ts)) : 0;
  function applyPreset(kind: "price" | "solar" | "limit" | "urgent") {
    setScenario(scenarioPreset(schedule, kind));
    setError("");
  }
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const get = (name: string) => String(data.get(name) ?? "").trim();
    try {
      if (["price", "solar", "limit", "urgentW", "duration"].some((name) => !get(name))) throw new Error("Enter all numeric scenario values; use zero for no urgent job.");
      const priceMultiplier = Number(get("price")), solarPercent = Number(get("solar")), limitW = Number(get("limit")), urgentW = Number(get("urgentW")), minutes = Number(get("duration"));
      if (![priceMultiplier, solarPercent, limitW, urgentW, minutes].every(Number.isFinite) || priceMultiplier < 1 || priceMultiplier > 1000000 || solarPercent < 0 || solarPercent > 100 || limitW <= 0 || limitW > 1e9 || urgentW < 0 || urgentW > 1e9 || minutes < 0 || minutes > 525600 || !Number.isInteger(minutes) || (urgentW > 0) !== (minutes > 0)) throw new Error("Check the scenario values and provide both urgent-job power and duration, or set both to zero.");
      const priceStart = priceMultiplier > 1 ? fromUtcInput(get("priceStart")) : 0;
      const priceEnd = priceMultiplier > 1 ? fromUtcInput(get("priceEnd")) : 0;
      const solarStart = solarPercent > 0 ? fromUtcInput(get("solarStart")) : 0;
      const solarEnd = solarPercent > 0 ? fromUtcInput(get("solarEnd")) : 0;
      if ((priceMultiplier > 1 && priceEnd <= priceStart) || (solarPercent > 0 && solarEnd <= solarStart)) throw new Error("Each active spike or drop needs an end after its start.");
      const urgentStart = urgentW ? fromUtcInput(get("start")) : 0;
      const urgentDeadline = urgentW ? fromUtcInput(get("deadline")) : 0;
      if (urgentW && urgentDeadline <= urgentStart) throw new Error("Urgent-job deadline must follow its start.");
      setScenario({ priceMultiplier, priceStart, priceEnd, solarFraction: 1 - solarPercent / 100, solarStart, solarEnd, limitW, urgentW, urgentStart, urgentDuration: minutes * 60, urgentDeadline });
      setError("");
    } catch (cause) { setError(cause instanceof Error ? cause.message : String(cause)); }
  }
  return <div><p className="muted">Illustrative estimate from this saved plan’s rated loads, tariff and solar inputs. Baseline runs all pending jobs one at a time from their earliest starts; it is not an optimized or necessarily feasible schedule. Solar offsets load before tariff pricing; no export credit.</p>
    <div className="schedule-metrics"><div><span>Saved plan estimate</span><strong>{money(planCost)}</strong></div><div><span>Baseline estimate</span><strong>{money(baselineCost)}</strong></div><div><span>Estimated savings vs baseline</span><strong>{money(planCost !== null && baselineCost !== null ? baselineCost - planCost : null)}</strong></div></div><p className="muted">Negative savings mean a higher estimated cost than the baseline.</p>
    {(planCost === null || baselineCost === null) && <p className="muted">Comparison unavailable unless the plan covers every pending job and tariff and solar intervals cover all load periods. An explicit zero-solar interval can represent a known zero forecast.</p>}
    <details className="schedule-details"><summary>Simulate a scenario locally</summary><p className="muted">What-if only: values below are not saved, sent to the API, or used to run an optimizer. The urgent job is added at the specified time to both estimates. Quick scenarios use the displayed plan window; each button replaces the previous scenario.</p>
      <div className="actions"><button type="button" className="btn-secondary" disabled={!first} onClick={() => applyPreset("price")}>Price spike ×2</button><button type="button" className="btn-secondary" disabled={!first} onClick={() => applyPreset("solar")}>Solar drop 50%</button><button type="button" className="btn-secondary" disabled={!first} onClick={() => applyPreset("limit")}>Reduce limit 25%</button><button type="button" className="btn-secondary" disabled={!first} onClick={() => applyPreset("urgent")}>Add urgent 2 W job</button></div>
      <form onSubmit={apply} className="schedule-form"><div className="form-row"><label className="field">Price spike multiplier<input name="price" type="number" min="1" step="any" defaultValue="1" required /></label><label className="field">Spike start (UTC)<input name="priceStart" type="datetime-local" defaultValue={toUtcInput(first).slice(0, 16)} /></label><label className="field">Spike end (UTC)<input name="priceEnd" type="datetime-local" defaultValue={toUtcInput(last).slice(0, 16)} /></label><label className="field">Solar drop (%)<input name="solar" type="number" min="0" max="100" step="any" defaultValue="0" required /></label><label className="field">Solar drop start (UTC)<input name="solarStart" type="datetime-local" defaultValue={toUtcInput(first).slice(0, 16)} /></label><label className="field">Solar drop end (UTC)<input name="solarEnd" type="datetime-local" defaultValue={toUtcInput(last).slice(0, 16)} /></label><label className="field">Simulated power limit (W)<input name="limit" type="number" min="0.001" step="any" defaultValue={settings.power_limit_w} required /></label><label className="field">Urgent job rated power (W)<input name="urgentW" type="number" min="0" step="any" defaultValue="0" required /></label><label className="field">Urgent duration (minutes)<input name="duration" type="number" min="0" step="1" defaultValue="0" required /></label><label className="field">Urgent start (UTC)<input name="start" type="datetime-local" defaultValue={toUtcInput(first).slice(0, 16)} /></label><label className="field">Urgent deadline (UTC)<input name="deadline" type="datetime-local" defaultValue={toUtcInput(first ? first + 1800 : 0).slice(0, 16)} /></label></div><div className="actions"><button>Apply what-if</button><button type="button" className="btn-secondary" onClick={() => { setScenario(null); setError(""); }}>Clear scenario</button></div></form>
      {error && <p className="banner banner-error" role="alert">{error}</p>}
      {scenario && <motion.div className="banner scenario-result" initial={reducedMotion ? false : { opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: reducedMotion ? 0 : 0.3, ease: [0.22, 1, 0.36, 1] }}><strong>SIMULATION · not saved</strong><p>Plan: {money(whatIf)} · baseline: {money(whatIfBaseline)} · difference: {money(whatIf !== null && whatIfBaseline !== null ? whatIfBaseline - whatIf : null)}</p>{scenario.priceMultiplier > 1 && <p>Price ×{scenario.priceMultiplier}: {showTime(scenario.priceStart)} – {showTime(scenario.priceEnd)}.</p>}{scenario.solarFraction < 1 && <p>Solar drop {(1 - scenario.solarFraction) * 100}%: {showTime(scenario.solarStart)} – {showTime(scenario.solarEnd)}.</p>}{alerts === null ? <p>Projected power-limit check unavailable: plan data is incomplete.</p> : alerts.length ? <ul>{alerts.map((alert, index) => <li key={index}>Projected load {alert.load_w} W exceeds {scenario.limitW} W, {showTime(alert.start_ts)} – {showTime(alert.end_ts)}.</li>)}</ul> : <p>No modeled power-limit exceedance in these plan segments.</p>}{scenario.urgentW > 0 && <p>Simulated urgent job: {scenario.urgentW} W for {scenario.urgentDuration / 60} min at {showTime(scenario.urgentStart)}. {scenario.urgentStart + scenario.urgentDuration > scenario.urgentDeadline ? "Projected deadline violation." : "Finishes by its specified deadline."}</p>}</motion.div>}
    </details>
  </div>;
}
