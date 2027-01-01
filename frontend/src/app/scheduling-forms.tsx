"use client";

import { useState, type FormEvent } from "react";
import { fromUtcInput, toUtcInput, type Appliance, type Entry, type Job, type Settings } from "./scheduling-model";

type Save = (path: string, method: "POST" | "PATCH", body: unknown) => Promise<boolean>;
const read = (data: FormData, key: string) => String(data.get(key) ?? "").trim();
function number(data: FormData, key: string): number {
  const value = read(data, key);
  if (!value || !Number.isFinite(Number(value))) throw new Error(`Enter a valid ${key}.`);
  return Number(value);
}
const time = (data: FormData, key: string) => fromUtcInput(read(data, key));
const field = (label: string, name: string, type: string, defaultValue = "", extra: React.InputHTMLAttributes<HTMLInputElement> = {}) => <label className="field">{label}<input name={name} type={type} defaultValue={defaultValue} required {...extra} /></label>;

export function ApplianceForm({ item, save, busy, onDone, onError }: { item: Appliance | null; save: Save; busy: boolean; onDone: () => void; onError: (message: string) => void }) {
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget, data = new FormData(form);
    try {
      const body = { name: read(data, "name"), rated_power_w: number(data, "rated power"), priority: number(data, "priority"), duration_s: number(data, "duration"), deadline_ts: time(data, "deadline"), interruptible: data.get("interruptible") === "on" };
      if (await save(item ? `/appliances/${item.id}` : "/appliances", item ? "PATCH" : "POST", body)) { form.reset(); onDone(); }
    } catch (error) { onError(error instanceof Error ? error.message : String(error)); }
  }
  return <form onSubmit={submit} className="schedule-form"><div className="form-row">
    {field("Name", "name", "text", item?.name, { maxLength: 80 })}
    {field("Rated power (W)", "rated power", "number", item ? String(item.rated_power_w) : "", { min: 0.001, max: 1e9, step: "any" })}
    {field("Priority (0–100)", "priority", "number", item ? String(item.priority) : "", { min: 0, max: 100, step: 1 })}
    {field("Duration (seconds)", "duration", "number", item ? String(item.duration_s) : "", { min: 1, max: 31536000, step: 1 })}
    {field("Deadline (UTC)", "deadline", "datetime-local", item ? toUtcInput(item.deadline_ts) : "", { step: 1 })}
    <label className="schedule-check"><input name="interruptible" type="checkbox" defaultChecked={item?.interruptible ?? false} /> Interruptible</label>
  </div><div className="actions"><button disabled={busy}>{item ? "Save appliance" : "Add appliance"}</button>{item && <button type="button" className="btn-secondary" onClick={onDone}>Cancel edit</button>}</div></form>;
}

type TariffDraft = { start: string; end: string; price: string };
type SolarDraft = { start: string; end: string; power: string; source: "forecast" | "simulation" };
export function SettingsForm({ settings, save, busy, onError, onReload }: { settings: Settings | null; save: Save; busy: boolean; onError: (message: string) => void; onReload: () => void }) {
  const [initialSettings] = useState(() => JSON.stringify(settings));
  const changedElsewhere = initialSettings !== JSON.stringify(settings);
  const [tariffs, setTariffs] = useState<TariffDraft[]>(() => settings?.tariffs.map((t) => ({ start: toUtcInput(t.start_ts), end: toUtcInput(t.end_ts), price: String(t.price_per_kwh) })) ?? []);
  const [solar, setSolar] = useState<SolarDraft[]>(() => settings?.solar.map((s) => ({ start: toUtcInput(s.start_ts), end: toUtcInput(s.end_ts), power: String(s.available_w), source: s.source })) ?? []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      const parsedTariffs = tariffs.map((t) => ({ start_ts: fromUtcInput(t.start), end_ts: fromUtcInput(t.end), price_per_kwh: Number(t.price) }));
      const parsedSolar = solar.map((s) => ({ start_ts: fromUtcInput(s.start), end_ts: fromUtcInput(s.end), available_w: Number(s.power), source: s.source }));
      if (tariffs.some((t) => !t.price.trim()) || solar.some((s) => !s.power.trim()) || parsedTariffs.some((t) => !Number.isFinite(t.price_per_kwh)) || parsedSolar.some((s) => !Number.isFinite(s.available_w))) throw new Error("Enter valid tariff and solar values.");
      if (await save("/settings", "PATCH", { power_limit_w: number(data, "power limit"), currency: read(data, "currency").toUpperCase(), tariffs: parsedTariffs, solar: parsedSolar })) onReload();
    } catch (error) { onError(error instanceof Error ? error.message : String(error)); }
  }
  return <form onSubmit={submit} className="schedule-form">{changedElsewhere && <p className="banner" role="status">Saved settings changed while this form was open. Your draft is preserved; reload saved settings before editing or saving it.</p>}{changedElsewhere && <button type="button" className="btn-secondary" onClick={onReload}>Discard draft and reload saved settings</button>}<div className="form-row">
    {field("Shared load limit (W)", "power limit", "number", settings ? String(settings.power_limit_w) : "", { min: 0.001, max: 1e9, step: "any" })}
    {field("Currency (3 letters)", "currency", "text", settings?.currency, { pattern: "[A-Za-z]{3}", maxLength: 3 })}
  </div><p className="muted">Saving replaces all tariff and solar intervals. Times are UTC; missing intervals remain unknown.</p>
  <h4>Tariff intervals</h4>{tariffs.map((row, index) => <div className="form-row schedule-interval" key={index}>
    <label className="field">Tariff {index + 1} start (UTC)<input type="datetime-local" step="1" required value={row.start} onChange={(e) => setTariffs(tariffs.map((x, i) => i === index ? { ...x, start: e.target.value } : x))} /></label>
    <label className="field">End (UTC)<input type="datetime-local" step="1" required value={row.end} onChange={(e) => setTariffs(tariffs.map((x, i) => i === index ? { ...x, end: e.target.value } : x))} /></label>
    <label className="field">Price / kWh<input type="number" min="0" max="1000000" step="any" required value={row.price} onChange={(e) => setTariffs(tariffs.map((x, i) => i === index ? { ...x, price: e.target.value } : x))} /></label>
    <button type="button" className="btn-secondary" onClick={() => setTariffs(tariffs.filter((_, i) => i !== index))}>Remove tariff {index + 1}</button>
  </div>)}<button type="button" className="btn-secondary" onClick={() => setTariffs([...tariffs, { start: "", end: "", price: "" }])}>Add tariff interval</button>
  <h4>Solar availability</h4>{solar.map((row, index) => <div className="form-row schedule-interval" key={index}>
    <label className="field">Solar {index + 1} start (UTC)<input type="datetime-local" step="1" required value={row.start} onChange={(e) => setSolar(solar.map((x, i) => i === index ? { ...x, start: e.target.value } : x))} /></label>
    <label className="field">End (UTC)<input type="datetime-local" step="1" required value={row.end} onChange={(e) => setSolar(solar.map((x, i) => i === index ? { ...x, end: e.target.value } : x))} /></label>
    <label className="field">Available (W)<input type="number" min="0" max="1000000000" step="any" required value={row.power} onChange={(e) => setSolar(solar.map((x, i) => i === index ? { ...x, power: e.target.value } : x))} /></label>
    <label className="field">Source<select value={row.source} onChange={(e) => setSolar(solar.map((x, i) => i === index ? { ...x, source: e.target.value as SolarDraft["source"] } : x))}><option value="forecast">Forecast</option><option value="simulation">Simulation</option></select></label>
    <button type="button" className="btn-secondary" onClick={() => setSolar(solar.filter((_, i) => i !== index))}>Remove solar {index + 1}</button>
  </div>)}<div className="actions"><button type="button" className="btn-secondary" onClick={() => setSolar([...solar, { start: "", end: "", power: "", source: "forecast" }])}>Add solar interval</button><button disabled={busy || changedElsewhere}>Save planning settings</button></div></form>;
}

export function JobForm({ appliances, item, save, busy, onDone, onError }: { appliances: Appliance[]; item: Job | null; save: Save; busy: boolean; onDone: () => void; onError: (message: string) => void }) {
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget, data = new FormData(form);
    try {
      const body = item ? { earliest_start_ts: time(data, "earliest start"), deadline_ts: time(data, "deadline"), duration_s: number(data, "duration"), priority: number(data, "priority"), rated_power_w: number(data, "rated power"), interruptible: data.get("interruptible") === "on" } : { appliance_id: read(data, "appliance"), earliest_start_ts: time(data, "earliest start") };
      if (await save(item ? `/jobs/${item.id}` : "/jobs", item ? "PATCH" : "POST", body)) { form.reset(); onDone(); }
    } catch (error) { onError(error instanceof Error ? error.message : String(error)); }
  }
  return <form onSubmit={submit} className="schedule-form"><div className="form-row">
    {!item && <label className="field">Appliance<select name="appliance" required defaultValue=""><option value="" disabled>Select appliance</option>{appliances.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>}
    {field("Earliest start (UTC)", "earliest start", "datetime-local", item ? toUtcInput(item.earliest_start_ts) : "", { step: 1 })}
    {item && <>{field("Deadline (UTC)", "deadline", "datetime-local", toUtcInput(item.deadline_ts), { step: 1 })}{field("Duration (seconds)", "duration", "number", String(item.duration_s), { min: 1, max: 31536000, step: 1 })}{field("Priority", "priority", "number", String(item.priority), { min: 0, max: 100, step: 1 })}{field("Rated power (W)", "rated power", "number", String(item.rated_power_w), { min: 0.001, max: 1e9, step: "any" })}<label className="schedule-check"><input type="checkbox" name="interruptible" defaultChecked={item.interruptible} /> Interruptible</label></>}
  </div><div className="actions"><button disabled={busy || (!item && !appliances.length)}>{item ? "Save job" : "Create job"}</button>{item && <button type="button" className="btn-secondary" onClick={onDone}>Cancel edit</button>}</div></form>;
}

export function PlanForm({ jobs, revision, save, busy, onError }: { jobs: Job[]; revision: string; save: Save; busy: boolean; onError: (message: string) => void }) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [draftRevision, setDraftRevision] = useState<string | null>(null);
  const staleDraft = draftRevision !== null && draftRevision !== revision;
  function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget, data = new FormData(form);
    try { const entry = { job_id: read(data, "job"), start_ts: time(data, "start"), end_ts: time(data, "end") }; if (entry.end_ts <= entry.start_ts) throw new Error("End must follow start."); setEntries([...entries, entry]); if (draftRevision === null) setDraftRevision(revision); form.reset(); }
    catch (error) { onError(error instanceof Error ? error.message : String(error)); }
  }
  return <div>{staleDraft && <p className="banner" role="status">Planning inputs changed. Your draft is preserved, but cannot be saved until you clear it and review the current inputs.</p>}<form className="schedule-form" onSubmit={add}><div className="form-row"><label className="field">Pending job<select name="job" defaultValue="" required><option value="" disabled>Select job</option>{jobs.filter((j) => j.status === "pending").map((j) => <option key={j.id} value={j.id}>{j.name} · {j.id.slice(0, 8)}</option>)}</select></label>{field("Start (UTC)", "start", "datetime-local", "", { step: 1 })}{field("End (UTC)", "end", "datetime-local", "", { step: 1 })}<button disabled={busy || staleDraft}>Add segment</button></div></form>
    {entries.length > 0 && <ul className="schedule-list">{entries.map((entry, index) => <li key={index}>{jobs.find((j) => j.id === entry.job_id)?.name ?? entry.job_id}: {toUtcInput(entry.start_ts)} – {toUtcInput(entry.end_ts)} UTC <button type="button" className="btn-secondary" onClick={() => setEntries(entries.filter((_, i) => i !== index))}>Remove</button></li>)}</ul>}
    <div className="actions"><button type="button" disabled={busy || !entries.length || staleDraft} onClick={() => void save("/schedules", "POST", { input_revision: draftRevision, source: "simulation", entries }).then((ok) => { if (ok) { setEntries([]); setDraftRevision(null); } })}>Save manual simulation plan</button>{entries.length > 0 && <button type="button" className="btn-secondary" onClick={() => { setEntries([]); setDraftRevision(null); }}>Clear plan draft</button>}</div>
  </div>;
}
