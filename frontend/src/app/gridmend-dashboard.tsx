"use client";

import { formatChannelValue, formatNumericReading, readingFreshness } from "./telemetry";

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
  return formatChannelValue(channel, value);
}

function commandValue(device: DashboardDevice | null, commands: DashboardCommand[], key: string) {
  const channel = device?.capabilities?.channels[key];
  if (channel?.direction !== "output" || channel.type !== "boolean") return "Not reported";
  const command = commands.find((item) => item.target === key && typeof item.state === "boolean");
  return command ? `${command.state ? "On" : "Off"} (${command.status})` : "Not reported";
}

export default function GridMendDashboard({ devices, selectedDevice, commands, now, dataWarning, planCost, planningAvailable }: { devices: DashboardDevice[] | null; selectedDevice: DashboardDevice | null; commands: DashboardCommand[]; now: number | null; dataWarning: string; planCost: { value: string; context: string } | null; planningAvailable: boolean }) {
  const displayDevice = selectedDevice ?? (devices?.length === 1 ? devices[0] : null);
  const mainReading = (key: string, unit: string) => displayDevice ? formatNumericReading(displayDevice.capabilities?.channels[key], displayDevice.telemetry?.data[key], unit) : devices === null && dataWarning ? "Unavailable" : "Select a device";
  return (
    <section className="gridmend operations-dashboard" id="overview" aria-labelledby="gridmend-title">
      <div className="gridmend-heading">
        <div><span className="eyebrow">OPERATIONS / OVERVIEW</span><h2 id="gridmend-title">Energy overview</h2><p className="muted">{displayDevice ? `${displayDevice.name} · ${displayDevice.status || "unknown"} · ${readingFreshness(displayDevice.telemetry?.ts, now)}` : "Select a device to view its latest reported readings."}</p></div>
        <a className="dashboard-link" href="#connected-devices">{devices ? `${devices.length} accessible ${devices.length === 1 ? "device" : "devices"}` : dataWarning ? "Devices unavailable" : "Loading devices"} <span aria-hidden="true">↗</span></a>
      </div>
      <div className="dashboard-section overview-section">
        {dataWarning && <p className="banner banner-error" role="status">{dataWarning}</p>}
        <div className="overview-metrics" aria-label="Main supply overview">
          <div className="overview-metric metric-primary"><div className="metric-heading"><span>MAIN SUPPLY POWER</span><span>MEASURED</span></div><strong>{mainReading("main_power", "W")}</strong><div className="metric-rule" aria-hidden="true"><span /></div><small>Last reported · {displayDevice ? readingFreshness(displayDevice.telemetry?.ts, now) : "No device selected"}</small></div>
          <div className="overview-secondary">
            <div className="overview-metric"><span>SUPPLY VOLTAGE</span><strong>{mainReading("main_voltage", "V")}</strong><small>Device telemetry</small></div>
            <div className="overview-metric"><span>SUPPLY CURRENT</span><strong>{mainReading("main_current", "mA")}</strong><small>Device telemetry</small></div>
            <div className="overview-metric metric-planning"><span>PROJECTED PLAN COST</span><strong>{planCost?.value ?? "Unavailable"}</strong><small>{planCost?.context ?? (planningAvailable ? "No saved plan estimate" : "Planning data unavailable")}</small>{planningAvailable && <a href="#analytics">View estimates <span aria-hidden="true">↗</span></a>}</div>
          </div>
        </div>
      </div>
      <div className="dashboard-section port-section" id="ports">
        <div className="section-heading"><div><span className="eyebrow">DEVICE MONITORING</span><h3>Appliance ports</h3><p className="muted">{displayDevice ? `${displayDevice.name} · ${readingFreshness(displayDevice.telemetry?.ts, now)}. Relay reports do not confirm physical position.` : "Select a device below to see its port readings."}</p></div><span className="data-label">LATEST REPORTED VALUES</span></div>
        <div className="port-grid">{[1, 2, 3].map((port) => {
          const prefix = `port${port}`;
          return <article className={`port-card port-card-${port}`} key={port}><div className="port-card-head"><div><span className="port-number">DEVICE PORT</span><h4>Port {port}</h4></div><span className="port-index">{String(port).padStart(2, "0")}</span></div><div className="port-primary"><span>REPORTED POWER</span><strong>{portValue(displayDevice, `${prefix}_power`, "reading")}</strong></div><dl className="port-status">
            <div><dt>Voltage</dt><dd>{portValue(displayDevice, `${prefix}_voltage`, "reading")}</dd></div>
            <div><dt>Current</dt><dd>{portValue(displayDevice, `${prefix}_current`, "reading")}</dd></div>
            <div><dt>Last relay command</dt><dd>{commandValue(selectedDevice, commands, `${prefix}_relay`)}</dd></div>
            <div><dt>Relay output report</dt><dd>{portValue(displayDevice, `${prefix}_relay`, "relay")}</dd></div>
            <div><dt>Relay feedback</dt><dd>{portValue(displayDevice, `${prefix}_relay_feedback`, "relay")}</dd></div>
            <div><dt>Fault</dt><dd>{portValue(displayDevice, `${prefix}_fault`, "fault")}</dd></div>
          </dl></article>;
        })}</div>
      </div>
      <div className="dashboard-section device-detail-section">
        <div className="section-heading"><div><h3>Device status &amp; readings</h3><p className="muted">Last reported values from declared channels. Connectivity and telemetry age are separate.</p></div><span className="data-label">API DATA</span></div>
        {dataWarning && <p className="banner banner-error" role="status">{dataWarning}</p>}
        {!devices ? <p className="muted">{dataWarning ? "Device data unavailable. Retry under Devices." : "Waiting for device data."}</p> : devices.length === 0 ? <p className="muted">No accessible devices yet.</p> : <div className="device-readings">{devices.map((device) => <article key={device.id} className="device-reading"><div className="subcard-top"><strong>{device.name}</strong><span className={`pill ${device.status === "online" ? "pill-online" : device.status === "offline" ? "pill-offline" : "pill-waiting"}`}>Connectivity: {device.status || "unknown"}</span></div><p className="muted">{device.last_seen ? `Last device activity ${new Date(device.last_seen * 1000).toLocaleString()}` : "No device activity reported"}</p><p className="muted">{readingFreshness(device.telemetry?.ts, now)}{device.telemetry?.ts ? ` · ${new Date(device.telemetry.ts * 1000).toLocaleString()}` : ""}</p>{device.capabilities && Object.keys(device.capabilities.channels).length > 0 ? <dl className="reading-list">{Object.entries(device.capabilities.channels).map(([key, channel]) => { const value = device.telemetry?.data[key]; return <div key={key}><dt>{channel.label}</dt><dd>{formatChannelValue(channel, value)}</dd></div>; })}</dl> : <p className="muted">No declared readings reported.</p>}</article>)}</div>}
      </div>
      <div className="dashboard-section fault-summary" id="faults"><div><h3>Reported faults</h3><p className="muted">Device reports only; unavailable is not a clear fault state.</p></div><dl>{[1, 2, 3].map((port) => <div key={port}><dt>Port {port}</dt><dd>{portValue(displayDevice, `port${port}_fault`, "fault")}</dd></div>)}</dl></div>
    </section>
  );
}
