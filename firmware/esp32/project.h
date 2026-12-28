#pragma once
#include <Arduino.h>
#include <WiFi.h>
#include <ArduinoJson.h>

// Universal default adapter: touches NO GPIO pins and assumes NO LEDs or sensors.
// Powering the board connects Wi-Fi + Cloud MQTT and reports chip/network telemetry only.
// Add your specific board's sensors, relays, or pins inside these hooks when needed.

inline void setupProject() {}

inline void loopProject() {}

inline void describeProject(JsonObject channels) {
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
}

inline void readProject(JsonObject data) {
  data["rssi"] = WiFi.RSSI();
  data["uptime_s"] = static_cast<long>(millis() / 1000UL);
}

inline const char *applyProjectCommand(const char *target, JsonVariantConst value) {
  (void)target;
  (void)value;
  return "rejected";
}

inline void projectDisconnected() {}
