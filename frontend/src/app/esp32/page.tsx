"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";

type Channel = {
  label: string;
  direction: "input" | "output";
  type: "boolean" | "integer" | "number" | "string" | "enum";
  unit?: string;
  options: string[];
};
type Capabilities = {
  board: string;
  firmware: string;
  channels: Record<string, Channel>;
};
type Device = {
  id: string;
  name: string;
  status: string;
  capabilities: Capabilities | null;
};
type Snapshot = {
  devices: Device[];
  mqtt_connected: boolean;
  mqtt_host?: string;
  mqtt_port?: number;
  mqtt_topic_prefix?: string;
};
type CommLog = {
  id: string;
  at: string;
  kind: string;
  deviceId: string;
  payload: string;
};

const api = (
  process.env.NEXT_PUBLIC_API_URL ??
  (process.env.NODE_ENV === "production" ? "" : "http://localhost:8000")
).replace(/\/$/, "");

function cppEscape(value: string): string {
  return value
    .replace(/\\/g, "\\\\")
    .replace(/"/g, '\\"')
    .replace(/\r?\n/g, " ");
}

function buildEsp32Sketch(params: {
  wifiSsid: string;
  wifiPassword: string;
  mqttHost: string;
  mqttPort: number;
  mqttUsername: string;
  mqttPassword: string;
  topicPrefix: string;
  deviceId: string;
}): string {
  const ssid = cppEscape(params.wifiSsid || "YOUR_WIFI_NAME");
  const wifiPass = cppEscape(params.wifiPassword);
  const host = cppEscape(params.mqttHost || "broker.hivemq.com");
  const port = Number.isFinite(params.mqttPort) && params.mqttPort > 0 ? params.mqttPort : 1883;
  const user = cppEscape(params.mqttUsername);
  const pass = cppEscape(params.mqttPassword);
  const prefix = cppEscape(params.topicPrefix || "symbiot");
  const deviceId = cppEscape(params.deviceId || "esp32-device-1");

  return `#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <time.h>

// Universal SYMBIOT ESP32 Sketch — touches NO GPIO pins by default.
// Power your board, paste into Arduino IDE as esp32.ino, and upload.
// Required libraries: PubSubClient (Nick O'Leary) + ArduinoJson (v7+)
#define WIFI_SSID "${ssid}"
#define WIFI_PASSWORD "${wifiPass}"
#define MQTT_HOST "${host}"
#define MQTT_PORT ${port}
#define MQTT_USERNAME "${user}"
#define MQTT_PASSWORD "${pass}"
#define MQTT_TOPIC_PREFIX "${prefix}"
#define DEVICE_ID "${deviceId}"
#define SYMBIOT_FIRMWARE_VERSION "2.1.0-universal"

WiFiClient network;
PubSubClient mqtt(network);

String telemetryTopic;
String commandTopic;
String statusTopic;
String mqttClientId;

JsonDocument acknowledgment;
String recentCommandIds[16];
int recentCommandSlot = 0;

bool failSafeApplied = false;
bool disconnected = true;
unsigned long lastTelemetry = 0;
unsigned long lastWifiAttempt = 0;
unsigned long nextAttempt = 0;
unsigned long reconnectDelay = 1000;
unsigned long disconnectedSince = 0;

// --- Project Hooks: customize here for your specific board/pins/sensors ---
void setupProject() {
  // No pins initialized by default. Add your board's pinMode/sensor setup here.
}

void loopProject() {}

void describeProject(JsonObject channels) {
  // Universal network/runtime inputs (no GPIO pins assumed)
  JsonObject rssi = channels["rssi"].to<JsonObject>();
  rssi["label"] = "Wi-Fi Signal";
  rssi["direction"] = "input";
  rssi["type"] = "integer";
  rssi["unit"] = "dBm";

  JsonObject uptime = channels["uptime_s"].to<JsonObject>();
  uptime["label"] = "Uptime";
  uptime["direction"] = "input";
  uptime["type"] = "integer";
  uptime["unit"] = "s";

  // Example output channel (uncomment & adapt to your actual pin/actuator):
  // JsonObject out = channels["ch1"].to<JsonObject>();
  // out["label"] = "Channel 1";
  // out["direction"] = "output";
  // out["type"] = "boolean";
}

void readProject(JsonObject data) {
  data["rssi"] = WiFi.RSSI();
  data["uptime_s"] = static_cast<long>(millis() / 1000UL);
}

const char *applyProjectCommand(const char *target, JsonVariantConst value) {
  (void)target;
  (void)value;
  // Handle your declared output channels here and return "applied".
  return "rejected";
}

void projectDisconnected() {
  // Handle any board-specific fail-safe state if connectivity drops.
}
// -------------------------------------------------------------------------

bool clockReady() {
  return time(nullptr) >= 1704067200;
}

long long currentTimestamp() {
  return clockReady() ? static_cast<long long>(time(nullptr)) : 0;
}

bool wasCommandExecuted(const String &id) {
  for (int i = 0; i < 16; ++i) {
    if (recentCommandIds[i] == id) return true;
  }
  return false;
}

void rememberCommand(const String &id) {
  recentCommandIds[recentCommandSlot] = id;
  recentCommandSlot = (recentCommandSlot + 1) % 16;
}

void publishCapabilities() {
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["ts"] = currentTimestamp();
  JsonObject cap = doc["capabilities"].to<JsonObject>();
  cap["board"] = ESP.getChipModel();
  cap["firmware"] = SYMBIOT_FIRMWARE_VERSION;
  JsonObject specs = cap["specifications"].to<JsonObject>();
  specs["cores"] = ESP.getChipCores();
  specs["flash_bytes"] = ESP.getFlashChipSize();
  specs["sdk"] = ESP.getSdkVersion();
  describeProject(cap["channels"].to<JsonObject>());
  String body;
  serializeJson(doc, body);
  if (body.length() <= 8192) {
    mqtt.publish(telemetryTopic.c_str(), body.c_str(), false);
  }
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["ts"] = currentTimestamp();
  readProject(doc["data"].to<JsonObject>());
  if (!acknowledgment.isNull()) {
    doc["ack"].set(acknowledgment.as<JsonObjectConst>());
  }
  String body;
  serializeJson(doc, body);
  if (body.length() <= 8192) {
    mqtt.publish(telemetryTopic.c_str(), body.c_str(), false);
  }
}

void onCommand(char *topic, byte *payload, unsigned int length) {
  if (String(topic) != commandTopic || length > 2048) return;
  JsonDocument command;
  if (deserializeJson(command, payload, length) || !command.is<JsonObject>() || command.size() != 4) return;
  if (!command["command_id"].is<const char *>() ||
      !command["target"].is<const char *>() ||
      command["state"].isNull() ||
      !command["expires_at"].is<long long>()) {
    return;
  }

  String id = command["command_id"].as<String>();
  String target = command["target"].as<String>();
  long long expiry = command["expires_at"].as<long long>();
  if (id.length() != 36 || target.length() == 0 || target.length() > 64) return;

  acknowledgment.clear();
  acknowledgment["command_id"] = id;
  acknowledgment["target"] = target;
  acknowledgment["state"].set(command["state"]);

  if (clockReady()) {
    long long now = static_cast<long long>(time(nullptr));
    if (expiry < now || expiry > now + 60) {
      acknowledgment["result"] = "expired";
      publishTelemetry();
      return;
    }
  }

  if (wasCommandExecuted(id)) {
    acknowledgment["result"] = "applied";
    publishTelemetry();
    return;
  }

  JsonDocument declared;
  describeProject(declared.to<JsonObject>());
  JsonObjectConst channel = declared[target].as<JsonObjectConst>();
  const char *result = "rejected";
  if (!channel.isNull() && channel["direction"].as<String>() == "output") {
    result = applyProjectCommand(target.c_str(), command["state"].as<JsonVariantConst>());
  }

  acknowledgment["result"] = result;
  if (String(result) == "applied") {
    rememberCommand(id);
  }
  publishTelemetry();
}

bool connectMqtt() {
  if (strlen(MQTT_USERNAME) > 0) {
    return mqtt.connect(
      mqttClientId.c_str(),
      MQTT_USERNAME,
      MQTT_PASSWORD,
      statusTopic.c_str(),
      1,
      true,
      "offline",
      true
    );
  }
  return mqtt.connect(
    mqttClientId.c_str(),
    statusTopic.c_str(),
    1,
    true,
    "offline"
  );
}

void setup() {
  Serial.begin(115200);
  setupProject();

  String prefix = String(MQTT_TOPIC_PREFIX);
  telemetryTopic = prefix + "/" + DEVICE_ID + "/telemetry";
  commandTopic = prefix + "/" + DEVICE_ID + "/cmd";
  statusTopic = prefix + "/" + DEVICE_ID + "/status";
  mqttClientId = String(DEVICE_ID) + "-" + String(static_cast<uint32_t>(ESP.getEfuseMac()), HEX);

  WiFi.mode(WIFI_STA);
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  configTime(0, 0, "pool.ntp.org", "time.cloudflare.com");

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onCommand);
  mqtt.setBufferSize(8448);
  mqtt.setKeepAlive(15);
  mqtt.setSocketTimeout(5);

  disconnectedSince = millis();
  Serial.printf("[SYMBIOT] Connecting Wi-Fi (%s) -> %s:%d [%s]\\n", WIFI_SSID, MQTT_HOST, MQTT_PORT, telemetryTopic.c_str());
}

void loop() {
  loopProject();
  unsigned long now = millis();

  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastWifiAttempt >= 10000) {
      lastWifiAttempt = now;
      Serial.println("[SYMBIOT] Reconnecting Wi-Fi...");
      WiFi.reconnect();
    }
    network.stop();
  }

  if (mqtt.connected()) {
    mqtt.loop();
  }

  if (!mqtt.connected()) {
    if (!disconnected) {
      disconnected = true;
      disconnectedSince = now;
    }
    if (now - disconnectedSince >= 30000 && !failSafeApplied) {
      projectDisconnected();
      failSafeApplied = true;
    }
    if (WiFi.status() == WL_CONNECTED && static_cast<long>(now - nextAttempt) >= 0) {
      if (connectMqtt()) {
        Serial.println("[SYMBIOT] Connected to Cloud MQTT.");
        if (mqtt.publish(statusTopic.c_str(), "online", true) &&
            mqtt.subscribe(commandTopic.c_str(), 1)) {
          disconnected = false;
          failSafeApplied = false;
          reconnectDelay = 1000;
          publishCapabilities();
          publishTelemetry();
        } else {
          network.stop();
        }
      } else {
        Serial.printf("[SYMBIOT] MQTT connect failed (rc=%d), retrying...\\n", mqtt.state());
      }
      nextAttempt = millis() + reconnectDelay;
      reconnectDelay = min(reconnectDelay * 2, 30000UL);
    }
  } else if (now - lastTelemetry >= 5000) {
    lastTelemetry = now;
    publishTelemetry();
  }

  delay(10);
}
`;
}

export default function Esp32GeneratorPage() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [connection, setConnection] = useState("Connecting");
  const [logs, setLogs] = useState<CommLog[]>([]);
  const [copied, setCopied] = useState(false);
  const [showWifiPass, setShowWifiPass] = useState(false);
  const [showMqttPass, setShowMqttPass] = useState(false);

  const [deviceId, setDeviceId] = useState("esp32-device-1");
  const [wifiSsid, setWifiSsid] = useState("");
  const [wifiPassword, setWifiPassword] = useState("");
  const [mqttHostOverride, setMqttHostOverride] = useState<string | null>(null);
  const [mqttPortOverride, setMqttPortOverride] = useState<string | null>(null);
  const [topicPrefixOverride, setTopicPrefixOverride] = useState<string | null>(null);
  const [mqttUsername, setMqttUsername] = useState("");
  const [mqttPassword, setMqttPassword] = useState("");

  const mqttHost = mqttHostOverride ?? snapshot?.mqtt_host ?? "broker.hivemq.com";
  const mqttPort = mqttPortOverride ?? (snapshot?.mqtt_port ? String(snapshot.mqtt_port) : "1883");
  const topicPrefix = topicPrefixOverride ?? snapshot?.mqtt_topic_prefix ?? "symbiot-f9f77a03";

  useEffect(() => {
    const abort = new AbortController();
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;

    async function syncSnapshot() {
      try {
        const response = await fetch(`${api}/api/devices`, {
          credentials: "include",
          signal: abort.signal,
        });
        if (!response.ok || abort.signal.aborted) return;
        const data: Snapshot = await response.json();
        if (!abort.signal.aborted) setSnapshot(data);
      } catch {
        // Ignore transient polling failures; live WebSocket reports status.
      }
    }

    function connect() {
      if (abort.signal.aborted) return;
      const url = new URL(`${api}/ws`, window.location.origin);
      url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(url);

      socket.onmessage = ({ data }) => {
        if (abort.signal.aborted) return;
        let event: {
          type: string;
          device_id?: string;
          payload?: unknown;
          mqtt_connected?: boolean;
        };
        try {
          event = JSON.parse(data);
        } catch {
          return;
        }
        if (event.type === "ready") {
          attempt = 0;
          setConnection("Live");
          void syncSnapshot();
          return;
        }
        if (event.type === "heartbeat") {
          setSnapshot((prev) =>
            prev ? { ...prev, mqtt_connected: !!event.mqtt_connected } : prev,
          );
          return;
        }
        if (event.type === "device_updated" || event.type === "access_removed") {
          void syncSnapshot();
        }
        const entry: CommLog = {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          at: new Date().toLocaleTimeString(),
          kind: event.type,
          deviceId: event.device_id ?? "system",
          payload:
            typeof event.payload === "string"
              ? event.payload
              : JSON.stringify(event.payload ?? {}),
        };
        setLogs((prev) => [entry, ...prev].slice(0, 30));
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

    void syncSnapshot();
    connect();
    const poll = setInterval(() => {
      void syncSnapshot();
    }, 10000);
    return () => {
      abort.abort();
      clearInterval(poll);
      clearTimeout(retry);
      socket?.close();
    };
  }, []);

  const sketch = useMemo(
    () =>
      buildEsp32Sketch({
        wifiSsid,
        wifiPassword,
        mqttHost,
        mqttPort: Number(mqttPort),
        mqttUsername,
        mqttPassword,
        topicPrefix,
        deviceId,
      }),
    [
      wifiSsid,
      wifiPassword,
      mqttHost,
      mqttPort,
      mqttUsername,
      mqttPassword,
      topicPrefix,
      deviceId,
    ],
  );

  const matchingDevice = snapshot?.devices.find(
    (item) => item.id === (deviceId.trim() || "esp32-device-1"),
  );

  async function copySketch() {
    await navigator.clipboard.writeText(sketch);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  function downloadSketch() {
    const url = URL.createObjectURL(
      new Blob([sketch], { type: "text/plain;charset=utf-8" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "esp32.ino";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const cleanPrefix = topicPrefix.trim() || "symbiot";
  const cleanId = deviceId.trim() || "esp32-device-1";
  const declaredChannelCount = matchingDevice?.capabilities
    ? Object.keys(matchingDevice.capabilities.channels).length
    : 0;

  return (
    <main className="workspace">
      <header className="topbar">
        <div className="brand">
          <Link href="/" className="wordmark">
            symbiot.
          </Link>
          <nav className="nav-links" aria-label="Primary">
            <Link href="/" className="nav-link">
              Workspace
            </Link>
            <Link href="/esp32/" className="nav-link nav-link-active">
              ESP32 Code &amp; Comms
            </Link>
          </nav>
        </div>
        <div className="status-strip">
          <span
            className={
              connection === "Live" ? "pill pill-online" : "pill pill-waiting"
            }
          >
            Stream: {connection}
          </span>
          <span
            className={
              snapshot?.mqtt_connected ? "pill pill-online" : "pill pill-offline"
            }
          >
            MQTT: {snapshot?.mqtt_connected ? "Connected" : "Connecting"}
          </span>
        </div>
      </header>

      <div className="hero-intro">
        <h1>ESP32 Code Generator &amp; Live Comms</h1>
        <p>
          Universal firmware generator that touches <strong>zero GPIO pins</strong>{" "}
          by default. Just power your ESP32, enter your Wi-Fi and MQTT inputs
          below, paste into Arduino IDE, and watch it communicate live—add your
          own board-specific pins or sensors inside the hooks only when needed.
        </p>
      </div>

      <section className="card">
        <div className="card-head">
          <div>
            <h2>1. Enter Wi-Fi &amp; MQTT Inputs</h2>
            <p className="muted">
              Wi-Fi credentials stay strictly inside your browser to build the
              sketch—nothing is sent to the server. Leave MQTT Username and
              Password blank for <code>broker.hivemq.com</code>.
            </p>
          </div>
        </div>

        <div className="projects-grid">
          <label className="field">
            Wi-Fi Name (SSID)
            <input
              placeholder="Your 2.4 GHz Wi-Fi name"
              value={wifiSsid}
              onChange={(event) => setWifiSsid(event.target.value)}
            />
          </label>
          <label className="field">
            Wi-Fi Password
            <div className="actions" style={{ flexWrap: "nowrap" }}>
              <input
                type={showWifiPass ? "text" : "password"}
                placeholder="Your Wi-Fi password"
                value={wifiPassword}
                onChange={(event) => setWifiPassword(event.target.value)}
              />
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setShowWifiPass((prev) => !prev)}
              >
                {showWifiPass ? "Hide" : "Show"}
              </button>
            </div>
          </label>
          <label className="field">
            MQTT Username (optional)
            <input
              placeholder="Blank for broker.hivemq.com"
              value={mqttUsername}
              onChange={(event) => setMqttUsername(event.target.value)}
            />
          </label>
          <label className="field">
            MQTT Password (optional)
            <div className="actions" style={{ flexWrap: "nowrap" }}>
              <input
                type={showMqttPass ? "text" : "password"}
                placeholder="Blank for broker.hivemq.com"
                value={mqttPassword}
                onChange={(event) => setMqttPassword(event.target.value)}
              />
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setShowMqttPass((prev) => !prev)}
              >
                {showMqttPass ? "Hide" : "Show"}
              </button>
            </div>
          </label>
          <label className="field">
            Device ID
            <input
              value={deviceId}
              onChange={(event) => setDeviceId(event.target.value)}
            />
          </label>
          <label className="field">
            MQTT Broker Host
            <input
              value={mqttHost}
              onChange={(event) => setMqttHostOverride(event.target.value)}
            />
          </label>
          <label className="field">
            MQTT Port
            <input
              type="number"
              value={mqttPort}
              onChange={(event) => setMqttPortOverride(event.target.value)}
            />
          </label>
          <label className="field">
            Topic Prefix
            <input
              value={topicPrefix}
              onChange={(event) => setTopicPrefixOverride(event.target.value)}
            />
          </label>
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <div>
            <h2>2. Copy or Download esp32.ino</h2>
            <p className="muted">
              Arduino IDE libraries needed: <code>PubSubClient</code> and{" "}
              <code>ArduinoJson</code> (v7+). Paste all lines below into{" "}
              <code>esp32.ino</code> and upload. Any pins or sensors belong only
              in your own <code>describeProject</code> /{" "}
              <code>applyProjectCommand</code> hooks.
            </p>
          </div>
          <div className="actions">
            <button type="button" onClick={() => void copySketch()}>
              {copied ? "Copied!" : "Copy C++ Code"}
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={downloadSketch}
            >
              Download esp32.ino
            </button>
          </div>
        </div>
        <pre className="code-block">
          <code>{sketch}</code>
        </pre>
      </section>

      <section className="card">
        <div className="card-head">
          <div>
            <h2>3. Check How It Communicates</h2>
            <p className="muted">
              Live MQTT packets received from your ESP32 appear here. Any
              controls you declare in your firmware appear automatically on the{" "}
              <Link href="/">Workspace</Link> page.
            </p>
          </div>
          <div className="actions">
            <span
              className={
                matchingDevice?.status === "online"
                  ? "pill pill-online"
                  : "pill pill-waiting"
              }
            >
              {cleanId}: {matchingDevice?.status ?? "not connected yet"}
            </span>
            {matchingDevice?.capabilities && (
              <span className="pill">
                {matchingDevice.capabilities.board} · {declaredChannelCount}{" "}
                channels
              </span>
            )}
          </div>
        </div>

        <div className="mqtt-meta" style={{ marginBottom: 14 }}>
          <div className="meta-box">
            <span className="meta-label">ESP Publishes Telemetry</span>
            <code>{`${cleanPrefix}/${cleanId}/telemetry`}</code>
          </div>
          <div className="meta-box">
            <span className="meta-label">ESP Subscribes Commands</span>
            <code>{`${cleanPrefix}/${cleanId}/cmd`}</code>
          </div>
          <div className="meta-box">
            <span className="meta-label">ESP Publishes Status</span>
            <code>{`${cleanPrefix}/${cleanId}/status`}</code>
          </div>
        </div>

        {logs.length === 0 ? (
          <p className="muted">
            Listening on WebSocket stream… Power on your ESP32 to see{" "}
            <code>status</code>, <code>capabilities</code>,{" "}
            <code>telemetry</code>, and <code>command</code> packets appear here
            in real time.
          </p>
        ) : (
          <ul className="log-list">
            {logs.map((entry) => (
              <li className="log-entry" key={entry.id}>
                <div className="log-meta">
                  <span>
                    <strong>{entry.kind}</strong> · <code>{entry.deviceId}</code>
                  </span>
                  <span className="muted">{entry.at}</span>
                </div>
                <code>{entry.payload}</code>
              </li>
            ))}
          </ul>
        )}
      </section>

      <footer className="footer-note">
        SYMBIOT · Universal Hardware-Agnostic ESP32 Sketch Generator
      </footer>
    </main>
  );
}
