import { test } from "node:test";
import assert from "node:assert/strict";
import { baselineForCompletePlan, fromUtcInput, makeDemoSchedule, projectedCost, scenarioPowerAlerts, scenarioPreset, toUtcInput } from "./scheduling-model.ts";

const job = { id: "job", name: "Fan", appliance_id: "a", rated_power_w: 1000, priority: 10, duration_s: 3600, deadline_ts: 5000, earliest_start_ts: 100, interruptible: false, status: "pending" };
const entry = { job_id: "job", start_ts: 100, end_ts: 3700 };
const settings = { currency: "USD", power_limit_w: 1200, tariffs: [{ start_ts: 100, end_ts: 3700, price_per_kwh: 0.2 }], solar: [{ start_ts: 100, end_ts: 3700, available_w: 500, source: "forecast" }] };

test("UTC form values round-trip without using local timezone", () => {
  assert.equal(toUtcInput(fromUtcInput("2027-01-01T10:20")), "2027-01-01T10:20:00");
  assert.throws(() => fromUtcInput("2027-02-30T10:20"));
  assert.throws(() => fromUtcInput("1970-01-01T00:00"));
  assert.throws(() => fromUtcInput(""));
});

test("cost uses interval coverage and does not treat missing solar or tariff as zero", () => {
  assert.ok(Math.abs(projectedCost(settings, [job], [entry]) - 0.1) < 1e-9);
  assert.equal(projectedCost({ ...settings, solar: [] }, [job], [entry]), null);
  assert.equal(projectedCost({ ...settings, tariffs: [{ ...settings.tariffs[0], end_ts: 2000 }] }, [job], [entry]), null);
  assert.equal(projectedCost(settings, [job], [{ ...entry, job_id: "missing" }]), null);
});

test("baseline is available only when every pending job is represented", () => {
  assert.deepEqual(baselineForCompletePlan([job], [entry]), [entry]);
  assert.equal(baselineForCompletePlan([job, { ...job, id: "other" }], [entry]), null);
  assert.equal(baselineForCompletePlan([job], [{ ...entry, end_ts: 1000 }]), null);
});

test("what-if changes affect projected costs and power alerts without changing stored inputs", () => {
  const before = structuredClone(settings);
  const scenario = { priceMultiplier: 2, priceStart: 100, priceEnd: 3700, solarFraction: 0, solarStart: 100, solarEnd: 3700, limitW: 1200, urgentW: 500, urgentStart: 100, urgentDuration: 3600, urgentDeadline: 3700 };
  assert.ok(Math.abs(projectedCost(settings, [job], [entry], scenario) - 0.6) < 1e-9);
  assert.deepEqual(scenarioPowerAlerts([job], [entry], scenario), [{ start_ts: 100, end_ts: 3700, load_w: 1500 }]);
  assert.equal(scenarioPowerAlerts([job], [{ ...entry, job_id: "missing" }], scenario), null);
  assert.equal(scenarioPowerAlerts([], [], { ...scenario, urgentW: 0, urgentDuration: 0 }), null);
  assert.deepEqual(settings, before);
});

test("spike and solar drop apply only within their specified windows", () => {
  const scenario = { priceMultiplier: 2, priceStart: 100, priceEnd: 1900, solarFraction: 0, solarStart: 1900, solarEnd: 3700, limitW: 1200, urgentW: 0, urgentStart: 0, urgentDuration: 0, urgentDeadline: 0 };
  assert.ok(Math.abs(projectedCost(settings, [job], [entry], scenario) - 0.2) < 1e-9);
});

test("the 7 W demonstration snapshot models a spike, solar drop and urgent load", () => {
  const start = 1798848000;
  const demoJobs = ["fan", "pump"].map((id) => ({ ...job, id, rated_power_w: 4, earliest_start_ts: start, duration_s: 3600 }));
  const demoEntries = demoJobs.map(({ id }) => ({ job_id: id, start_ts: start + 3600, end_ts: start + 7200 }));
  const demoSettings = { currency: "USD", power_limit_w: 7, tariffs: [{ start_ts: start, end_ts: start + 3600, price_per_kwh: 0.2 }, { start_ts: start + 3600, end_ts: start + 14400, price_per_kwh: 0.4 }], solar: [{ start_ts: start, end_ts: start + 14400, available_w: 1, source: "simulation" }] };
  const scenario = { priceMultiplier: 2, priceStart: start + 3600, priceEnd: start + 7200, solarFraction: 0.5, solarStart: start + 3600, solarEnd: start + 7200, limitW: 6, urgentW: 2, urgentStart: start + 3600, urgentDuration: 1800, urgentDeadline: start + 4500 };
  assert.ok(Math.abs(projectedCost(demoSettings, demoJobs, demoEntries) - 0.0028) < 1e-10);
  assert.ok(Math.abs(projectedCost(demoSettings, demoJobs, demoEntries, scenario) - 0.0068) < 1e-10);
  assert.deepEqual(scenarioPowerAlerts(demoJobs, demoEntries, scenario), [{ start_ts: start + 3600, end_ts: start + 5400, load_w: 10 }, { start_ts: start + 5400, end_ts: start + 7200, load_w: 8 }]);
});

test("local INR demo and quick scenarios use simulated data and retain negative savings", () => {
  const demo = makeDemoSchedule(1798848000);
  const { settings, jobs } = demo.input_snapshot;
  const baseline = baselineForCompletePlan(jobs, demo.entries);
  assert.equal(settings.currency, "INR");
  assert.deepEqual(settings.tariffs.map((tariff) => tariff.price_per_kwh), [6, 12]);
  assert.equal(settings.solar[0].source, "simulation");
  const planCost = projectedCost(settings, jobs, demo.entries);
  const baselineCost = projectedCost(settings, jobs, baseline);
  assert.ok(Math.abs(planCost - 0.084) < 1e-10);
  assert.ok(Math.abs(baselineCost - 0.054) < 1e-10);
  assert.ok(baselineCost - planCost < 0);
  const price = scenarioPreset(demo, "price");
  assert.equal(price.priceMultiplier, 2);
  assert.ok(Math.abs(projectedCost(settings, jobs, demo.entries, price) - 0.168) < 1e-10);
  const solar = scenarioPreset(demo, "solar");
  assert.equal(solar.solarFraction, 0.5);
  assert.ok(Math.abs(projectedCost(settings, jobs, demo.entries, solar) - 0.09) < 1e-10);
  const limit = scenarioPreset(demo, "limit");
  assert.equal(limit.limitW, 5.25);
  assert.equal(scenarioPowerAlerts(jobs, demo.entries, limit)[0].load_w, 8);
  const urgent = scenarioPreset(demo, "urgent");
  assert.equal(scenarioPowerAlerts(jobs, demo.entries, urgent)[0].load_w, 10);
  assert.ok(urgent.urgentStart + urgent.urgentDuration > urgent.urgentDeadline);
  assert.equal(scenarioPreset({ ...demo, entries: [] }, "price"), null);
});
