
/*
  AI-Powered Intelligent Public Lighting System
  ESP32 - Edge Device Simulation (Wokwi)

  Features:
  1. LDR and PIR sensor readings
  2. Moving average filtering
  3. Hysteresis-based day/night detection
  4. Automatic brightness control
  5. Lamp failure simulation
  6. Abnormal power consumption simulation
  7. LDR and PIR sensor failure simulation
*/

//library import 
#include <ArduinoJson.h>
#include <WiFi.h>
#include <PubSubClient.h>
#include <esp_system.h>
#include <mbedtls/md.h>   // HMAC-SHA256 message signing

unsigned long sequenceNumber = 0;

uint32_t bootId;
// ==========================================
// 1. PIN CONFIGURATION
// ==========================================

#define LDR_PIN 34
#define PIR_PIN 27
#define LED_PIN 18

// WiFi configuration
const char* WIFI_SSID = "Wokwi-GUEST";
const char* WIFI_PASSWORD = "";

// MQTT broker configuration
const char* MQTT_SERVER = "broker.emqx.io";
// Transport security. Wokwi's simulator is the reason TLS defaults to OFF here:
// set USE_TLS to 1 on real hardware (or if your Wokwi setup supports it) and paste the CA certificate.
#define USE_TLS 0
#if USE_TLS
const int MQTT_PORT = 8883;
#else
const int MQTT_PORT = 1883;   // UNENCRYPTED: simulator / development only
#endif

// Device credentials. NEVER commit real values: fill them locally from
//   python scripts/security_setup.py device-key lamp-01     -> DEVICE_KEY_HEX
//   MQTT_LAMP01_PASSWORD in your .env                         -> MQTT_PASSWORD
// (MQTT credentials are only enforced by a private broker; the public EMQX broker ignores them.)
const char* MQTT_USERNAME = "";
const char* MQTT_PASSWORD = "";
const char* DEVICE_KEY_HEX = "REPLACE_WITH_DEVICE_KEY_HEX";   // 64 hex chars = 32-byte HMAC key

// Unique client identifier
const char* MQTT_CLIENT_ID = "lamp-01-wokwi-a7f3";

#if USE_TLS
#include <WiFiClientSecure.h>
WiFiClientSecure espClient;
const char* CA_CERT = R"EOF(
-----BEGIN CERTIFICATE-----
PASTE_CA_CERTIFICATE_HERE
-----END CERTIFICATE-----
)EOF";
#else
WiFiClient espClient;
#endif
PubSubClient mqttClient(espClient);

//MQTT Topic
const char* MQTT_TOPIC =
  "lighting/v1/constantine-lab-7f3a/lamp-01/telemetry";
// ==========================================
// 2. LIGHTING CONFIGURATION
// ==========================================

const int DARK_THRESHOLD = 2200;
const int BRIGHT_THRESHOLD = 1800;

const int IDLE_BRIGHTNESS = 30;
const int ACTIVE_BRIGHTNESS = 100;

const int NUM_SAMPLES = 5;

// ==========================================
// 3. ENVIRONMENT STATE
// ==========================================

bool isDark = false;

// ==========================================
// 4. FAULT SIMULATION SWITCHES
// ==========================================

// Lamp failure
bool lampFailure = false;

// Abnormal power consumption
bool abnormalPower = false;

// LDR failure
bool ldrFailure = false;

// PIR failures
bool pirStuckHigh = false;
bool pirStuckLow = false;

// ==========================================
// 5. LAMP MODEL
// ==========================================

const float RATED_POWER_W = 50.0;

// ==========================================
// 6. SENSOR FAULT CONFIGURATION
// ==========================================

const int LDR_STUCK_VALUE = 2500;

// ==========================================
// 7. FILTERED LDR READING
// ==========================================

int readFilteredLight() {

  long total = 0;

  for (int i = 0; i < NUM_SAMPLES; i++) {

    int reading = analogRead(LDR_PIN);

    // Simulate LDR stuck at a constant value
    if (ldrFailure) {
      reading = LDR_STUCK_VALUE;
    }

    total += reading;

    delay(10);
  }

  return total / NUM_SAMPLES;
}
void connectWiFi() {
  Serial.print("Connecting to WiFi");

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD, 6);

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println("\nWiFi connected!");
  Serial.print("IP address: ");
  Serial.println(WiFi.localIP());
}

void connectMQTT() {
  Serial.print("Connecting to MQTT broker...");

  bool hasCredentials = strlen(MQTT_USERNAME) > 0;
  bool connected = hasCredentials
    ? mqttClient.connect(MQTT_CLIENT_ID, MQTT_USERNAME, MQTT_PASSWORD)
    : mqttClient.connect(MQTT_CLIENT_ID);

  if (connected) {
    Serial.println("Connected!");
  } else {
    Serial.print("Failed, state = ");
    Serial.println(mqttClient.state());
  }
}

// Appends "sig" = HMAC-SHA256(device key, JSON text) as the last field of the JSON object.
// The gateway recomputes the HMAC over the text before ',"sig":"' (plus the closing brace).
bool signPayload(char* buf, size_t len, size_t capacity) {
  if (len == 0 || buf[len - 1] != '}' || len + 80 > capacity) return false;
  if (strlen(DEVICE_KEY_HEX) != 64) return false;

  uint8_t key[32];
  for (int i = 0; i < 32; i++) {
    char byteStr[3] = { DEVICE_KEY_HEX[2 * i], DEVICE_KEY_HEX[2 * i + 1], 0 };
    key[i] = (uint8_t)strtoul(byteStr, nullptr, 16);
  }

  uint8_t mac[32];
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  mbedtls_md_setup(&ctx, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 1);
  mbedtls_md_hmac_starts(&ctx, key, sizeof(key));
  mbedtls_md_hmac_update(&ctx, (const unsigned char*)buf, len);
  mbedtls_md_hmac_finish(&ctx, mac);
  mbedtls_md_free(&ctx);

  char hex[65];
  for (int i = 0; i < 32; i++) sprintf(hex + 2 * i, "%02x", mac[i]);

  int n = snprintf(buf + len - 1, capacity - (len - 1), ",\"sig\":\"%s\"}", hex);
  return n > 0;
}

void publishTelemetry(JsonDocument& doc) {
  if (!mqttClient.connected()) {
    Serial.println("MQTT disconnected!");
    return;
  }

  char payload[640];

  size_t length = serializeJson(doc, payload, sizeof(payload));

  if (!signPayload(payload, length, sizeof(payload))) {
    Serial.println("Could not sign payload (check DEVICE_KEY_HEX). Message dropped.");
    return;
  }
  length = strlen(payload);

  Serial.print("JSON size: ");
  Serial.println(length);

  bool success = mqttClient.publish(
    MQTT_TOPIC,
    payload
  );

  if (success) {
    Serial.println("MQTT message published!");
  } else {
    Serial.print("MQTT publishing failed. State: ");
    Serial.println(mqttClient.state());
  }
}
// ==========================================
// 8. SETUP
// ==========================================

void setup() {

  Serial.begin(115200);

  bootId = esp_random();

  Serial.print("Device boot ID: ");
  Serial.println(bootId);
  connectWiFi();

#if USE_TLS
  espClient.setCACert(CA_CERT);   // verifies the broker certificate
#endif
  mqttClient.setServer(MQTT_SERVER, MQTT_PORT);
  mqttClient.setBufferSize(640);

  connectMQTT();
  pinMode(LDR_PIN, INPUT);
  pinMode(PIR_PIN, INPUT);
  pinMode(LED_PIN, OUTPUT);

  analogReadResolution(12);
  analogWriteResolution(LED_PIN, 8);

  // Check invalid fault configuration
  if (pirStuckHigh && pirStuckLow) {
    Serial.println("ERROR: Conflicting PIR faults!");
  }
}

// ==========================================
// 9. MAIN LOOP
// ==========================================

void loop() {

  if (!mqttClient.connected()) {
  connectMQTT();
}

  mqttClient.loop();
  // ----------------------------------------
  // A. READ SENSORS
  // ----------------------------------------

  int lightValue = readFilteredLight();

  int motionValue = digitalRead(PIR_PIN);

  // Simulate PIR sensor failures
  if (pirStuckHigh) {
    motionValue = HIGH;
  }
  else if (pirStuckLow) {
    motionValue = LOW;
  }

  bool motionDetected = (motionValue == HIGH);

  // ----------------------------------------
  // B. DAY / NIGHT DETECTION
  // ----------------------------------------

  if (!isDark && lightValue > DARK_THRESHOLD) {
    isDark = true;
  }
  else if (isDark && lightValue < BRIGHT_THRESHOLD) {
    isDark = false;
  }

  // ----------------------------------------
  // C. LIGHTING CONTROLLER
  // ----------------------------------------

  int requestedBrightness = 0;

  if (!isDark) {
    requestedBrightness = 0;
  }
  else if (motionDetected) {
    requestedBrightness = ACTIVE_BRIGHTNESS;
  }
  else {
    requestedBrightness = IDLE_BRIGHTNESS;
  }

  // ----------------------------------------
  // D. LAMP FAILURE SIMULATION
  // ----------------------------------------

  int actualBrightness = requestedBrightness;

  if (lampFailure) {
    actualBrightness = 0;
  }

  // ----------------------------------------
  // E. POWER CONSUMPTION MODEL
  // ----------------------------------------

  float expectedPower =
      RATED_POWER_W * requestedBrightness / 100.0;

  float actualPower =
      RATED_POWER_W * actualBrightness / 100.0;

  // Simulate excessive power consumption
  if (abnormalPower) {
    actualPower *= 1.5;
  }

  // ----------------------------------------
  // F. APPLY LED BRIGHTNESS
  // ----------------------------------------

  int pwmValue = map(
      actualBrightness,
      0,
      100,
      0,
      255
  );

  analogWrite(LED_PIN, pwmValue);

  // ----------------------------------------
  // ==========================================
// G. JSON TELEMETRY
// ==========================================

  JsonDocument doc;

  
  // Device identification
  doc["device_id"] = "lamp-01";
  doc["boot_id"] = bootId;
  // Message tracking
  doc["sequence"] = ++sequenceNumber;

  // Time since ESP32 started
  doc["timestamp_ms"] = millis();

  // Sensor readings
  doc["light_adc"] = lightValue;
  doc["environment"] = isDark ? "DARK" : "BRIGHT";
  doc["motion"] = motionDetected;

  // Lighting information
  doc["requested_brightness_pct"] = requestedBrightness;
  doc["actual_brightness_pct"] = actualBrightness;

  // Power information
  doc["expected_power_w"] = expectedPower;
  doc["actual_power_w"] = actualPower;

  // Fault information
  doc["faults"]["lamp"] = lampFailure;
  doc["faults"]["abnormal_power"] = abnormalPower;
  doc["faults"]["ldr"] = ldrFailure;
  doc["faults"]["pir_stuck_high"] = pirStuckHigh;
  doc["faults"]["pir_stuck_low"] = pirStuckLow;

  serializeJson(doc, Serial);
  Serial.println();

  publishTelemetry(doc);
  delay(500);
}
