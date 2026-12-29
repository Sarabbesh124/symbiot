import { test } from "node:test";
import assert from "node:assert/strict";
import { createDeviceSync } from "./device-sync.ts";

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test("revocation during a pending poll filters its response and queues a fresh poll", async () => {
  const first = deferred();
  const second = deferred();
  const third = deferred();
  const requests = [first, second, third];
  const snapshots = [];
  const removals = [];
  let calls = 0;
  const sync = createDeviceSync({
    fetchSnapshot: () => requests[calls++].promise,
    onSnapshot: (value) => snapshots.push(value),
    onError: (error) => { throw error; },
    onRemoval: (id) => removals.push(id),
  });

  const firstPoll = sync.sync();
  sync.removeAccess("a");
  assert.deepEqual(removals, ["a"]);
  assert.equal(sync.canAcceptEvent("a"), false);
  assert.equal(sync.canAcceptEvent("b"), true);
  first.resolve({ devices: [{ id: "a" }, { id: "b" }], mqtt_connected: true });
  await firstPoll;
  assert.equal(calls, 2);
  assert.deepEqual(snapshots[0], { devices: [{ id: "b" }], mqtt_connected: true });
  assert.equal(sync.canAcceptEvent("a"), false);

  second.resolve({ devices: [{ id: "b" }] });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(sync.canAcceptEvent("a"), false);
  const regrant = sync.sync();
  third.resolve({ devices: [{ id: "a" }, { id: "b" }] });
  await regrant;
  assert.equal(sync.canAcceptEvent("a"), true);
  assert.deepEqual(snapshots[2].devices.map((device) => device.id), ["a", "b"]);
});

test("a second revocation during a regrant poll cannot restore access", async () => {
  const first = deferred();
  const second = deferred();
  const requests = [first, second];
  const snapshots = [];
  let calls = 0;
  const sync = createDeviceSync({ fetchSnapshot: () => requests[calls++].promise, onSnapshot: (value) => snapshots.push(value), onError: (error) => { throw error; }, onRemoval: () => {} });
  sync.removeAccess("a");
  sync.removeAccess("a");
  first.resolve({ devices: [{ id: "a" }] });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(snapshots[0].devices, []);
  assert.equal(sync.canAcceptEvent("a"), false);
  second.resolve({ devices: [] });
  await new Promise((resolve) => setImmediate(resolve));
  sync.dispose();
});
