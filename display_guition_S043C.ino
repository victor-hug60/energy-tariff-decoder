/*
 * TARIFAVIVO - Guition ESP32-8048S043C (4.3" 800x480 IPS Capacitive)
 * Nationwide Dominican Republic Firmware (7 Utilities: EDEs + Private Tourist Grids)
 * Modes: 100% Standalone Offline ("Solo Pantalla") OR Cloud Wi-Fi Sync ("Pantalla + App")
 * Features: Automatic Cloud Tariff & Live Dashboard Sync + High-Visibility Perimeter Alerts
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPUpdate.h>

const char* FW_VERSION = "1.0.1";
const char* OTA_BIN_URL = "https://github.com/victor-hug60/energy-tariff-decoder/releases/latest/download/display_guition_S043C_2.ino.bin";
#include <ArduinoJson.h>
#include <Preferences.h>
#include <Arduino_GFX_Library.h>
#include <time.h>

// ==========================================
// 1. HARDWARE PINS (GUITION ESP32-8048S043C)
// ==========================================
#define TFT_BL 2
#define BOOT_BTN 0

Arduino_ESP32RGBPanel *rgbpanel = new Arduino_ESP32RGBPanel(
    40 /* DE */, 41 /* VSYNC */, 39 /* HSYNC */, 42 /* PCLK */,
    45 /* R0 */, 48 /* R1 */, 47 /* R2 */, 21 /* R3 */, 14 /* R4 */,
    5 /* G0 */, 6 /* G1 */, 7 /* G2 */, 15 /* G3 */, 16 /* G4 */, 4 /* G5 */,
    8 /* B0 */, 3 /* B1 */, 46 /* B2 */, 9 /* B3 */, 1 /* B4 */,
    0 /* hsync_polarity */, 8 /* hsync_front_porch */, 4 /* hsync_pulse_width */, 8 /* hsync_back_porch */,
    0 /* vsync_polarity */, 8 /* vsync_front_porch */, 4 /* vsync_pulse_width */, 8 /* vsync_back_porch */,
    1 /* pclk_active_neg */, 16000000 /* prefer_speed */
);
Arduino_RGB_Display *gfx = new Arduino_RGB_Display(800, 480, rgbpanel);

// ==========================================
// 2. CLOUD SERVER & WI-FI CONFIG (EDIT HERE)
// ==========================================
const char* SERVER_URL   = "https://tariff-decoder-rd.onrender.com";
const char* DEFAULT_SSID = "YOUR_WIFI_NAME";      // <-- Enter your Wi-Fi name
const char* DEFAULT_PASS = "YOUR_WIFI_PASSWORD";  // <-- Enter your Wi-Fi password

String device_id = "DEV_001";
String wifi_ssid = "";
String wifi_pass = "";

Preferences prefs;

enum UtilityCode {
  UTIL_EDENORTE = 0,
  UTIL_EDESUR   = 1,
  UTIL_EDEESTE  = 2,
  UTIL_CEPM     = 3,
  UTIL_PPEL     = 4,
  UTIL_CEB      = 5,
  UTIL_LUZFUERZA= 6, UTIL_COSTASUR  = 7,
  UTIL_EDP       = 8,
  UTIL_CAPCANA   = 9,
  UTIL_BAVARO    = 10,
  UTIL_AISLADO   = 11
};

struct TariffTable {
  const char* name;
  const char* shortCode;
  bool isFlat;
  float t1;
  float t2;
  float t3;
  float cliff;
  float fixedLow;
  float fixedHigh;
};

TariffTable tariffs[12] = {
  {"Edenorte Dominicana",  "EDENORTE", false,  5.97,  8.51, 13.83, 14.04,  40.33, 126.81},
  {"Edesur Dominicana",    "EDESUR",   false,  5.97,  8.51, 13.83, 14.04,  40.33, 126.81},
  {"Edeeste Dominicana",   "EDEESTE",  false,  5.97,  8.51, 13.83, 14.04,  40.33, 126.81},
  {"CEPM (Punta Cana)",    "CEPM",     true,  22.90, 22.90, 22.90, 22.90, 126.81, 126.81},
  {"PPEL (Puerto Plata)",  "PPEL",     true,  18.50, 18.50, 18.50, 18.50, 126.81, 126.81},
  {"CEB (Bayahibe)",       "CEB",      true,  21.40, 21.40, 21.40, 21.40, 126.81, 126.81},
  {"Luz y Fuerza (LT)",    "LYF",      true,  24.08, 24.08, 24.08, 24.08, 150.00, 150.00},
  {"Costasur (La Romana)", "COSTASUR", true,  21.95, 21.95, 21.95, 21.95, 126.81, 126.81},
  {"EDP (El Progreso)",    "EDP",      true,  19.75, 19.75, 19.75, 19.75, 126.81, 126.81},
  {"Cap Cana Energy",      "CAPCANA",  true,  23.10, 23.10, 23.10, 23.10, 126.81, 126.81},
  {"Bavaro Isolated",      "BAVARO",   true,  22.50, 22.50, 22.50, 22.50, 126.81, 126.81},
  {"Sistemas Aislados",    "AISLADO",  true,  21.00, 21.00, 21.00, 21.00, 126.81, 126.81}
};

unsigned long lastPollMs = 0;
unsigned long lastTariffSyncMs = 0;
unsigned long bootHoldStart = 0;
bool installerMenuOpen = false;

// Colors (RGB565)
#define C_BG        0x0861
#define C_CARD      0x10C3
#define C_BORDER    0x2965
#define C_TEXT      0xFFFF
#define C_MUTED     0x9CD3
#define C_GREEN     0x1649
#define C_YELLOW    0xFD20
#define C_ORANGE    0xFA60
#define C_RED       0xE8E4
#define C_RED_DARK  0x4041

// ==========================================
// 3. DOMINICAN TARIFF CALCULATOR (OFFLINE FALLBACK)
// ==========================================
float calculateDominicanBill(float kwh, int utilIdx) {
  if (utilIdx < 0 || utilIdx >= 12) utilIdx = 0;
  TariffTable t = tariffs[utilIdx];
  float fixed = (kwh > 100.0f) ? t.fixedHigh : t.fixedLow;

  if (kwh <= 0.0f) return fixed;
  if (t.isFlat) return (kwh * t.t1) + fixed;
  if (kwh > 700.0f) return (kwh * t.cliff) + fixed;

  float energyCost = 0.0f;
  if (kwh <= 200.0f) {
    energyCost = kwh * t.t1;
  } else if (kwh <= 300.0f) {
    energyCost = (200.0f * t.t1) + ((kwh - 200.0f) * t.t2);
  } else {
    energyCost = (200.0f * t.t1) + (100.0f * t.t2) + ((kwh - 300.0f) * t.t3);
  }
  return energyCost + fixed;
}

int utilityCodeToIndex(const String& code) {
  String c = code;
  c.toLowerCase();
  if (c == "costasur") return UTIL_COSTASUR;
  if (c == "edp") return UTIL_EDP;
  if (c == "cap cana" || c == "capcana") return UTIL_CAPCANA;
  if (c == "bavaro") return UTIL_BAVARO;
  if (c == "aislado") return UTIL_AISLADO;
  if (c == "edesur") return UTIL_EDESUR;
  if (c == "edeeste") return UTIL_EDEESTE;
  if (c == "cepm") return UTIL_CEPM;
  if (c == "ppel") return UTIL_PPEL;
  if (c == "ceb") return UTIL_CEB;
  if (c == "luzyfuerza" || c == "luz_y_fuerza") return UTIL_LUZFUERZA;
  return UTIL_EDENORTE;
}

// ==========================================
// 4. CLOUD SYNC (TARIFFS + LIVE DASHBOARD)
// ==========================================
void syncTariffsFromCloud() {
  if (WiFi.status() != WL_CONNECTED) return;

  WiFiClientSecure client;
  client.setInsecure();
  HTTPClient http;
  String url = String(SERVER_URL) + "/api/v1/tariffs";
  if (http.begin(client, url)) {
    http.setTimeout(6000);
    int code = http.GET();
    if (code == 200) {
      String payload = http.getString();
      JsonDocument doc;
      if (!deserializeJson(doc, payload)) {
        JsonObject root = doc.as<JsonObject>();
        const char* keys[12] = {
      "edenorte", "edesur", "edeeste", "cepm", "ppel", "ceb",
      "luzyfuerza", "costasur", "edp", "cap cana", "bavaro", "aislado"
    };
    for (int i = 0; i < 12; i++) {
      if (root[keys[i]].is<JsonObject>()) {
        JsonObject u = root[keys[i]];
        if (u["t1"].is<float>()) tariffs[i].t1 = u["t1"].as<float>();
        if (u["t2"].is<float>()) tariffs[i].t2 = u["t2"].as<float>();
        if (u["t3"].is<float>()) tariffs[i].t3 = u["t3"].as<float>();
        if (u["cliff"].is<float>()) tariffs[i].cliff = u["cliff"].as<float>();
        if (u["fixed"].is<float>()) {
          float fx = u["fixed"].as<float>();
          tariffs[i].fixedLow = fx;
          tariffs[i].fixedHigh = (i < 3) ? 126.81f : fx;
        }

        String prefix = "u" + String(i) + "_";
        prefs.putFloat((prefix + "t1").c_str(), tariffs[i].t1);
        prefs.putFloat((prefix + "t2").c_str(), tariffs[i].t2);
        prefs.putFloat((prefix + "t3").c_str(), tariffs[i].t3);
        prefs.putFloat((prefix + "cl").c_str(), tariffs[i].cliff);
        prefs.putFloat((prefix + "fx").c_str(), tariffs[i].fixedLow);
        prefs.putFloat((prefix + "fh").c_str(), tariffs[i].fixedHigh);
      }
    }
        lastSyncLabel = "Tarifas Sync OK";
      }
    }
    http.end();
  }
}

void syncDashboardFromCloud() {
  if (!wifiCloudMode || WiFi.status() != WL_CONNECTED) return;

  WiFiClientSecure client;
  client.setInsecure();
  HTTPClient http;
  String url = String(SERVER_URL) + "/api/v1/dashboard/" + device_id + "?pin=2580";
  if (http.begin(client, url)) {
    http.setTimeout(6000);
    int code = http.GET();
    if (code == 200) {
      String payload = http.getString();
      JsonDocument doc;
      if (!deserializeJson(doc, payload)) {
        if (doc["utility_code"].is<const char*>()) {
          currentUtil = utilityCodeToIndex(doc["utility_code"].as<String>());
        }
        if (doc["reset_day"].is<int>()) billingResetDay = doc["reset_day"].as<int>();
        if (doc["monthly_budget_rd"].is<float>()) monthlyPesoBudget = doc["monthly_budget_rd"].as<float>();
        if (doc["cycle_kwh"].is<float>()) cycleKwh = doc["cycle_kwh"].as<float>();
        if (doc["today_kwh"].is<float>()) todayKwh = doc["today_kwh"].as<float>();
        if (doc["cycle_rd"].is<float>()) cyclePesosCloud = doc["cycle_rd"].as<float>();
        if (doc["today_rd"].is<float>()) todayPesosCloud = doc["today_rd"].as<float>();
        if (doc["active_watts"].is<float>()) activeWatts = doc["active_watts"].as<float>();
        if (doc["voltage"].is<float>()) lineVoltage = doc["voltage"].as<float>();
        if (doc["grid_active"].is<bool>()) gridActive = doc["grid_active"].as<bool>();

        lastSyncLabel = "Nube Conectada";
      }
    } else {
      lastSyncLabel = "HTTP " + String(code);
    }
    http.end();
  }
}

void loadSavedPreferences() {
  prefs.begin("tarifavivo", false);
  currentUtil = prefs.getInt("util", UTIL_EDENORTE);
  wifiCloudMode = prefs.getBool("wifiMode", true);
  billingResetDay = prefs.getInt("resetDay", 15);
  monthlyPesoBudget = prefs.getFloat("budget", 12000.0);
  cycleKwh = prefs.getFloat("cycleKwh", 0.0);
  todayKwh = prefs.getFloat("todayKwh", 0.0);
  wifi_ssid = prefs.getString("ssid", DEFAULT_SSID);
  wifi_pass = prefs.getString("pass", DEFAULT_PASS);
  device_id = prefs.getString("devId", "DEV_001");

  if (wifi_ssid == "" || wifi_ssid == "YOUR_WIFI_NAME") {
    wifi_ssid = DEFAULT_SSID;
    wifi_pass = DEFAULT_PASS;
  }

  for (int i = 0; i < 12; i++) {
    String prefix = "u" + String(i) + "_";
    if (prefs.isKey((prefix + "t1").c_str())) {
      tariffs[i].t1 = prefs.getFloat((prefix + "t1").c_str(), tariffs[i].t1);
      tariffs[i].t2 = prefs.getFloat((prefix + "t2").c_str(), tariffs[i].t2);
      tariffs[i].t3 = prefs.getFloat((prefix + "t3").c_str(), tariffs[i].t3);
      tariffs[i].cliff = prefs.getFloat((prefix + "cl").c_str(), tariffs[i].cliff);
      tariffs[i].fixedLow = prefs.getFloat((prefix + "fx").c_str(), tariffs[i].fixedLow);
      tariffs[i].fixedHigh = prefs.getFloat((prefix + "fh").c_str(), tariffs[i].fixedHigh);
    }
  }
  }
}

void saveStateToFlash() {
  prefs.putInt("util", currentUtil);
  prefs.putBool("wifiMode", wifiCloudMode);
  prefs.putInt("resetDay", billingResetDay);
  prefs.putFloat("budget", monthlyPesoBudget);
  prefs.putFloat("cycleKwh", cycleKwh);
  prefs.putFloat("todayKwh", todayKwh);
}

// ==========================================
// 5. NETWORK SETUP (OFFLINE AP VS CLOUD WIFI)
void runOtaFirmwareUpdate() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[OTA] Sin Wi-Fi, cancelando actualizacion.");
    return;
  }

  Serial.println("[OTA] Buscando actualizacion en GitHub Releases...");
  gfx.fillScreen(0x0000);
  gfx.setTextColor(0xFFFF);
  gfx.setTextSize(2);
  gfx.setCursor(40, 200);
  gfx.println("Actualizando firmware TARIFAVIVO...");
  gfx.setCursor(40, 240);
  gfx.println("No desconecte la pantalla.");

  WiFiClientSecure otaClient;
  otaClient.setInsecure();

  httpUpdate.setFollowRedirects(HTTPC_FORCE_FOLLOW_REDIRECTS);
  httpUpdate.rebootOnUpdate(true);

  t_httpUpdate_return ret = httpUpdate.update(otaClient, OTA_BIN_URL, FW_VERSION);

  switch (ret) {
    case HTTP_UPDATE_FAILED:
      Serial.printf("[OTA] Error (%d): %s\n", httpUpdate.getLastError(), httpUpdate.getLastErrorString().c_str());
      break;
    case HTTP_UPDATE_NO_UPDATES:
      Serial.println("[OTA] Sin cambios disponibles.");
      break;
    case HTTP_UPDATE_OK:
      Serial.println("[OTA] Actualizacion completada, reiniciando...");
      break;
  }
}
void setupNetworking() {
  WiFi.disconnect(true);
  delay(100);
  if (wifiCloudMode && wifi_ssid.length() > 0 && wifi_ssid != "YOUR_WIFI_NAME") {
    WiFi.mode(WIFI_STA);
    WiFi.begin(wifi_ssid.c_str(), wifi_pass.c_str());
    unsigned long startAttempt = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - startAttempt < 10000) {
      delay(250);
    }
