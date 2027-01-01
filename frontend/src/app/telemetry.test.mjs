import { test } from "node:test";
import assert from "node:assert/strict";
import { formatChannelValue, formatNumericReading, isOlderPacket, readingFreshness, reconcileCommands, reconcileDevice, reconcileDevices } from "./telemetry.ts";

test("device channel values distinguish missing, invalid and zero readings", () => {
  const channel = { type: "number", unit: "V" };
  assert.equal(formatChannelValue(channel, 0), "0 V");
  assert.equal(formatChannelValue(channel, null), "Not reported");
  assert.equal(formatChannelValue(channel, NaN), "Invalid reading");
  assert.equal(formatChannelValue(channel, "0"), "Invalid reading");
  assert.equal(formatChannelValue({ type: "boolean" }, false), "Off");
  assert.equal(formatChannelValue({ type: "boolean" }, 0), "Invalid reading");
});

test("main supply readings distinguish zero, missing, invalid and undeclared values", () => {
  const channel = { direction: "input", type: "number", unit: "V" };
  assert.equal(formatNumericReading(channel, 0, "V"), "0 V");
  assert.equal(formatNumericReading(channel, undefined, "V"), "Unavailable");
  assert.equal(formatNumericReading(undefined, 0, "V"), "Not declared");
  assert.equal(formatNumericReading(channel, NaN, "V"), "Invalid reading");
  assert.equal(formatNumericReading(channel, "12", "V"), "Invalid reading");
  assert.equal(formatNumericReading({ ...channel, unit: "mA" }, 12, "V"), "Invalid channel");
  assert.equal(formatNumericReading({ ...channel, direction: "output" }, 12, "V"), "Invalid channel");
});

test("telemetry age is independent of connection and handles missing and future timestamps", () => {
  assert.equal(readingFreshness(null, 100_000), "No telemetry timestamp");
  assert.equal(readingFreshness(100, null), "Checking telemetry age");
  assert.match(readingFreshness(40, 100_000), /^Recent/);
  assert.match(readingFreshness(39, 100_000), /^Stale/);
  assert.match(readingFreshness(106, 100_000), /future/);
});

test("out-of-order packets cannot replace more recent device data", () => {
  assert.equal(isOlderPacket(99, 100), true);
  assert.equal(isOlderPacket(100, 100), false);
  assert.equal(isOlderPacket(100, null), false);
});

const device = (id, ts, telemetry = { ts }) => ({ id, last_seen: ts, telemetry, capabilities: { version: 1 }, status: "online", lifecycle: "active" });
const changes = (extra = {}) => ({ status: 0, removed: 0, commands: {}, ...extra });
const telemetry = (ts, data = {}) => ({ revision: 2, packet: { ts, data } });

test("a newer persisted packet wins over an older in-flight broadcast", () => {
  const result = reconcileDevice(device("a", 100), device("a", 95), changes({ telemetry: telemetry(95) }), 1);
  assert.equal(result.telemetry.ts, 100);
});

test("equal-timestamp broadcast wins, matching backend's greater-than-or-equal update", () => {
  const incoming = device("a", 100, { ts: 100, data: { value: "poll" } });
  const event = telemetry(100, { value: "event" });
  assert.equal(reconcileDevice(incoming, undefined, changes({ telemetry: event }), 1).telemetry.data.value, "event");
});

test("a capabilities event retains the cleared telemetry even with an older timestamp", () => {
  const manifest = { revision: 2, packet: { ts: 90, capabilities: { version: 2 } } };
  const result = reconcileDevice(device("a", 100), undefined, changes({ manifest }), 1);
  assert.equal(result.telemetry, null);
  assert.equal(result.capabilities.version, 2);
});

test("unrelated device events do not discard new devices, metadata or readings", () => {
  const polled = [{ ...device("a", 100), name: "renamed" }, device("b", 60), device("c", 20)];
  const current = [device("a", 90), device("b", 70)];
  const result = reconcileDevices(polled, current, { b: changes({ telemetry: telemetry(70) }) }, 1);
  assert.deepEqual(result.map((item) => item.id), ["a", "b", "c"]);
  assert.equal(result[0].name, "renamed");
  assert.equal(result[0].telemetry.ts, 100);
  assert.equal(result[1].telemetry.ts, 70);
});

test("telemetry following a manifest is applied to the new declaration", () => {
  const manifest = { revision: 2, packet: { ts: 90, capabilities: { version: 2 } } };
  const next = { revision: 3, packet: { ts: 91, data: { value: 3 } } };
  const result = reconcileDevice(device("a", 100), undefined, changes({ manifest, telemetry: next }), 1);
  assert.equal(result.capabilities.version, 2);
  assert.equal(result.telemetry.data.value, 3);
});

test("a later manifest clears telemetry that arrived earlier during the same poll", () => {
  const previous = { revision: 2, packet: { ts: 100, data: { value: 3 } } };
  const manifest = { revision: 3, packet: { ts: 95, capabilities: { version: 2 } } };
  const result = reconcileDevice(device("a", 90), undefined, changes({ manifest, telemetry: previous }), 1);
  assert.equal(result.telemetry, null);
  assert.equal(result.last_seen, 95);
  assert.equal(result.capabilities.version, 2);
});

test("only changed command records are preserved, including events during initial loading", () => {
  const polled = [{ id: "one", status: "published" }, { id: "two", status: "acknowledged" }];
  const updated = { id: "one", status: "failed" };
  const log = changes({ commands: { one: { revision: 2, value: updated } } });
  assert.deepEqual(reconcileCommands(polled, [], log, 1), [updated, polled[1]]);
});

test("access removal during a request prevents the old response restoring that device", () => {
  assert.deepEqual(reconcileDevices([device("a", 1), device("b", 1)], [], { a: changes({ removed: 2 }) }, 1).map((item) => item.id), ["b"]);
});
