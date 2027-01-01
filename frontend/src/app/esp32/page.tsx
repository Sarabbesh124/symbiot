"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { createDeviceSync } from "./device-sync";

type Device = { id: string; name: string; status: string; capabilities: { board: string; channels: Record<string, unknown> } | null };
type Snapshot = { devices: Device[]; mqtt_connected: boolean; mqtt_host?: string; mqtt_port?: number; mqtt_topic_prefix?: string };
type LiveEvent = { type: string; device_id?: string; payload?: unknown; mqtt_connected?: boolean };
type LogEntry = { id: number; at: string; kind: string; deviceId: string; payload: string };

const api = (process.env.NEXT_PUBLIC_API_URL ?? (process.env.NODE_ENV === "production" ? "" : "http://localhost:8000")).replace(/\/$/, "");

export default function Esp32Page() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [connection, setConnection] = useState("Connecting");
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [logs, setLogs] = useState<LogEntry[]>([]);

  useEffect(() => {
    const abort = new AbortController();
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let logId = 0;
    const coordinator = createDeviceSync<Snapshot>({
      async fetchSnapshot() {
        const response = await fetch(`${api}/api/devices`, {
          credentials: "include",
          cache: "no-store",
          signal: AbortSignal.any([abort.signal, AbortSignal.timeout(20000)]),
        });
        if (!response.ok) throw new Error(`Device request failed (${response.status})`);
        return await response.json() as Snapshot;
      },
      onSnapshot(value) { setSnapshot(value); setError(""); },
      onError(cause) { setError(cause instanceof Error ? cause.message : String(cause)); },
      onRemoval(removedId) {
        setLogs((previous) => previous.filter((entry) => entry.deviceId !== removedId));
        setSnapshot((previous) => previous ? { ...previous, devices: previous.devices.filter((device) => device.id !== removedId) } : previous);
        setSelectedId((previous) => previous === removedId ? "" : previous);
      },
    });
    const sync = coordinator.sync;

    function connect() {
      if (abort.signal.aborted) return;
      const url = new URL(`${api}/ws`, window.location.origin);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(url);
      setConnection("Connecting");
      socket.onmessage = ({ data }) => {
        if (abort.signal.aborted) return;
        let event: LiveEvent;
        try { event = JSON.parse(data); } catch { return; }
        if (event.type === "ready") {
          attempt = 0;
          setConnection("Live");
          void sync();
          return;
        }
        if (event.type === "heartbeat") {
          setSnapshot((previous) => previous ? { ...previous, mqtt_connected: !!event.mqtt_connected } : previous);
          return;
        }
        if (event.type === "access_removed" && event.device_id) {
          coordinator.removeAccess(event.device_id);
          return;
        }
        if (event.device_id && !coordinator.canAcceptEvent(event.device_id) && event.type !== "device_updated") return;
        if (event.type === "device_updated" || event.type === "status" || event.type === "capabilities") void sync();
        if (event.device_id && ["status", "capabilities", "telemetry", "command"].includes(event.type)) {
          const entry = { id: ++logId, at: new Date().toLocaleTimeString(), kind: event.type, deviceId: event.device_id, payload: typeof event.payload === "string" ? event.payload : JSON.stringify(event.payload ?? {}) };
          setLogs((previous) => [entry, ...previous].slice(0, 30));
        }
      };
      socket.onclose = () => {
        if (!abort.signal.aborted) {
          setConnection("Reconnecting");
          retry = setTimeout(connect, Math.min(1000 * 2 ** attempt++, 30000));
        }
      };
      socket.onerror = () => { if (!abort.signal.aborted) setConnection("Interrupted"); };
    }

    void sync();
    connect();
    const poll = setInterval(() => void sync(), 10000);
    return () => { coordinator.dispose(); abort.abort(); clearInterval(poll); clearTimeout(retry); socket?.close(); };
  }, []);

  const selected = snapshot?.devices.find((device) => device.id === selectedId);
  const prefix = snapshot?.mqtt_topic_prefix;

  return (
    <main className="workspace comms-workspace">
      <header className="topbar">
        <div className="brand">
          <Link href="/" className="wordmark">Grid<span>Mend</span></Link>
          <nav className="nav-links" aria-label="Primary">
            <Link href="/" className="nav-link">Workspace</Link>
            <Link href="/esp32/" className="nav-link nav-link-active">ESP32 Code &amp; Comms</Link>
          </nav>
        </div>
        <div className="status-strip">
          <span className={connection === "Live" ? "pill pill-online" : "pill pill-waiting"}>Stream: {connection}</span>
          <span className={snapshot?.mqtt_connected ? "pill pill-online" : "pill pill-waiting"}>MQTT: {snapshot ? (snapshot.mqtt_connected ? "Connected" : "Disconnected") : "Unknown"}</span>
        </div>
      </header>
      <div className="hero-intro">
        <h1>Device communications</h1>
        <p>Inspect accessible devices and the events received by the backend.</p>
      </div>
      {error && <p className="banner banner-error" role="alert">Could not refresh devices: {error}. {snapshot && "Previously loaded connection details may be out of date."}</p>}
      {connection !== "Live" && <p className="banner" role="status">Stream: {connection}. Displayed events and connection details may be out of date.</p>}
      <section className="card comms-firmware">
        <h2>Current firmware</h2>
        <p>Available readings depend on the firmware and capabilities reported by each device. Relay output reports do not confirm physical relay position.</p>
        <p>It uses a static device ID and plaintext MQTT; it does not implement the backend&apos;s claim flow or TLS. It is suitable only for the local open test configuration, not the authenticated production provisioning flow.</p>
        <p>The old sketch generator accepted and embedded credentials in browser-generated code, so it is unavailable. Keep credentials out of browser code and source control. Configure the backend privately and use compatible firmware for secure provisioning.</p>
      </section>
      <section className="card comms-connections">
        <div className="card-head"><div><h2>Connection and topics</h2><p className="muted">Values come from the backend. Select an accessible device to view its topic names.</p></div></div>
        <label className="field">Device
          <select value={selected?.id ?? ""} onChange={(event) => setSelectedId(event.target.value)}>
            <option value="">Select a device</option>
            {snapshot?.devices.map((device) => <option key={device.id} value={device.id}>{device.name} ({device.id})</option>)}
          </select>
        </label>
        {selected && <p className="muted">Connectivity: {selected.status || "unknown"}{selected.capabilities ? ` · ${selected.capabilities.board} · ${Object.keys(selected.capabilities.channels).length} declared channels` : " · Capabilities not reported"}</p>}
        <div className="mqtt-meta">
          <div className="meta-box"><span className="meta-label">Broker</span><code>{snapshot?.mqtt_host || "Not reported"}{snapshot?.mqtt_port ? `:${snapshot.mqtt_port}` : ""}</code></div>
          {([ ["Telemetry", "telemetry"], ["Commands", "cmd"], ["Status", "status"] ] as const).map(([label, suffix]) => <div className="meta-box" key={suffix}><span className="meta-label">{label}</span><code>{prefix && selected ? `${prefix}/${selected.id}/${suffix}` : "Select a device; topic prefix must be reported"}</code></div>)}
        </div>
      </section>
      <section className="card comms-events">
        <div className="card-head"><div><h2>Live events</h2><p className="muted">Last 30 authorized device events received in this browser session. They are not a complete history.</p></div><button className="btn-secondary" type="button" onClick={() => setLogs([])} disabled={!logs.length}>Clear events</button></div>
        {logs.length ? <ul className="log-list">{logs.map((entry) => <li className="log-entry" key={entry.id}><div className="log-meta"><span><strong>{entry.kind}</strong> · <code>{entry.deviceId}</code></span><span className="muted">{entry.at}</span></div><code>{entry.payload}</code></li>)}</ul> : <p className="muted">No events received in this session.</p>}
      </section>
    </main>
  );
}
