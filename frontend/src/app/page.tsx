"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import Link from "next/link";
import GridMendDashboard from "./gridmend-dashboard";

type Value = boolean | number | string;
type Channel = {
  label: string;
  direction: "input" | "output";
  type: "boolean" | "integer" | "number" | "string" | "enum";
  unit?: string;
  minimum?: number;
  maximum?: number;
  options: string[];
  max_length: number;
};
type Capabilities = {
  board: string;
  firmware: string;
  channels: Record<string, Channel>;
  specifications: Record<string, Value>;
};
type Packet = { ts: number; data: Record<string, Value> };
type Device = {
  id: string;
  name: string;
  board: string;
  owner: string;
  lifecycle: string;
  status: string;
  last_seen: number | null;
  capabilities: Capabilities | null;
  telemetry: Packet | null;
};
type Command = { id: string; target: string; state: Value; status: string };
type Detail = { device: Device; commands: Command[] };
type Snapshot = {
  devices: Device[];
  mqtt_connected: boolean;
  mqtt_host?: string;
  mqtt_port?: number;
  mqtt_topic_prefix?: string;
  open_test_mode?: boolean;
};
type LiveEvent = {
  type: string;
  device_id?: string;
  payload?:
    | Packet
    | { capabilities: Capabilities; ts: number }
    | Command
    | string;
  mqtt_connected?: boolean;
};

const api = (
  process.env.NEXT_PUBLIC_API_URL ??
  (process.env.NODE_ENV === "production" ? "" : "http://localhost:8000")
).replace(/\/$/, "");

function formatValue(value: Value | undefined, unit?: string): string {
  if (value === undefined) return "Waiting for data";
  if (typeof value === "boolean") return value ? "ON" : "OFF";
  return unit ? `${value} ${unit}` : String(value);
}

function statusPillClass(status: string): string {
  if (status === "online") return "pill pill-online";
  if (status === "offline" || status === "revoked") return "pill pill-offline";
  return "pill pill-waiting";
}

function OutputControl({
  channel,
  currentValue,
  disabled,
  send,
}: {
  channel: Channel;
  currentValue: Value | undefined;
  disabled: boolean;
  send: (value: Value) => Promise<void>;
}) {
  const [value, setValue] = useState("");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send(
      channel.type === "integer" || channel.type === "number"
        ? Number(value)
        : value,
    );
  }

  if (channel.type === "boolean") {
    return (
      <div className="actions">
        <button
          type="button"
          className={currentValue === true ? "btn-active" : ""}
          disabled={disabled}
          onClick={() => void send(true)}
        >
          Turn ON
        </button>
        <button
          type="button"
          className={currentValue === false ? "btn-active" : "btn-secondary"}
          disabled={disabled}
          onClick={() => void send(false)}
        >
          Turn OFF
        </button>
      </div>
    );
  }

  return (
    <form className="actions" onSubmit={submit}>
      {channel.type === "enum" ? (
        <select
          aria-label={channel.label}
          required
          disabled={disabled}
          value={value}
          onChange={(event) => setValue(event.target.value)}
        >
          <option value="" disabled>
            Select value
          </option>
          {channel.options.map((option) => (
            <option key={option}>{option}</option>
          ))}
        </select>
      ) : (
        <input
          aria-label={channel.label}
          disabled={disabled}
          required
          type={channel.type === "string" ? "text" : "number"}
          step={channel.type === "integer" ? 1 : "any"}
          min={channel.minimum}
          max={channel.maximum}
          maxLength={channel.max_length}
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      )}
      <button disabled={disabled || value === ""}>Send</button>
    </form>
  );
}

export default function Home() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [deviceError, setDeviceError] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [connection, setConnection] = useState("Connecting");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [session, setSession] = useState<{ user: { name: string } | null; login_available: boolean; csrf?: string } | null>(null);

  const [name, setName] = useState("");
  const [customId, setCustomId] = useState("");
  const [board, setBoard] = useState("ESP32");
  const [confirmDelete, setConfirmDelete] = useState(false);

  const csrfRef = useRef("");
  const busyRef = useRef(false);
  const selectedRef = useRef<string | null>(null);

  const request = useCallback(
    async (path: string, options: RequestInit = {}) => {
      const headers = new Headers(options.headers);
      if (options.body) headers.set("Content-Type", "application/json");
      if (options.method && options.method !== "GET") headers.set("X-CSRF-Token", csrfRef.current);
      const response = await fetch(`${api}${path}`, {
        ...options,
        headers,
        credentials: "include",
        signal: options.signal ?? AbortSignal.timeout(20000),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          typeof body.detail === "string"
            ? body.detail
            : `Request failed (${response.status})`,
        );
      }
      return body;
    },
    [],
  );

  useEffect(() => {
    const abort = new AbortController();
    void request("/auth/session", { signal: abort.signal }).then((value) => {
      if (!abort.signal.aborted) {
        csrfRef.current = value.csrf ?? "";
        setSession(value);
      }
    }).catch((cause) => {
      if (!abort.signal.aborted) setError(cause instanceof Error ? cause.message : String(cause));
    });
    return () => abort.abort();
  }, [request]);
  const refresh = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const value: Snapshot = await request("/api/devices", { signal });
        if (!signal?.aborted) {
          setSnapshot(value);
          setDeviceError("");
        }
      } catch (cause) {
        if (!signal?.aborted) {
          const message = cause instanceof Error ? cause.message : String(cause);
          setDeviceError(`Could not load devices: ${message}. Check that the backend is running and try again.`);
        }
        throw cause;
      }
    },
    [request],
  );

  const openDevice = useCallback(
    async (deviceId: string) => {
      selectedRef.current = deviceId;
      setConfirmDelete(false);
      const value: Detail = await request(`/api/devices/${deviceId}`);
      if (selectedRef.current === deviceId) {
        setDetail(value);
      }
    },
    [request],
  );

  useEffect(() => {
    const abort = new AbortController();
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let refreshing = false;

    async function sync() {
      if (refreshing || abort.signal.aborted) return;
      refreshing = true;
      try {
        await refresh(abort.signal);
      } catch {
        // refresh reports device errors in the device section.
      } finally {
        refreshing = false;
      }
    }

    function connect() {
      if (abort.signal.aborted) return;
      const url = new URL(`${api}/ws`, window.location.origin);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(url);
      setConnection("Connecting");

      socket.onmessage = ({ data }) => {
        if (abort.signal.aborted) return;
        let event: LiveEvent;
        try {
          event = JSON.parse(data);
        } catch {
          return;
        }
        if (event.type === "ready") {
          attempt = 0;
          setConnection("Live");
          void sync();
          return;
        }
        if (event.type === "heartbeat") {
          setSnapshot((previous) =>
            previous
              ? { ...previous, mqtt_connected: !!event.mqtt_connected }
              : previous,
          );
          return;
        }
        if (event.type === "access_removed") {
          if (selectedRef.current === event.device_id) {
            selectedRef.current = null;
            setDetail(null);
          }
          void sync();
          return;
        }
        if (event.type === "device_updated") {
          void sync();
          return;
        }

        function updateDevice(device: Device): Device {
          if (device.id !== event.device_id) return device;
          if (event.type === "telemetry") {
            const packet = event.payload as Packet;
            return {
              ...device,
              telemetry: packet,
              last_seen: packet.ts,
              status: "online",
              lifecycle: "active",
            };
          }
          if (event.type === "capabilities") {
            const packet = event.payload as {
              capabilities: Capabilities;
              ts: number;
            };
            return {
              ...device,
              capabilities: packet.capabilities,
              telemetry: null,
              last_seen: packet.ts,
              status: "online",
              lifecycle: "active",
            };
          }
          if (event.type === "status" && typeof event.payload === "string") {
            return { ...device, status: event.payload };
          }
          return device;
        }

        setSnapshot((previous) =>
          previous
            ? { ...previous, devices: previous.devices.map(updateDevice) }
            : previous,
        );
        setDetail((previous) => {
          if (!previous || previous.device.id !== event.device_id)
            return previous;
          if (event.type === "command") {
            const command = event.payload as Command;
            return {
              device: previous.device,
              commands: [
                command,
                ...previous.commands.filter((item) => item.id !== command.id),
              ].slice(0, 50),
            };
          }
          return { ...previous, device: updateDevice(previous.device) };
        });
      };

      socket.onclose = () => {
        if (!abort.signal.aborted) {
          setConnection("Reconnecting");
          retry = setTimeout(connect, Math.min(1000 * 2 ** attempt++, 30000));
        }
      };
      socket.onerror = () => {
        if (!abort.signal.aborted) setConnection("Interrupted");
      };
    }

    void sync();
    connect();
    const poll = setInterval(sync, 10000);
    return () => {
      abort.abort();
      clearInterval(poll);
      clearTimeout(retry);
      socket?.close();
    };
  }, [refresh]);

  useEffect(() => {
    if (!detail?.device.id) return;
    const id = detail.device.id;
    const abort = new AbortController();
    let pending = false;

    async function syncDetail() {
      if (pending) return;
      pending = true;
      try {
        const value: Detail = await request(`/api/devices/${id}`, {
          signal: abort.signal,
        });
        if (!abort.signal.aborted && selectedRef.current === id) {
          setDetail(value);
        }
      } catch {
        // Ignore transient background poll errors; live WS and manual refresh report failures.
      } finally {
        pending = false;
      }
    }

    const poll = setInterval(syncDetail, 5000);
    return () => {
      abort.abort();
      clearInterval(poll);
    };
  }, [detail?.device.id, request]);

  async function act(work: () => Promise<void>) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  const selectedStatus = detail
    ? (snapshot?.devices.find((item) => item.id === detail.device.id)?.status ??
      detail.device.status)
    : "unknown";
  const controlsDisabled =
    busy || !snapshot?.mqtt_connected || selectedStatus !== "online";
  const topicPrefix = snapshot?.mqtt_topic_prefix || "symbiot";

  return (
    <main className="workspace">
      <header className="topbar">
        <div className="brand">
          <Link href="/" className="wordmark">
            symbiot.
          </Link>
          <nav className="nav-links" aria-label="Primary">
            <Link href="/" className="nav-link nav-link-active">
              Workspace
            </Link>
            <Link href="/esp32/" className="nav-link">
              ESP32 Code &amp; Comms
            </Link>
          </nav>
        </div>
        <div className="status-strip">
          {session?.user ? <span className="pill">{session.user.name}</span> : session?.login_available ? <a className="nav-link" href={`${api}/auth/login`}>Sign in</a> : session ? <span className="pill">Sign-in unavailable</span> : null}
          <span
            className={
              connection === "Live"
                ? "pill pill-online"
                : "pill pill-waiting"
            }
          >
            Stream: {connection}
          </span>
          <span
            className={
              snapshot?.mqtt_connected
                ? "pill pill-online"
                : "pill pill-offline"
            }
          >
            MQTT: {snapshot?.mqtt_connected ? "Connected" : "Connecting"}
          </span>
        </div>
      </header>

      <div className="hero-intro">
        <h1>ESP Cloud Workspace</h1>
        <p>
          Connect your ESP32 to the cloud MQTT broker below. Boards appear
          automatically when they come online, or you can pre-register a Device
          ID.
        </p>
      </div>

      {error && (
        <p className="banner banner-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="banner" role="status">
          {notice}
        </p>
      )}

      {(snapshot || !deviceError) && <GridMendDashboard devices={snapshot?.devices ?? null} />}

      <section className="card">
        <div className="card-head">
          <div>
            <h2>Cloud MQTT Connection</h2>
            <p className="muted">
              Enter your Wi-Fi and MQTT settings on the{" "}
              <Link href="/esp32/">ESP32 Code &amp; Comms</Link> page to generate
              and copy a ready-to-flash <code>esp32.ino</code> sketch.
            </p>
          </div>
        </div>
        <div className="mqtt-meta">
          <div className="meta-box">
            <span className="meta-label">Broker Host</span>
            <code>{snapshot?.mqtt_host || "broker.hivemq.com"}</code>
          </div>
          <div className="meta-box">
            <span className="meta-label">TCP Port</span>
            <code>{snapshot?.mqtt_port ?? 1883}</code>
          </div>
          <div className="meta-box">
            <span className="meta-label">Topic Prefix</span>
            <code>{topicPrefix}</code>
          </div>
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <div>
            <h2>Add ESP Device (Optional)</h2>
            <p className="muted">
              Devices auto-register when powered on, or pre-add one by Device
              ID.
            </p>
          </div>
        </div>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void act(async () => {
              const device: Device = await request("/api/devices", {
                method: "POST",
                body: JSON.stringify({
                  name,
                  board,
                  device_id: customId.trim() || null,
                }),
              });
              setName("");
              setCustomId("");
              await refresh();
              await openDevice(device.id);
              setNotice(`Device ${device.id} ready for MQTT connection.`);
            });
          }}
        >
          <label className="field">
            Device Name
            <input
              required
              maxLength={80}
              placeholder="Desk ESP32"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <label className="field">
            Device ID (optional)
            <input
              maxLength={64}
              pattern="[A-Za-z0-9_-]+"
              placeholder="esp32-desk-1"
              value={customId}
              onChange={(event) => setCustomId(event.target.value)}
            />
          </label>
          <label className="field">
            Board
            <input
              required
              maxLength={32}
              pattern="[A-Za-z0-9_. -]+"
              value={board}
              onChange={(event) => setBoard(event.target.value)}
            />
          </label>
          <button disabled={busy || !name.trim()}>Add ESP Device</button>
        </form>
      </section>

      <section className="card">
        <div className="card-head">
          <div>
            <h2>Connected Devices</h2>
            <p className="muted">
              Select any board to monitor its declared channels and send
              commands.
            </p>
          </div>
          <button
            type="button"
            className="btn-secondary"
            disabled={busy}
            onClick={() => void act(async () => refresh())}
          >
            Refresh
          </button>
        </div>

        {deviceError && (
          <div className="banner banner-error" role="alert">
            <p>{deviceError}{snapshot && " Showing the last loaded devices; their status may be out of date."}</p>
            <button type="button" className="btn-secondary" onClick={() => {
              setDeviceError("");
              void refresh().catch(() => {});
            }}>Retry</button>
          </div>
        )}
        {!snapshot && !deviceError ? (
          <p className="muted">Loading devices…</p>
        ) : !snapshot ? null : snapshot.devices.length === 0 ? (
          <p className="muted">
            No ESP devices connected yet. Flash{" "}
            <code>firmware/esp32/esp32.ino</code> with prefix{" "}
            <code>{topicPrefix}</code> and power on your board.
          </p>
        ) : (
          <div className="projects-grid">
            {snapshot.devices.map((device) => (
              <article
                key={device.id}
                className={`subcard${detail?.device.id === device.id ? " subcard-active" : ""}`}
              >
                <div className="subcard-top">
                  <h3>{device.name}</h3>
                  <span className={statusPillClass(device.status)}>
                    {device.status || "waiting"}
                  </span>
                </div>
                <code>{device.id}</code>
                <span className="muted">
                  {device.capabilities?.board ?? device.board} ·{" "}
                  {device.last_seen
                    ? `Seen ${new Date(device.last_seen * 1000).toLocaleTimeString()}`
                    : "Waiting for MQTT packet"}
                </span>
                <div className="actions">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void act(async () => openDevice(device.id))}
                  >
                    {detail?.device.id === device.id
                      ? "Selected"
                      : "Open Controls"}
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {detail && (
        <section className="card" aria-labelledby="device-title">
          <div className="card-head">
            <div>
              <div className="actions">
                <h2 id="device-title">{detail.device.name}</h2>
                <span className={statusPillClass(selectedStatus)}>
                  {selectedStatus}
                </span>
              </div>
              <code>{detail.device.id}</code>
            </div>
            <div className="actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => {
                  selectedRef.current = null;
                  setDetail(null);
                }}
              >
                Close
              </button>
              <button
                type="button"
                className="btn-danger"
                disabled={busy}
                onClick={() => setConfirmDelete(true)}
              >
                Delete
              </button>
            </div>
          </div>

          {confirmDelete && (
            <div className="banner banner-error">
              <p>Delete {detail.device.name} and its local history?</p>
              <div className="actions">
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={busy}
                  onClick={() => setConfirmDelete(false)}
                >
                  Cancel
                </button>
                <button
                  type="button"
                  className="btn-danger"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      const deletedId = detail.device.id;
                      await request(`/api/devices/${deletedId}`, {
                        method: "DELETE",
                      });
                      setConfirmDelete(false);
                      selectedRef.current = null;
                      setDetail(null);
                      await refresh();
                      setNotice(`Removed ${deletedId}.`);
                    })
                  }
                >
                  Confirm Delete
                </button>
              </div>
            </div>
          )}

          <div className="mqtt-meta">
            <div className="meta-box">
              <span className="meta-label">Telemetry Topic</span>
              <code>{`${topicPrefix}/${detail.device.id}/telemetry`}</code>
            </div>
            <div className="meta-box">
              <span className="meta-label">Command Topic</span>
              <code>{`${topicPrefix}/${detail.device.id}/cmd`}</code>
            </div>
            <div className="meta-box">
              <span className="meta-label">Status Topic</span>
              <code>{`${topicPrefix}/${detail.device.id}/status`}</code>
            </div>
          </div>

          {!detail.device.capabilities ? (
            <p className="muted" style={{ marginTop: 16 }}>
              Waiting for the ESP32 to publish its capabilities packet.
            </p>
          ) : (
            <>
              <div className="spec-grid" style={{ marginTop: 16 }}>
                <span className="spec-chip">
                  Board: {detail.device.capabilities.board}
                </span>
                <span className="spec-chip">
                  Firmware: {detail.device.capabilities.firmware}
                </span>
                {Object.entries(detail.device.capabilities.specifications).map(
                  ([key, value]) => (
                    <span className="spec-chip" key={key}>
                      {key}: {String(value)}
                    </span>
                  ),
                )}
              </div>

              <div className="projects-grid">
                {Object.entries(detail.device.capabilities.channels).map(
                  ([key, channel]) => {
                    const current = detail.device.telemetry?.data[key];
                    return (
                      <article className="subcard" key={key}>
                        <div className="subcard-top">
                          <h4>{channel.label}</h4>
                          <span className="pill">{channel.direction}</span>
                        </div>
                        <code>{key}</code>
                        <div className="reading-value">
                          {formatValue(current, channel.unit)}
                        </div>
                        {channel.direction === "output" && (
                          <OutputControl
                            key={`${detail.device.id}:${key}`}
                            channel={channel}
                            currentValue={current}
                            disabled={controlsDisabled}
                            send={async (value) =>
                              act(async () => {
                                const command: Command = await request(
                                  `/api/devices/${detail.device.id}/commands`,
                                  {
                                    method: "POST",
                                    body: JSON.stringify({
                                      target: key,
                                      state: value,
                                      request_id: crypto.randomUUID(),
                                    }),
                                  },
                                );
                                setDetail((currentDetail) =>
                                  currentDetail?.device.id === detail.device.id
                                    ? {
                                        ...currentDetail,
                                        commands: [
                                          command,
                                          ...currentDetail.commands.filter(
                                            (item) => item.id !== command.id,
                                          ),
                                        ].slice(0, 50),
                                      }
                                    : currentDetail,
                                );
                              })
                            }
                          />
                        )}
                      </article>
                    );
                  },
                )}
              </div>
            </>
          )}

          <h3 style={{ marginTop: 22, marginBottom: 10 }}>Recent Commands</h3>
          {detail.commands.length ? (
            <ul className="cmd-list">
              {detail.commands.slice(0, 10).map((command) => (
                <li className="cmd-item" key={command.id}>
                  <span>
                    <code>{command.target}</code> →{" "}
                    <strong>{formatValue(command.state)}</strong>
                  </span>
                  <span className="pill">{command.status}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No commands sent yet.</p>
          )}
        </section>
      )}

      <footer className="footer-note">
        SYMBIOT · Cloud MQTT Open Test Workspace ({snapshot?.mqtt_host || "broker.hivemq.com"}:{snapshot?.mqtt_port ?? 1883})
      </footer>
    </main>
  );
}


