#pragma once

// 1. Set your Wi-Fi network credentials before flashing
#define WIFI_SSID "YOUR_WIFI_NAME"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// 2. Public HiveMQ MQTT broker (plain TCP port 1883 for instant testing)
#define MQTT_HOST "broker.hivemq.com"
#define MQTT_PORT 1883
#define MQTT_USERNAME ""
#define MQTT_PASSWORD ""

// 3. Must match SYMBIOT_MQTT_TOPIC_PREFIX in symbiot/backend/.env
#define MQTT_TOPIC_PREFIX "symbiot-f9f77a03"
#define DEVICE_ID "esp32-device-1"
