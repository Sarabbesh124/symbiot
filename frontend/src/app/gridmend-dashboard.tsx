"use client";

import { readingFreshness } from "./telemetry";

type Value = boolean | number | string;
type DashboardDevice = {
  id: string;
  name: string;
  status: string;
  last_seen: number | null;
  capabilities: { channels: Record<string, { label: string; unit?: string | null; direction: "input" | "output"; type: string }> } | null;
  telemetry: { ts: number; data: Record<string, Value> } | null;
};

type DashboardCommand = { id: string; target: string; state: Value; status: string };

function portValue(device: DashboardDevice | null, key: string, kind: "reading" | "relay" | "fault") {
  const channel = device?.capabilities?.channels[key];
  const value = device?.telemetry?.data[key];
  if (!channel || value === undefined) return "Not reported";
  if (kind !== "reading") {
    const direction = key.endsWith("_relay") ? "output" : "input";
    if (channel.type !== "boolean" || channel.direction !== direction || typeof value !== "boolean") return "Not reported";
    const label = kind === "fault" ? (value ? "Fault" : "No fault") : (value ? "On" : "Off");
    return `${label}${channel.unit ? ` ${channel.unit}` : ""}`;
  }
  if (channel.direction !== "input" || !["number", "integer"].includes(channel.type) || typeof value !== "number") return "Not reported";
  return `${value}${channel.unit ? ` ${channel.unit}` : ""}`;
}

function commandValue(device: DashboardDevice | null, commands: DashboardCommand[], key: string) {
  const channel = device?.capabilities?.channels[key];
  if (channel?.direction !== "output" || channel.type !== "boolean") return "Not reported";
  const command = commands.find((item) => item.target === key && typeof item.state === "boolean");
  return command ? `${command.state ? "On" : "Off"} (${command.status})` : "Not reported";
}

export default function GridMendDashboard({ devices, selectedDevice, commands, now, dataWarning }: { devices: DashboardDevice[] | null; selectedDevice: DashboardDevice | null; commands: DashboardCommand[]; now: number | null; dataWarning: string }) {
  return (
    <section className="gridmend" aria-labelledby="gridmend-title">
      <div className="gridmend-heading">
        <div><span className="eyebrow">GRIDMEND / OPERATIONS</span><h2 id="gridmend-title">Device dashboard</h2><p className="muted">Monitor connected devices and review the GridMend workflow.</p></div>
        <span className="pill">{devices ? `${devices.length} accessible devices` : "Loading devices"}</span>
      </div>
      <div className="dashboard-section">
        <div className="section-heading"><div><h3>Device status &amp; readings</h3><p className="muted">Last reported values from declared channels. Connectivity and telemetry age are separate.</p></div><span className="data-label">API DATA</span></div>
        {dataWarning && <p className="banner banner-error" role="status">{dataWarning}</p>}
        {!devices ? <p className="muted">Waiting for device data.</p> : devices.length === 0 ? <p className="muted">No accessible devices yet.</p> : <div className="device-readings">{devices.map((device) => <article key={device.id} className="device-reading"><div className="subcard-top"><strong>{device.name}</strong><span className={`pill ${device.status === "online" ? "pill-online" : "pill-waiting"}`}>Connectivity: {device.status || "unknown"}</span></div><p className="muted">{device.last_seen ? `Last device activity ${new Date(device.last_seen * 1000).toLocaleString()}` : "No device activity reported"}</p><p className="muted">{readingFreshness(device.telemetry?.ts, now)}{device.telemetry?.ts ? ` · ${new Date(device.telemetry.ts * 1000).toLocaleString()}` : ""}</p>{device.capabilities && Object.keys(device.capabilities.channels).length > 0 ? <dl className="reading-list">{Object.entries(device.capabilities.channels).map(([key, channel]) => { const value = device.telemetry?.data[key]; return <div key={key}><dt>{channel.label}</dt><dd>{value === undefined ? "Not reported" : `${typeof value === "boolean" ? (value ? "On" : "Off") : value}${channel.unit ? ` ${channel.unit}` : ""}`}</dd></div>; })}</dl> : <p className="muted">No declared readings reported.</p>}</article>)}</div>}
      </div>
      <div className="dashboard-section">
        <div className="section-heading"><div><h3>Appliance ports</h3><p className="muted">{selectedDevice ? `Selected device: ${selectedDevice.name}. Output reports and commands do not confirm physical relay position.` : "Select a device below to see its port readings."}</p></div><span className="data-label">DEVICE DATA</span></div>
        {selectedDevice && <p className="muted">{readingFreshness(selectedDevice.telemetry?.ts, now)}{selectedDevice.telemetry?.ts ? ` · ${new Date(selectedDevice.telemetry.ts * 1000).toLocaleString()}` : ""}. Command history and relay feedback are separate.</p>}
        <div className="port-grid">{[1, 2, 3].map((port) => {
          const prefix = `port${port}`;
          return <article className="port-card" key={port}><h4>Port {String(port).padStart(2, "0")}</h4><dl className="port-status">
            <div><dt>Voltage</dt><dd>{portValue(selectedDevice, `${prefix}_voltage`, "reading")}</dd></div>
            <div><dt>Current</dt><dd>{portValue(selectedDevice, `${prefix}_current`, "reading")}</dd></div>
            <div><dt>Power</dt><dd>{portValue(selectedDevice, `${prefix}_power`, "reading")}</dd></div>
            <div><dt>Last relay command</dt><dd>{commandValue(selectedDevice, commands, `${prefix}_relay`)}</dd></div>
            <div><dt>Relay output report</dt><dd>{portValue(selectedDevice, `${prefix}_relay`, "relay")}</dd></div>
            <div><dt>Relay feedback</dt><dd>{portValue(selectedDevice, `${prefix}_relay_feedback`, "relay")}</dd></div>
            <div><dt>Fault</dt><dd>{portValue(selectedDevice, `${prefix}_fault`, "fault")}</dd></div>
          </dl></article>;
        })}</div>
      </div>
      <div className="dashboard-section workflow-section"><div className="section-heading"><div><h3>Requests &amp; approvals</h3><p className="muted">Example workflow. Requests and approvals cannot be submitted through the current API.</p></div><span className="demo-label">DEMO DATA</span></div><div className="workflow-row"><div><span className="port-number">WORKER REQUEST � EXAMPLE</span><p>Inspect the overload on Port 03</p></div><span className="pill pill-waiting">Awaiting review</span></div><div className="workflow-row"><div><span className="port-number">ADMIN APPROVAL � EXAMPLE</span><p>Review maintenance request</p></div><span className="pill pill-waiting">Pending</span></div></div>
    </section>
  );
}
