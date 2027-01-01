// A display threshold, independent of the backend's configurable connectivity TTL.
export const READING_STALE_SECONDS = 60;

export function formatChannelValue(channel: { type: string; unit?: string | null }, value: unknown): string {
  if (value === undefined || value === null) return "Not reported";
  if (channel.type === "boolean") return typeof value === "boolean" ? `${value ? "On" : "Off"}${channel.unit ? ` ${channel.unit}` : ""}` : "Invalid reading";
  if (channel.type === "number" || channel.type === "integer") {
    if (typeof value !== "number" || !Number.isFinite(value) || (channel.type === "integer" && !Number.isInteger(value))) return "Invalid reading";
  } else if (typeof value !== "string") return "Invalid reading";
  return `${value}${channel.unit ? ` ${channel.unit}` : ""}`;
}

export function formatNumericReading(
  channel: { direction: string; type: string; unit?: string | null } | undefined,
  value: unknown,
  expectedUnit: string,
): string {
  if (!channel) return "Not declared";
  if (channel.direction !== "input" || !["number", "integer"].includes(channel.type) || channel.unit !== expectedUnit) return "Invalid channel";
  if (value === undefined || value === null) return "Unavailable";
  if (typeof value !== "number" || !Number.isFinite(value) || (channel.type === "integer" && !Number.isInteger(value))) return "Invalid reading";
  return `${value} ${expectedUnit}`;
}

export function readingFreshness(timestamp: number | null | undefined, nowMs: number | null): string {
  if (!timestamp || !Number.isFinite(timestamp) || timestamp <= 0) return "No telemetry timestamp";
  if (nowMs === null) return "Checking telemetry age";
  const age = nowMs / 1000 - timestamp;
  if (age < -5) return "Telemetry timestamp is in the future; check clocks";
  return age > READING_STALE_SECONDS ? "Stale telemetry (over 60 seconds old)" : "Recent telemetry (within 60 seconds)";
}

export function isOlderPacket(timestamp: number, lastSeen: number | null): boolean {
  return lastSeen !== null && timestamp < lastSeen;
}

export type DeviceChanges = {
  status: number;
  removed: number;
  manifest?: { revision: number; packet: { ts: number; capabilities: unknown } };
  telemetry?: { revision: number; packet: { ts: number; data: unknown } };
  commands: Record<string, { revision: number; value: CommandFields }>;
};
export type ChangeLog = Record<string, DeviceChanges>;

type DeviceFields = { id: string; last_seen: number | null; telemetry: unknown; capabilities: unknown; status: string; lifecycle: string };
type CommandFields = { id: string };

export function reconcileDevice<T extends DeviceFields>(incoming: T, current: T | undefined, changes: DeviceChanges | undefined, started: number): T {
  if (!changes) return incoming;
  let result = { ...incoming };
  if (changes.manifest && changes.manifest.revision > started) {
    result = { ...result, capabilities: changes.manifest.packet.capabilities, telemetry: null, last_seen: changes.manifest.packet.ts, lifecycle: "active" } as T;
  }
  if (changes.telemetry && changes.telemetry.revision > started && changes.telemetry.revision > (changes.manifest?.revision ?? 0) && !isOlderPacket(changes.telemetry.packet.ts, result.last_seen)) {
    result = { ...result, telemetry: changes.telemetry.packet, last_seen: changes.telemetry.packet.ts, lifecycle: "active" } as T;
  }
  if (changes.status > started) result.status = current?.status === "offline" ? current.status : "offline";
  return result;
}

export function reconcileDevices<T extends DeviceFields>(incoming: T[], current: T[], changes: ChangeLog, started: number): T[] {
  const existing = new Map(current.map((item) => [item.id, item]));
  return incoming.filter((item) => (changes[item.id]?.removed ?? 0) <= started)
    .map((item) => reconcileDevice(item, existing.get(item.id), changes[item.id], started));
}

export function reconcileCommands<T extends CommandFields>(incoming: T[], current: T[], changes: DeviceChanges | undefined, started: number): T[] {
  if (!changes) return incoming;
  const updated = new Map(current.filter((item) => (changes.commands[item.id]?.revision ?? 0) > started).map((item) => [item.id, item]));
  for (const [id, change] of Object.entries(changes.commands)) {
    if (change.revision > started && !updated.has(id)) updated.set(id, change.value as T);
  }
  return [...Array.from(updated.values()).filter((item) => !incoming.some((other) => other.id === item.id)), ...incoming.map((item) => updated.get(item.id) ?? item)];
}
