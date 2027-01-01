import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const ts = require("typescript");
for (const ext of [".ts", ".tsx"]) {
  require.extensions[ext] = (module, filename) => {
    const output = ts.transpileModule(readFileSync(filename, "utf8"), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } });
    module._compile(output.outputText, filename);
  };
}
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { SettingsForm, ApplianceForm, JobForm, PlanForm } = require("./scheduling-forms.tsx");
const { Timeline, CostAndScenario, IntervalChart } = require("./scheduling-visuals.tsx");
const { makeDemoSchedule } = require("./scheduling-model.ts");
const SchedulingDashboard = require("./scheduling-dashboard.tsx").default;
const GridMendDashboard = require("./gridmend-dashboard.tsx").default;
const noop = () => {};
const save = async () => true;
const job = { id: "job", name: "Fan", appliance_id: "a", rated_power_w: 1000, priority: 10, duration_s: 3600, deadline_ts: 1800004000, earliest_start_ts: 1800000000, interruptible: false, status: "pending" };
const settings = { currency: "USD", power_limit_w: 1200, tariffs: [{ start_ts: 1800000000, end_ts: 1800003600, price_per_kwh: 0.2 }], solar: [{ start_ts: 1800000000, end_ts: 1800003600, available_w: 500, source: "simulation" }] };
const schedule = { id: "s", source: "simulation", entries: [{ job_id: "job", start_ts: 1800000000, end_ts: 1800003600 }], input_snapshot: { settings, jobs: [job] }, alerts: [] };
const render = (component, props) => renderToStaticMarkup(React.createElement(component, props));

test("planning forms render API fields, UTC labels and simulation provenance", () => {
  const markup = render(SettingsForm, { settings, save, busy: false, onError: noop, onReload: noop });
  assert.match(markup, /Shared load limit \(W\)/);
  assert.match(markup, /Tariff 1 start \(UTC\)/);
  assert.match(markup, /Solar 1 start \(UTC\)/);
  assert.match(markup, /selected="">Simulation/);
  assert.match(render(ApplianceForm, { item: null, save, busy: false, onDone: noop, onError: noop }), /Rated power \(W\)/);
  assert.match(render(JobForm, { appliances: [job], item: null, save, busy: false, onDone: noop, onError: noop }), /Earliest start \(UTC\)/);
  assert.match(render(PlanForm, { jobs: [job], revision: "r", save, busy: false, onError: noop }), /Save manual simulation plan/);
});

test("INR demo shows the real negative difference and quick scenarios", () => {
  const markup = render(CostAndScenario, { schedule: makeDemoSchedule(1798848000) });
  assert.match(markup, /₹0\.084/);
  assert.match(markup, /-₹0\.030/);
  for (const label of ["Price spike", "Solar drop", "Reduce limit", "Add urgent"]) assert.ok(markup.includes(label));
  assert.match(markup, /not saved, sent to the API/);
});

test("operator overview uses reported single-device readings and labels projected cost", () => {
  const device = { id: "board", name: "Demo board", status: "offline", last_seen: 100, capabilities: { channels: { main_power: { label: "Main power", direction: "input", type: "number", unit: "W" }, port1_power: { label: "Port 1 power", direction: "input", type: "number", unit: "W" } } }, telemetry: { ts: 100, data: { main_power: 0, port1_power: 2 } } };
  const markup = render(GridMendDashboard, { devices: [device], selectedDevice: null, commands: [], now: 200000, dataWarning: "", planCost: { value: "₹0.084", context: "Simulated plan" }, planningAvailable: true });
  assert.match(markup, /Stale telemetry/);
  assert.match(markup, /MAIN SUPPLY POWER/);
  assert.match(markup, /0 W/);
  assert.match(markup, /2 W/);
  assert.match(markup, /₹0\.084/);
  assert.match(markup, /Simulated plan/);
  assert.match(markup, /Not reported/);
});

test("operator overview describes a failed device request without presenting it as loading", () => {
  const markup = render(GridMendDashboard, { devices: null, selectedDevice: null, commands: [], now: null, dataWarning: "Backend unavailable", planCost: null, planningAvailable: false });
  assert.match(markup, /Devices unavailable/);
  assert.match(markup, /Device data unavailable/);
  assert.match(markup, /Planning data unavailable/);
  assert.doesNotMatch(markup, />Select a device<\/strong>/);
  assert.doesNotMatch(markup, /Loading devices/);
});

test("saved-plan views expose provenance, accessible values and explicit estimates", () => {
  assert.match(render(Timeline, { schedule }), /Fan/);
  const cost = render(CostAndScenario, { schedule });
  assert.match(cost, /Illustrative estimate/);
  assert.match(cost, /USD 0\.100/);
  assert.match(cost, /not saved, sent to the API/);
  assert.match(render(IntervalChart, { title: "Solar", unit: "W", intervals: [{ ...settings.solar[0], value: 500, label: "simulation" }] }), /simulation/);
  assert.match(render(SchedulingDashboard, { request: async () => ({}) }), /Loading planning data/);
});

test("interval charts show an honest scale for zero and fractional values", () => {
  const interval = { start_ts: 1800000000, end_ts: 1800003600 };
  const zero = render(IntervalChart, { title: "Solar", unit: "W", intervals: [{ ...interval, value: 0, label: "simulation" }] });
  assert.match(zero, /Peak: 0 W/);
  assert.match(zero, /height="0"/);
  const tariff = render(IntervalChart, { title: "Tariff", unit: "₹\/kWh", intervals: [{ ...interval, value: 0.25 }] });
  assert.match(tariff, /Peak: 0.25 ₹\/kWh/);
});
