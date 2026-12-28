#include <Arduino.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <time.h>
#include "config.h"
#include "board.h"
#include "project.h"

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
  Serial.printf("[SYMBIOT] Connecting Wi-Fi (%s) -> %s:%d [%s]\n", WIFI_SSID, MQTT_HOST, MQTT_PORT, telemetryTopic.c_str());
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
        Serial.println("[SYMBIOT] Connected to HiveMQ Cloud MQTT.");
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
        Serial.printf("[SYMBIOT] MQTT connect failed (rc=%d), retrying...\n", mqtt.state());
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
