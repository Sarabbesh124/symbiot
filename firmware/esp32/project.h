#pragma once

// GridMend project hooks for the existing SYMBIOT esp32.ino.
// MQTT transport and command envelope remain in esp32.ino. This file reads
// telemetry and permits local serial control of the fan and pump relays.
// Fan INA226: TCA9548A channel 0, INA226 address 0x40, 0.1 ohm shunt.
// Fan relay: GPIO33 (active LOW). Fan adapter ID: GPIO34.
// I2C: SDA GPIO21, SCL GPIO22.

#include <Arduino.h>
#include <WiFi.h>
#include <Wire.h>
#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <string.h>

extern PubSubClient mqtt;
void handlePumpCommand(bool on);
void printPumpStatus();
void handleLedCommand(bool on);
void printLedStatus();
void printMainStatus();

namespace GridMendPort1Telemetry {
constexpr uint8_t TCA_ADDR = 0x70;
constexpr uint8_t INA_ADDR = 0x40;
constexpr uint8_t TCA_CHANNEL = 0;
constexpr uint8_t FAN_RELAY_GPIO = 33;
constexpr uint8_t FAN_ID_GPIO = 34;
constexpr float SHUNT_OHMS = 0.1f;
constexpr float FAN_ID_MIN_V = 0.20f;
constexpr float FAN_ID_MAX_V = 0.50f;

bool sensorReady = false;
bool fanRelayOn = false;
float voltageV = 0.0f;
float currentMa = 0.0f;
float powerW = 0.0f;
String serialLine;

bool selectMuxChannel() {
  Wire.beginTransmission(TCA_ADDR);
  Wire.write(static_cast<uint8_t>(1U << TCA_CHANNEL));
  return Wire.endTransmission() == 0;
}

bool writeRegister(uint8_t reg, uint16_t value) {
  Wire.beginTransmission(INA_ADDR);
  Wire.write(reg);
  Wire.write(static_cast<uint8_t>(value >> 8));
  Wire.write(static_cast<uint8_t>(value & 0xff));
  return Wire.endTransmission() == 0;
}

bool readRegister(uint8_t reg, uint16_t &value) {
  Wire.beginTransmission(INA_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(static_cast<uint8_t>(INA_ADDR), static_cast<uint8_t>(2)) != 2) return false;
  value = (static_cast<uint16_t>(Wire.read()) << 8) | static_cast<uint16_t>(Wire.read());
  return true;
}

bool sampleIna226() {
  uint16_t busRaw = 0;
  uint16_t shuntRaw = 0;
  if (!selectMuxChannel() || !readRegister(0x02, busRaw) || !readRegister(0x01, shuntRaw)) return false;

  voltageV = static_cast<float>(busRaw) * 0.00125f;
  const float shuntV = static_cast<float>(static_cast<int16_t>(shuntRaw)) * 0.0000025f;
  currentMa = (shuntV / SHUNT_OHMS) * 1000.0f;
  powerW = voltageV * currentMa / 1000.0f;
  return true;
}

float readFanIdVoltage() {
  uint32_t samples[15];
  for (uint8_t i = 0; i < 15; ++i) samples[i] = analogReadMilliVolts(FAN_ID_GPIO);
  for (uint8_t i = 0; i < 14; ++i) {
    for (uint8_t j = i + 1; j < 15; ++j) {
      if (samples[j] < samples[i]) {
        const uint32_t tmp = samples[i]; samples[i] = samples[j]; samples[j] = tmp;
      }
    }
  }
  return static_cast<float>(samples[7]) / 1000.0f;
}

bool setFan(bool on) {
  if (!on) {
    digitalWrite(FAN_RELAY_GPIO, HIGH);
    fanRelayOn = false;
    return true;
  }

  // Do not energize the relay unless the INA226 is responding and the adapter
  // ID matches the previously measured fan range (~0.334 V).
  const float idVoltage = readFanIdVoltage();
  if (!sensorReady || !sampleIna226() || idVoltage < FAN_ID_MIN_V || idVoltage > FAN_ID_MAX_V) {
    digitalWrite(FAN_RELAY_GPIO, HIGH);
    fanRelayOn = false;
    Serial.printf("Fan ON rejected: INA ready=%s, fan ID=%.3f V (expected %.2f-%.2f V)\n",
                  sensorReady ? "yes" : "no", idVoltage, FAN_ID_MIN_V, FAN_ID_MAX_V);
    return false;
  }

  digitalWrite(FAN_RELAY_GPIO, LOW);  // Relay board is active LOW.
  fanRelayOn = true;
  return true;
}

void handleSerialLine(String line) {
  line.trim();
  line.toUpperCase();
  if (line == "FAN ON") {
    Serial.println(setFan(true) ? "Fan relay ON" : "Fan relay stayed OFF");
  } else if (line == "FAN OFF") {
    setFan(false);
    Serial.println("Fan relay OFF");
  } else if (line == "PUMP ON") {
    handlePumpCommand(true);
  } else if (line == "PUMP OFF") {
    handlePumpCommand(false);
  } else if (line == "LED ON") {
    handleLedCommand(true);
  } else if (line == "LED OFF") {
    handleLedCommand(false);
  } else if (line == "STATUS") {
    const bool sensorOk = sensorReady && sampleIna226();
    const float idVoltage = readFanIdVoltage();
    Serial.printf("Relay=%s | INA226=%s | ID=%.3f V | V=%.3f V | I=%.1f mA | P=%.3f W\n",
                  fanRelayOn ? "ON" : "OFF", sensorOk ? "OK" : "UNAVAILABLE",
                  idVoltage, voltageV, currentMa, powerW);
    printPumpStatus();
    printLedStatus();
    printMainStatus();
  } else if (!line.isEmpty()) {
    Serial.println("Use FAN ON/OFF, PUMP ON/OFF, LED ON/OFF, or STATUS");
  }
}
}  // namespace GridMendPort1Telemetry

namespace GridMendPort2Telemetry {
constexpr uint8_t TCA_ADDR = 0x70;
constexpr uint8_t INA_ADDR = 0x40;
constexpr uint8_t TCA_CHANNEL = 3;
constexpr float SHUNT_OHMS = 0.1f;
constexpr uint8_t RELAY_GPIO = 27;
constexpr uint8_t ID_GPIO = 35;
// Provisional limits; verify against connected and disconnected hardware readings.
constexpr float ID_MIN_V = 0.85f;
constexpr float ID_MAX_V = 1.35f;
constexpr unsigned long ID_SAMPLE_MS = 50;
constexpr unsigned long ID_DEBOUNCE_MS = 300;
bool relayOn = false;
unsigned long lastCheck = 0;
float idVoltage = 0.0f;
bool idSampled = false;
bool idKnown = false;
bool idDetected = false;
bool idCandidate = false;
unsigned long idCandidateSince = 0;
unsigned long idLastSample = 0;

float readIdVoltage() {
  uint32_t samples[15];
  for (uint8_t i = 0; i < 15; ++i) samples[i] = analogReadMilliVolts(ID_GPIO);
  for (uint8_t i = 0; i < 14; ++i) {
    for (uint8_t j = i + 1; j < 15; ++j) {
      if (samples[j] < samples[i]) {
        const uint32_t tmp = samples[i]; samples[i] = samples[j]; samples[j] = tmp;
      }
    }
  }
  return static_cast<float>(samples[7]) / 1000.0f;
}

bool detected(float voltage) {
  return voltage >= ID_MIN_V && voltage <= ID_MAX_V;
}

void updateId() {
  const unsigned long now = millis();
  if (idSampled && now - idLastSample < ID_SAMPLE_MS) return;
  idVoltage = readIdVoltage(); // Median of 15 ADC samples.
  const bool current = detected(idVoltage);
  if (idSampled && now - idLastSample > ID_SAMPLE_MS * 3) idKnown = false;
  if (!idSampled || current != idCandidate || now - idLastSample > ID_SAMPLE_MS * 3) {
    idCandidate = current;
    idCandidateSince = now;
  }
  idSampled = true;
  idLastSample = now;
  if (now - idCandidateSince >= ID_DEBOUNCE_MS) {
    idKnown = true;
    idDetected = idCandidate;
  }
}

void off() {
  digitalWrite(RELAY_GPIO, HIGH);
  relayOn = false;
}

bool readRegister(uint8_t reg, uint16_t &value) {
  Wire.beginTransmission(INA_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(INA_ADDR, static_cast<uint8_t>(2)) != 2) return false;
  value = (static_cast<uint16_t>(Wire.read()) << 8) | static_cast<uint8_t>(Wire.read());
  return true;
}

bool sample(float &voltage, float &currentMa, float &power) {
  Wire.beginTransmission(TCA_ADDR);
  Wire.write(static_cast<uint8_t>(1U << TCA_CHANNEL));
  if (Wire.endTransmission() != 0) return false;

  uint16_t config, bus, shunt;
  // Require continuous shunt and bus conversions and a completed conversion.
  if (!readRegister(0x00, config) || (config & 0x07) != 0x07 ||
      !readRegister(0x02, bus) || (bus & 0x02) == 0 ||
      !readRegister(0x01, shunt)) return false;
  voltage = static_cast<float>(bus >> 3) * 0.004f;
  currentMa = static_cast<float>(static_cast<int16_t>(shunt)) * 0.01f / SHUNT_OHMS;
  power = voltage * currentMa / 1000.0f;
  return true;
}
}  // namespace GridMendPort2Telemetry

namespace GridMendPort3Telemetry {
constexpr uint8_t TCA_ADDR = 0x70;
constexpr uint8_t INA_ADDR = 0x40;
constexpr uint8_t TCA_CHANNEL = 1;
constexpr uint8_t ID_GPIO = 32;
constexpr uint8_t RELAY_GPIO = 26;
constexpr float SHUNT_OHMS = 0.1f;
constexpr uint16_t INA_CONFIG = 0x4127;
constexpr unsigned long SENSOR_RETRY_MS = 1000;
// Provisional; verify the ADC values with the adapter connected and removed.
constexpr float ID_MIN_V = 1.45f;
constexpr float ID_MAX_V = 1.90f;
constexpr unsigned long ID_SAMPLE_MS = 50;
constexpr unsigned long ID_DEBOUNCE_MS = 300;
float idVoltage = 0.0f;
bool idSampled = false;
bool idKnown = false;
bool idDetected = false;
bool idCandidate = false;
unsigned long idCandidateSince = 0;
unsigned long idLastSample = 0;
bool relayOn = false;
unsigned long lastCheck = 0;
bool sensorConfigured = false;
bool conversionReady = false;
bool sensorAttempted = false;
unsigned long lastSensorAttempt = 0;
const char *sensorStatus = "not initialized";
int lastI2cCode = -1; // -1: Wire did not provide an endTransmission result.
int lastReadCount = -1; // -1: no short read in the latest operation.
bool configValid = false;
uint16_t actualConfig = 0;

void off() {
  digitalWrite(RELAY_GPIO, HIGH);
  relayOn = false;
}

float readIdVoltage() {
  uint32_t samples[15];
  for (uint8_t i = 0; i < 15; ++i) samples[i] = analogReadMilliVolts(ID_GPIO);
  for (uint8_t i = 0; i < 14; ++i) {
    for (uint8_t j = i + 1; j < 15; ++j) {
      if (samples[j] < samples[i]) {
        const uint32_t tmp = samples[i]; samples[i] = samples[j]; samples[j] = tmp;
      }
    }
  }
  return static_cast<float>(samples[7]) / 1000.0f;
}

void updateId() {
  const unsigned long now = millis();
  if (idSampled && now - idLastSample < ID_SAMPLE_MS) return;
  idVoltage = readIdVoltage();
  const bool current = idVoltage >= ID_MIN_V && idVoltage <= ID_MAX_V;
  if (idSampled && now - idLastSample > ID_SAMPLE_MS * 3) idKnown = false;
  if (!idSampled || current != idCandidate || now - idLastSample > ID_SAMPLE_MS * 3) {
    idCandidate = current;
    idCandidateSince = now;
  }
  idSampled = true;
  idLastSample = now;
  if (now - idCandidateSince >= ID_DEBOUNCE_MS) {
    idKnown = true;
    idDetected = idCandidate;
  }
}

bool selectMuxChannel() {
  Wire.beginTransmission(TCA_ADDR);
  Wire.write(static_cast<uint8_t>(1U << TCA_CHANNEL));
  lastI2cCode = Wire.endTransmission();
  if (lastI2cCode != 0) {
    sensorStatus = "TCA channel-selection failure";
    lastReadCount = -1;
    return false;
  }
  return true;
}

bool acknowledgeSensor() {
  if (!selectMuxChannel()) return false;
  Wire.beginTransmission(INA_ADDR);
  lastI2cCode = Wire.endTransmission();
  if (lastI2cCode != 0) {
    sensorStatus = "INA226 address acknowledgment failure";
    lastReadCount = -1;
    return false;
  }
  return true;
}

bool readRegister(uint8_t reg, uint16_t &value, const char *failure) {
  if (!selectMuxChannel()) return false;
  Wire.beginTransmission(INA_ADDR);
  Wire.write(reg);
  lastI2cCode = Wire.endTransmission(false);
  lastReadCount = -1;
  if (lastI2cCode != 0) {
    sensorStatus = lastI2cCode == 2 ? "INA226 address acknowledgment failure" : failure;
    return false;
  }
  const uint8_t count = Wire.requestFrom(INA_ADDR, static_cast<uint8_t>(2));
  if (count != 2) {
    sensorStatus = failure;
    lastI2cCode = -1; // requestFrom supplies a byte count, not an I2C error code.
    lastReadCount = count;
    return false;
  }
  value = (static_cast<uint16_t>(Wire.read()) << 8) | static_cast<uint8_t>(Wire.read());
  if (reg == 0x00) {
    actualConfig = value;
    configValid = true;
  }
  return true;
}

bool writeRegister(uint8_t reg, uint16_t value) {
  if (!selectMuxChannel()) return false;
  Wire.beginTransmission(INA_ADDR);
  Wire.write(reg);
  Wire.write(static_cast<uint8_t>(value >> 8));
  Wire.write(static_cast<uint8_t>(value & 0xff));
  lastI2cCode = Wire.endTransmission();
  lastReadCount = -1;
  if (lastI2cCode != 0) {
    sensorStatus = lastI2cCode == 2 ? "INA226 address acknowledgment failure" : "configuration-register write failure";
    return false;
  }
  return true;
}

bool initializeSensor() {
  if (sensorAttempted && millis() - lastSensorAttempt < SENSOR_RETRY_MS) return false;
  sensorAttempted = true;
  lastSensorAttempt = millis();
  sensorConfigured = false;
  conversionReady = false;
  configValid = false;
  lastReadCount = -1;
  uint16_t manufacturer, die, config;
  if (!acknowledgeSensor() ||
      !readRegister(0xFE, manufacturer, "manufacturer ID read failure") ||
      !readRegister(0xFF, die, "die ID read failure")) {
    return false;
  }
  if (manufacturer != 0x5449 || (die & 0xFFF0) != 0x2260) {
    sensorStatus = "INA226 ID mismatch";
    return false;
  }
  if (!writeRegister(0x00, INA_CONFIG) ||
      !readRegister(0x00, config, "configuration-register read failure")) return false;
  if (config != INA_CONFIG) {
    sensorStatus = "configuration value mismatch";
    return false;
  }
  sensorConfigured = true;
  sensorStatus = "waiting for first conversion";
  return true;
}

bool unavailable() {
  if (relayOn) off();
  return false;
}

bool sample(float &voltage, float &currentMa, float &power) {
  if (!sensorConfigured && !initializeSensor()) return unavailable();
  uint16_t config, bus, shunt;
  configValid = false;
  if (!acknowledgeSensor() || !readRegister(0x00, config, "configuration-register read failure")) {
    sensorConfigured = false;
    conversionReady = false;
    return unavailable();
  }
  if (config != INA_CONFIG) {
    sensorConfigured = false;
    conversionReady = false;
    sensorStatus = "configuration value mismatch";
    return unavailable();
  }
  if (!conversionReady) {
    uint16_t mask;
    if (!readRegister(0x06, mask, "conversion status read failure")) {
      sensorConfigured = false;
      return unavailable();
    }
    if ((mask & 0x0008) == 0) {
      if (millis() - lastSensorAttempt >= SENSOR_RETRY_MS) {
        sensorConfigured = false;
        sensorStatus = "first conversion timed out";
      } else {
        sensorStatus = "waiting for first conversion";
      }
      return unavailable();
    }
    conversionReady = true;
  }
  if (!readRegister(0x02, bus, "bus-voltage read failure") ||
      !readRegister(0x01, shunt, "shunt-voltage read failure")) {
    sensorConfigured = false;
    conversionReady = false;
    return unavailable();
  }
  voltage = static_cast<float>(bus) * 0.00125f;
  currentMa = static_cast<float>(static_cast<int16_t>(shunt)) * 0.0025f / SHUNT_OHMS;
  power = voltage * currentMa / 1000.0f;
  sensorStatus = "ready";
  return true;
}
}  // namespace GridMendPort3Telemetry

namespace GridMendMainTelemetry {
constexpr uint8_t TCA_ADDR = 0x70;
constexpr uint8_t TCA_CHANNEL = 2;
constexpr uint8_t INA_ADDR = 0x40;
constexpr uint16_t INA_CONFIG = 0x399F;
constexpr float SHUNT_OHMS = 0.1f;
constexpr unsigned long RETRY_MS = 1000;
bool configured = false;
bool attempted = false;
unsigned long lastAttempt = 0;
const char *status = "not initialized";

bool selectChannel() {
  Wire.beginTransmission(TCA_ADDR);
  Wire.write(static_cast<uint8_t>(1U << TCA_CHANNEL));
  return Wire.endTransmission() == 0;
}

bool readRegister(uint8_t reg, uint16_t &value) {
  if (!selectChannel()) return false;
  Wire.beginTransmission(INA_ADDR);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(INA_ADDR, static_cast<uint8_t>(2)) != 2) return false;
  value = (static_cast<uint16_t>(Wire.read()) << 8) | static_cast<uint8_t>(Wire.read());
  return true;
}

bool initialize() {
  if (attempted && millis() - lastAttempt < RETRY_MS) return false;
  attempted = true;
  lastAttempt = millis();
  configured = false;
  if (!selectChannel()) {
    status = "mux unavailable";
    return false;
  }
  Wire.beginTransmission(INA_ADDR);
  Wire.write(static_cast<uint8_t>(0x00));
  Wire.write(static_cast<uint8_t>(INA_CONFIG >> 8));
  Wire.write(static_cast<uint8_t>(INA_CONFIG & 0xff));
  if (Wire.endTransmission() != 0) {
    status = "configuration write failed";
    return false;
  }
  uint16_t config;
  if (!readRegister(0x00, config) || config != INA_CONFIG) {
    status = "configuration verification failed";
    return false;
  }
  configured = true;
  status = "waiting for conversion";
  return true;
}

bool sample(float &voltage, float &currentMa, float &power) {
  if (!configured && !initialize()) return false;
  uint16_t config, bus, shunt;
  if (!readRegister(0x00, config) || config != INA_CONFIG || !readRegister(0x02, bus)) {
    configured = false;
    status = "sensor communication or configuration failed";
    return false;
  }
  if ((bus & 0x02) == 0) {
    if (millis() - lastAttempt >= RETRY_MS) {
      configured = false;
      status = "conversion timed out";
    } else status = "waiting for conversion";
    return false;
  }
  if (!readRegister(0x01, shunt)) {
    configured = false;
    status = "shunt read failed";
    return false;
  }
  // The configured INA219 shunt ADC range is +/-320 mV (10 uV per count).
  // At its limit the actual current may be higher; omit it rather than imply a precise value.
  const int16_t signedShunt = static_cast<int16_t>(shunt);
  if (signedShunt >= 32000 || signedShunt <= -32000) {
    status = "shunt measurement at or beyond ADC range";
    return false;
  }
  voltage = static_cast<float>(bus >> 3) * 0.004f;
  currentMa = static_cast<float>(signedShunt) * 0.01f / SHUNT_OHMS;
  power = voltage * currentMa / 1000.0f;
  status = "ready";
  return true;
}
}  // namespace GridMendMainTelemetry

void printMainStatus() {
  float voltage, currentMa, power;
  if (GridMendMainTelemetry::sample(voltage, currentMa, power)) {
    Serial.printf("Main INA219=OK | V=%.3f V | I=%.1f mA | P=%.3f W\n", voltage, currentMa, power);
  } else {
    Serial.printf("Main INA219=UNAVAILABLE (%s)\n", GridMendMainTelemetry::status);
  }
}

void handleLedCommand(bool on) {
  using namespace GridMendPort3Telemetry;
  if (!on) {
    off();
    Serial.println("LED relay OFF");
    return;
  }
  updateId();
  float voltage, currentMa, power;
  if (!idKnown || !idDetected || !idCandidate || millis() - idCandidateSince < ID_DEBOUNCE_MS ||
      idVoltage < ID_MIN_V || idVoltage > ID_MAX_V || WiFi.status() != WL_CONNECTED ||
      !mqtt.connected() || !sample(voltage, currentMa, power)) {
    off();
    Serial.println("LED ON rejected: adapter, sensor, Wi-Fi or MQTT unavailable.");
    return;
  }
  // A slow I2C read must not turn the relay on with an old ID or connection check.
  if (millis() - idLastSample > ID_SAMPLE_MS * 3 ||
      WiFi.status() != WL_CONNECTED || !mqtt.connected()) {
    off();
    Serial.println("LED ON rejected: ID or connectivity check expired.");
    return;
  }
  digitalWrite(RELAY_GPIO, LOW);
  relayOn = true;
  lastCheck = millis();
  Serial.println("LED relay ON (commanded; no physical feedback)");
}

void printLedStatus() {
  using namespace GridMendPort3Telemetry;
  updateId();
  float voltage, currentMa, power;
  const bool sensorOk = sample(voltage, currentMa, power);
  Serial.printf("LED relay=%s | ID=%.3f V | detection=%s | INA226=",
                relayOn ? "ON" : "OFF", idVoltage,
                idKnown ? (idDetected ? "detected" : "not detected") : "checking");
  if (sensorOk) {
    Serial.printf("OK | V=%.3f V | I=%.1f mA | P=%.3f W | I2C code=%d | config=0x%04X\n",
                  voltage, currentMa, power, lastI2cCode, actualConfig);
  } else {
    Serial.printf("UNAVAILABLE (%s; I2C code=", sensorStatus);
    if (lastI2cCode < 0) Serial.print("unavailable");
    else Serial.print(lastI2cCode);
    if (lastReadCount >= 0) Serial.printf("; received=%d/2 bytes", lastReadCount);
    if (configValid) Serial.printf("; config=0x%04X, expected=0x%04X", actualConfig, INA_CONFIG);
    else Serial.print("; config=unavailable");
    Serial.println(")");
  }
}

void handlePumpCommand(bool on) {
  using namespace GridMendPort2Telemetry;
  if (!on) {
    off();
    Serial.println("Pump relay OFF");
    return;
  }
  updateId();
  float voltage, currentMa, power;
  if (!idKnown || !idDetected || !idCandidate || millis() - idCandidateSince < ID_DEBOUNCE_MS ||
      !detected(idVoltage) || WiFi.status() != WL_CONNECTED ||
      !mqtt.connected() || !sample(voltage, currentMa, power)) {
    off();
    Serial.println("Pump ON rejected: adapter, sensor, Wi-Fi or MQTT unavailable.");
    return;
  }
  digitalWrite(RELAY_GPIO, LOW);
  relayOn = true;
  lastCheck = millis();
  Serial.println("Pump relay ON (commanded; no physical feedback)");
}

void printPumpStatus() {
  using namespace GridMendPort2Telemetry;
  updateId();
  float voltage, currentMa, power;
  Serial.printf("Pump relay=%s | ID=%.3f V | detection=%s | INA219=",
                relayOn ? "ON" : "OFF", idVoltage,
                idKnown ? (idDetected ? "detected" : "not detected") : "checking");
  if (sample(voltage, currentMa, power)) {
    Serial.printf("OK | V=%.3f V | I=%.1f mA | P=%.3f W\n", voltage, currentMa, power);
  } else {
    Serial.println("UNAVAILABLE");
  }
}

inline void setupProject() {
  using namespace GridMendPort1Telemetry;
  // Relay 2 is active LOW. Preload OFF before enabling its output driver.
  digitalWrite(GridMendPort3Telemetry::RELAY_GPIO, HIGH);
  pinMode(GridMendPort3Telemetry::RELAY_GPIO, OUTPUT);
  GridMendPort3Telemetry::off();
  // Relay 3 is active LOW. Preload OFF before enabling its output driver.
  digitalWrite(GridMendPort2Telemetry::RELAY_GPIO, HIGH);
  pinMode(GridMendPort2Telemetry::RELAY_GPIO, OUTPUT);
  GridMendPort2Telemetry::off();

  digitalWrite(FAN_RELAY_GPIO, HIGH);
  pinMode(FAN_RELAY_GPIO, OUTPUT);
  digitalWrite(FAN_RELAY_GPIO, HIGH);
  fanRelayOn = false;

  Wire.begin(21, 22);
  Wire.setTimeOut(25);
  analogReadResolution(12);
  analogSetPinAttenuation(FAN_ID_GPIO, ADC_11db);
  analogSetPinAttenuation(GridMendPort2Telemetry::ID_GPIO, ADC_11db);
  analogSetPinAttenuation(GridMendPort3Telemetry::ID_GPIO, ADC_11db);

  // INA226 continuous shunt-and-bus measurement configuration.
  if (selectMuxChannel() && writeRegister(0x00, 0x4127)) {
    uint16_t config = 0;
    sensorReady = readRegister(0x00, config) && config == 0x4127;
  }
  Serial.println(sensorReady ? "Port 1 INA226 ready (TCA channel 0)."
                             : "Port 1 INA226 not detected; telemetry will omit sensor values.");
  GridMendPort3Telemetry::initializeSensor();
  GridMendMainTelemetry::initialize();
  Serial.println("Serial commands: FAN ON/OFF, PUMP ON/OFF, LED ON/OFF, STATUS");
}

inline void loopProject() {
  using namespace GridMendPort1Telemetry;
  GridMendPort2Telemetry::updateId();
  GridMendPort3Telemetry::updateId();
  // Retry initialization in the background, without delaying on a conversion.
  if (!GridMendPort3Telemetry::sensorConfigured) {
    GridMendPort3Telemetry::initializeSensor();
  }
  // Avoid background retry traffic while a pump or LED relay is on.
  if (!GridMendMainTelemetry::configured && !GridMendPort2Telemetry::relayOn && !GridMendPort3Telemetry::relayOn) {
    GridMendMainTelemetry::initialize();
  }
  if (GridMendPort2Telemetry::relayOn) {
    using namespace GridMendPort2Telemetry;
    if (WiFi.status() != WL_CONNECTED || !mqtt.connected()) {
      off();
      Serial.println("Pump stopped: connectivity lost.");
    } else if (!idKnown || !idDetected) {
      off();
      Serial.println("Pump stopped: adapter unavailable or ID sampling interrupted.");
    } else if (millis() - lastCheck >= 250) {
      lastCheck = millis();
      float voltage, currentMa, power;
      if (!sample(voltage, currentMa, power)) {
        off();
        Serial.println("Pump stopped: sensor unavailable.");
      }
    }
  }
  if (GridMendPort3Telemetry::relayOn) {
    using namespace GridMendPort3Telemetry;
    if (WiFi.status() != WL_CONNECTED || !mqtt.connected()) {
      off();
      Serial.println("LED stopped: connectivity lost.");
    } else if (!idKnown || !idDetected) {
      off();
      Serial.println("LED stopped: adapter unavailable or ID sampling interrupted.");
    } else if (millis() - lastCheck >= 250) {
      lastCheck = millis();
      float voltage, currentMa, power;
      if (!sample(voltage, currentMa, power)) {
        off();
        Serial.println("LED stopped: sensor unavailable.");
      }
    }
  }
  while (Serial.available()) {
    const char c = static_cast<char>(Serial.read());
    if (c == '\n') {
      handleSerialLine(serialLine);
      serialLine = "";
    } else if (c != '\r' && serialLine.length() < 40) {
      serialLine += c;
    }
  }
}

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

  JsonObject mainVoltage = channels["main_voltage"].to<JsonObject>();
  mainVoltage["label"] = "Main supply voltage";
  mainVoltage["direction"] = "input";
  mainVoltage["type"] = "number";
  mainVoltage["unit"] = "V";
  JsonObject mainCurrent = channels["main_current"].to<JsonObject>();
  mainCurrent["label"] = "Main supply current";
  mainCurrent["direction"] = "input";
  mainCurrent["type"] = "number";
  mainCurrent["unit"] = "mA";
  JsonObject mainPower = channels["main_power"].to<JsonObject>();
  mainPower["label"] = "Main supply power";
  mainPower["direction"] = "input";
  mainPower["type"] = "number";
  mainPower["unit"] = "W";

  JsonObject voltage = channels["port1_voltage"].to<JsonObject>();
  voltage["label"] = "Port 1 voltage";
  voltage["direction"] = "input";
  voltage["type"] = "number";
  voltage["unit"] = "V";

  JsonObject current = channels["port1_current"].to<JsonObject>();
  current["label"] = "Port 1 current";
  current["direction"] = "input";
  current["type"] = "number";
  current["unit"] = "mA";

  JsonObject power = channels["port1_power"].to<JsonObject>();
  power["label"] = "Port 1 power";
  power["direction"] = "input";
  power["type"] = "number";
  power["unit"] = "W";

  JsonObject pumpVoltage = channels["port2_voltage"].to<JsonObject>();
  pumpVoltage["label"] = "Port 2 voltage";
  pumpVoltage["direction"] = "input";
  pumpVoltage["type"] = "number";
  pumpVoltage["unit"] = "V";

  JsonObject pumpCurrent = channels["port2_current"].to<JsonObject>();
  pumpCurrent["label"] = "Port 2 current";
  pumpCurrent["direction"] = "input";
  pumpCurrent["type"] = "number";
  pumpCurrent["unit"] = "mA";

  JsonObject pumpPower = channels["port2_power"].to<JsonObject>();
  pumpPower["label"] = "Port 2 power";
  pumpPower["direction"] = "input";
  pumpPower["type"] = "number";
  pumpPower["unit"] = "W";

  JsonObject pumpId = channels["port2_id_voltage_v"].to<JsonObject>();
  pumpId["label"] = "Port 2 adapter ID voltage";
  pumpId["direction"] = "input";
  pumpId["type"] = "number";
  pumpId["unit"] = "V";

  JsonObject pumpDetected = channels["port2_pump_detected"].to<JsonObject>();
  pumpDetected["label"] = "Port 2 pump adapter detected";
  pumpDetected["direction"] = "input";
  pumpDetected["type"] = "boolean";

  JsonObject pumpRelay = channels["port2_relay"].to<JsonObject>();
  pumpRelay["label"] = "Pump relay commanded state";
  pumpRelay["direction"] = "input";
  pumpRelay["type"] = "boolean";

  JsonObject ledVoltage = channels["port3_voltage"].to<JsonObject>();
  ledVoltage["label"] = "Port 3 voltage";
  ledVoltage["direction"] = "input";
  ledVoltage["type"] = "number";
  ledVoltage["unit"] = "V";
  JsonObject ledCurrent = channels["port3_current"].to<JsonObject>();
  ledCurrent["label"] = "Port 3 current";
  ledCurrent["direction"] = "input";
  ledCurrent["type"] = "number";
  ledCurrent["unit"] = "mA";
  JsonObject ledPower = channels["port3_power"].to<JsonObject>();
  ledPower["label"] = "Port 3 power";
  ledPower["direction"] = "input";
  ledPower["type"] = "number";
  ledPower["unit"] = "W";
  JsonObject ledId = channels["port3_id_voltage_v"].to<JsonObject>();
  ledId["label"] = "Port 3 adapter ID voltage";
  ledId["direction"] = "input";
  ledId["type"] = "number";
  ledId["unit"] = "V";
  JsonObject ledDetected = channels["port3_led_detected"].to<JsonObject>();
  ledDetected["label"] = "Port 3 LED adapter detected";
  ledDetected["direction"] = "input";
  ledDetected["type"] = "boolean";
  JsonObject ledRelay = channels["port3_relay"].to<JsonObject>();
  ledRelay["label"] = "LED relay commanded state";
  ledRelay["direction"] = "input";
  ledRelay["type"] = "boolean";

  JsonObject idVoltage = channels["port1_id_voltage_v"].to<JsonObject>();
  idVoltage["label"] = "Port 1 adapter ID voltage";
  idVoltage["direction"] = "input";
  idVoltage["type"] = "number";
  idVoltage["unit"] = "V";

  JsonObject fanDetected = channels["port1_fan_detected"].to<JsonObject>();
  fanDetected["label"] = "Port 1 fan adapter detected";
  fanDetected["direction"] = "input";
  fanDetected["type"] = "boolean";

  JsonObject relay = channels["port1_relay"].to<JsonObject>();
  relay["label"] = "Fan relay";
  relay["direction"] = "output";
  relay["type"] = "boolean";
}

inline void readProject(JsonObject data) {
  using namespace GridMendPort1Telemetry;
  data["rssi"] = WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : -127;
  data["uptime_s"] = static_cast<uint32_t>(millis() / 1000UL);

  float mainVoltage, mainCurrentMa, mainPower;
  if (GridMendMainTelemetry::sample(mainVoltage, mainCurrentMa, mainPower)) {
    data["main_voltage"] = mainVoltage;
    data["main_current"] = mainCurrentMa;
    data["main_power"] = mainPower;
  }

  if (sensorReady && sampleIna226()) {
    data["port1_voltage"] = voltageV;
    data["port1_current"] = currentMa;
    data["port1_power"] = powerW;
  }

  float pumpVoltage, pumpCurrentMa, pumpPower;
  if (GridMendPort2Telemetry::sample(pumpVoltage, pumpCurrentMa, pumpPower)) {
    data["port2_voltage"] = pumpVoltage;
    data["port2_current"] = pumpCurrentMa;
    data["port2_power"] = pumpPower;
  }
  GridMendPort2Telemetry::updateId();
  if (GridMendPort2Telemetry::idSampled) data["port2_id_voltage_v"] = GridMendPort2Telemetry::idVoltage;
  if (GridMendPort2Telemetry::idKnown) data["port2_pump_detected"] = GridMendPort2Telemetry::idDetected;
  data["port2_relay"] = GridMendPort2Telemetry::relayOn;

  float ledVoltage, ledCurrentMa, ledPower;
  if (GridMendPort3Telemetry::sample(ledVoltage, ledCurrentMa, ledPower)) {
    data["port3_voltage"] = ledVoltage;
    data["port3_current"] = ledCurrentMa;
    data["port3_power"] = ledPower;
  }
  GridMendPort3Telemetry::updateId();
  if (GridMendPort3Telemetry::idSampled) data["port3_id_voltage_v"] = GridMendPort3Telemetry::idVoltage;
  if (GridMendPort3Telemetry::idKnown) data["port3_led_detected"] = GridMendPort3Telemetry::idDetected;
  data["port3_relay"] = GridMendPort3Telemetry::relayOn;

  const float idVoltage = readFanIdVoltage();
  data["port1_id_voltage_v"] = idVoltage;
  data["port1_fan_detected"] = idVoltage >= FAN_ID_MIN_V && idVoltage <= FAN_ID_MAX_V;
  data["port1_relay"] = fanRelayOn;
}

inline const char *applyProjectCommand(const char *target, JsonVariantConst value) {
  if (strcmp(target, "port1_relay") != 0 || !value.is<bool>()) return "rejected";
  return GridMendPort1Telemetry::setFan(value.as<bool>()) ? "applied" : "rejected";
}

inline void projectDisconnected() {
  GridMendPort3Telemetry::off();
  GridMendPort2Telemetry::off();
  GridMendPort1Telemetry::setFan(false);
}
