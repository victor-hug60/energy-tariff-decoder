/*
 * TARIFAVIVO - Guition ESP32-8048S043C (4.3" 800x480 IPS Capacitive)
 * Nationwide Dominican Republic Firmware (7 Utilities: EDEs + Private Tourist Grids)
 * Modes: 100% Standalone Offline ("Solo Pantalla") OR Cloud Wi-Fi Sync ("Pantalla + App")
 * Features: Automatic Cloud Tariff Sync on Wi-Fi/Hotspot + High-Visibility Perimeter Alerts
 */

#include <WiFi.h>
#include <HTTPClient.h>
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
// 2. CLOUD SERVER & PERSISTENT STORAGE
// ==========================================
const char* SERVER_URL = "https://tariff-decoder-rd.onrender.com";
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
  UTIL_LUZFUERZA= 6
};

struct TariffTable {
  const char* name;
  const char* shortCode;
  bool isFlat;
  float t1;       // 0-200 kWh or Flat rate
  float t2;       // 201-300 kWh
  float t3;       // 301-700 kWh
  float cliff;    // >700 kWh retroactive rate
  float fixedFee; // Monthly fixed charge (RD$)
};

TariffTable tariffs[7] = {
  {"Edenorte Dominicana",         "EDENORTE",  false, 5.97,  8.51, 13.83, 14.04, 40.33},
  {"Edesur Dominicana",           "EDESUR",    false, 6.05,  8.59, 12.89, 13.09, 40.33},
  {"Edeeste Dominicana",          "EDEESTE",   false, 6.17,  8.71, 13.04, 13.26, 40.33},
  {"CEPM Punta Cana / Bavaro",    "CEPM",      true,  22.90, 22.90, 22.90, 22.90, 150.00},
  {"PPEL Costambar (Pto. Plata)", "PPEL",      true,  28.43, 28.43, 28.43, 28.43, 180.00},
  {"CEB Bayahibe / Dominicus",    "CEB",       true,  22.90, 22.90, 22.90, 22.90, 150.00},
  {"Luz y Fuerza Las Terrenas",   "LUZFUERZA", true,  24.08, 24.08, 24.08, 24.08, 160.00}
};

// Runtime State
int currentUtil = UTIL_EDENORTE;
bool wifiCloudMode = false; // false = Solo Pantalla (Sin Internet), true = Pantalla + App (Con Wi-Fi)
int billingResetDay = 15;
float monthlyPesoBudget = 12000.0; // Used for flat-rate tourist grids

float cycleKwh = 0.0;
float todayKwh = 0.0;
float activeWatts = 0.0;
float lineVoltage = 120.5;
bool gridActive = true;
bool lastTariffSyncOk = false;
String lastSyncLabel = "Offline Local";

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
// 3. DOMINICAN TARIFF CALCULATOR (OFFLINE & ONLINE)
// ==========================================
float calculateDominicanBill(float kwh, int utilIdx) {
  TariffTable t = tariffs[utilIdx];
  if (kwh <= 0.0) return t.fixedFee;
  if (t.isFlat) {
    return (kwh * t.t1) + t.fixedFee;
  }
  // EDEs: >700 kWh retroactive cliff
  if (kwh > 700.0) {
    return (kwh * t.cliff) + t.fixedFee;
  }
  float energyCost = 0.0;
  if (kwh <= 200.0) {
    energyCost = kwh * t.t1;
  } else if (kwh <= 300.0) {
    energyCost = (200.0 * t.t1) + ((kwh - 200.0) * t.t2);
  } else {
    energyCost = (200.0 * t.t1) + (100.0 * t.t2) + ((kwh - 300.0) * t.t3);
  }
  return energyCost + t.fixedFee;
}

// ==========================================
// 4. AUTOMATIC CLOUD TARIFF TABLE SYNC (WIFI / HOTSPOT)
// ==========================================
void syncTariffsFromCloud() {
  if (WiFi.status() != WL_CONNECTED) return;

  HTTPClient http;
  String url = String(SERVER_URL) + "/api/v1/tariffs";
  http.begin(url);
  http.setTimeout(5000);
  int code = http.GET();

  if (code == 200) {
    String payload = http.getString();
    StaticJsonDocument<2048> doc;
    DeserializationError err = deserializeJson(doc, payload);
    if (!err) {
      JsonObject root = doc.as<JsonObject>();
      const char* keys[7] = {"edenorte", "edesur", "edeeste", "cepm", "ppel", "ceb", "luzfuerza"};
      for (int i = 0; i < 7; i++) {
        if (root.containsKey(keys[i])) {
          JsonObject u = root[keys[i]];
          if (u.containsKey("t1")) tariffs[i].t1 = u["t1"].as<float>();
          if (u.containsKey("t2")) tariffs[i].t2 = u["t2"].as<float>();
          if (u.containsKey("t3")) tariffs[i].t3 = u["t3"].as<float>();
          if (u.containsKey("cliff")) tariffs[i].cliff = u["cliff"].as<float>();
          if (u.containsKey("fixed")) tariffs[i].fixedFee = u["fixed"].as<float>();

          // Persist updated rates into non-volatile flash memory
          String prefix = "u" + String(i) + "_";
          prefs.putFloat((prefix + "t1").c_str(), tariffs[i].t1);
          prefs.putFloat((prefix + "t2").c_str(), tariffs[i].t2);
          prefs.putFloat((prefix + "t3").c_str(), tariffs[i].t3);
          prefs.putFloat((prefix + "cl").c_str(), tariffs[i].cliff);
          prefs.putFloat((prefix + "fx").c_str(), tariffs[i].fixedFee);
        }
      }
      lastTariffSyncOk = true;
      lastSyncLabel = "Tarifas Actualizadas";
    }
  }
  http.end();
}

void loadSavedPreferences() {
  prefs.begin("tarifavivo", false);
  currentUtil = prefs.getInt("util", UTIL_EDENORTE);
  wifiCloudMode = prefs.getBool("wifiMode", false);
  billingResetDay = prefs.getInt("resetDay", 15);
  monthlyPesoBudget = prefs.getFloat("budget", 12000.0);
  cycleKwh = prefs.getFloat("cycleKwh", 0.0);
  todayKwh = prefs.getFloat("todayKwh", 0.0);
  wifi_ssid = prefs.getString("ssid", "");
  wifi_pass = prefs.getString("pass", "");
  device_id = prefs.getString("devId", "DEV_001");

  // Load any previously cloud-synced tariff overrides from flash
  for (int i = 0; i < 7; i++) {
    String prefix = "u" + String(i) + "_";
    if (prefs.isKey((prefix + "t1").c_str())) {
      tariffs[i].t1 = prefs.getFloat((prefix + "t1").c_str(), tariffs[i].t1);
      tariffs[i].t2 = prefs.getFloat((prefix + "t2").c_str(), tariffs[i].t2);
      tariffs[i].t3 = prefs.getFloat((prefix + "t3").c_str(), tariffs[i].t3);
      tariffs[i].cliff = prefs.getFloat((prefix + "cl").c_str(), tariffs[i].cliff);
      tariffs[i].fixedFee = prefs.getFloat((prefix + "fx").c_str(), tariffs[i].fixedFee);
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
// ==========================================
void setupNetworking() {
  WiFi.disconnect(true);
  delay(100);
  if (wifiCloudMode && wifi_ssid.length() > 0) {
    WiFi.mode(WIFI_STA);
    WiFi.begin(wifi_ssid.c_str(), wifi_pass.c_str());
    unsigned long startAttempt = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - startAttempt < 8000) {
      delay(250);
    }
    if (WiFi.status() == WL_CONNECTED) {
      syncTariffsFromCloud();
      lastTariffSyncMs = millis();
    } else {
      lastSyncLabel = "Sin Wi-Fi (Local)";
    }
  } else {
    // 100% Standalone Offline Mode: Local AP for breaker-box meter
    WiFi.mode(WIFI_AP);
    WiFi.softAP("TARIFAVIVO-Link", "19782026");
    lastSyncLabel = "Modo Sin Internet";
  }
}

// ==========================================
// 6. HIGH-VISIBILITY UI & PERIMETER ALERTS
// ==========================================
void setBacklightPercent(int pct) {
  int duty = map(constrain(pct, 10, 100), 0, 100, 0, 255);
  analogWrite(TFT_BL, duty);
}

void drawMainScreen() {
  TariffTable t = tariffs[currentUtil];
  float cyclePesos = calculateDominicanBill(cycleKwh, currentUtil);
  float todayPesos = (todayKwh > 0.0) ? (calculateDominicanBill(todayKwh, currentUtil) - t.fixedFee) : 0.0;

  // Determine alert severity
  bool isCliffOrOverBudget = false;
  bool isWarningZone = false;
  float progressPct = 0.0;

  if (t.isFlat) {
    progressPct = (monthlyPesoBudget > 0) ? (cyclePesos / monthlyPesoBudget) * 100.0 : 0.0;
    if (progressPct >= 100.0) isCliffOrOverBudget = true;
    else if (progressPct >= 80.0) isWarningZone = true;
  } else {
    progressPct = (cycleKwh / 700.0) * 100.0;
    if (cycleKwh > 700.0) isCliffOrOverBudget = true;
    else if (cycleKwh >= 550.0) isWarningZone = true;
  }

  // Automatic 100% full brightness wake-up on warning or inverter mode
  uint16_t perimeterColor = C_GREEN;
  if (!gridActive || lineVoltage < 85.0) {
    perimeterColor = C_ORANGE;
    setBacklightPercent(100);
  } else if (isCliffOrOverBudget) {
    perimeterColor = C_RED;
    setBacklightPercent(100);
  } else if (isWarningZone) {
    perimeterColor = C_YELLOW;
    setBacklightPercent(100);
  } else {
    setBacklightPercent(80);
  }

  gfx->fillScreen(C_BG);

  // 6px Full-Screen Glowing Perimeter Frame
  for (int i = 0; i < 6; i++) {
    gfx->drawRect(i, i, 800 - (2 * i), 480 - (2 * i), perimeterColor);
  }

  // Header
  gfx->setTextColor(C_GREEN);
  gfx->setTextSize(3);
  gfx->setCursor(24, 20);
  gfx->print("TARIFAVIVO");

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(220, 25);
  gfx->print(t.name);

  // Grid vs Inverter Pill (Top Right)
  uint16_t pillColor = (gridActive && lineVoltage >= 85.0) ? C_GREEN : C_ORANGE;
  gfx->fillRoundRect(575, 16, 200, 36, 18, pillColor);
  gfx->setTextColor(C_BG);
  gfx->setTextSize(2);
  gfx->setCursor(595, 26);
  gfx->print((gridActive && lineVoltage >= 85.0) ? "RED ACTIVA" : "MODO INVERSOR");

  // Left Card: Today's Usage
  gfx->fillRoundRect(24, 70, 365, 180, 14, C_CARD);
  gfx->drawRoundRect(24, 70, 365, 180, 14, C_BORDER);
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(44, 90);
  gfx->print("CONSUMO DE HOY");

  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(4);
  gfx->setCursor(44, 130);
  gfx->printf("RD$ %.2f", todayPesos);

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(44, 195);
  gfx->printf("%.2f kWh", todayKwh);

  // Right Card: Billing Cycle (Lights up Yellow or Red on Alert)
  uint16_t cycleBg = isCliffOrOverBudget ? C_RED_DARK : C_CARD;
  uint16_t cycleBorder = isCliffOrOverBudget ? C_RED : (isWarningZone ? C_YELLOW : C_BORDER);
  uint16_t cycleText = isCliffOrOverBudget ? C_RED : (isWarningZone ? C_YELLOW : C_TEXT);

  gfx->fillRoundRect(411, 70, 365, 180, 14, cycleBg);
  gfx->drawRoundRect(411, 70, 365, 180, 14, cycleBorder);
  gfx->drawRoundRect(412, 71, 363, 178, 13, cycleBorder);

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(431, 90);
  gfx->print("CICLO DE FACTURACION");

  gfx->setTextColor(cycleText);
  gfx->setTextSize(4);
  gfx->setCursor(431, 130);
  gfx->printf("RD$ %.2f", cyclePesos);

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(431, 195);
  if (t.isFlat) {
    gfx->printf("%.2f kWh (RD$ %.2f/kWh)", cycleKwh, t.t1);
  } else {
    gfx->printf("%.2f kWh total", cycleKwh);
  }

  // Bottom Progress Card (700 kWh Cliff OR Monthly Peso Budget)
  gfx->fillRoundRect(24, 268, 752, 132, 14, C_CARD);
  gfx->drawRoundRect(24, 268, 752, 132, 14, cycleBorder);

  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(2);
  gfx->setCursor(44, 286);
  if (t.isFlat) {
    gfx->printf("PRESUPUESTO MENSUAL (Meta: RD$ %.0f)", monthlyPesoBudget);
  } else {
    gfx->print("ESCALON DE SUBSIDIO (700 kWh)");
  }

  // Status text right-aligned
  gfx->setTextColor(cycleText);
  gfx->setCursor(410, 286);
  if (t.isFlat) {
    float remPesos = monthlyPesoBudget - cyclePesos;
    if (remPesos < 0) gfx->printf("EXCEDIDO POR RD$ %.0f!", fabs(remPesos));
    else gfx->printf("Quedan RD$ %.0f disponibles", remPesos);
  } else {
    float remKwh = 700.0 - cycleKwh;
    if (remKwh < 0) gfx->print("ALERTA: 700 kWh SUPERADO!");
    else gfx->printf("Faltan %.1f kWh al escalon", remKwh);
  }

  // Progress Bar
  int barW = 712;
  int fillW = constrain((int)((progressPct / 100.0) * barW), 0, barW);
  uint16_t barColor = isCliffOrOverBudget ? C_RED : (isWarningZone ? C_YELLOW : C_GREEN);

  gfx->fillRoundRect(44, 322, barW, 28, 8, 0x2104);
  if (fillW > 0) {
    gfx->fillRoundRect(44, 322, fillW, 28, 8, barColor);
  }

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(44, 364);
  gfx->printf("Corte: Dia %d | %s | %.0f W | %.1f V",
              billingResetDay,
              wifiCloudMode ? "Con Wi-Fi + App" : "Solo Pantalla (Sin Internet)",
              activeWatts,
              lineVoltage);

  // Footer
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(1);
  gfx->setCursor(24, 420);
  gfx->printf("Uso informativo. No sustituye medidor oficial ni calibracion INDOCAL. | Estado: %s | Mantener BOOT 3s: Configuracion Instalador",
              lastSyncLabel.c_str());
}

void drawInstallerScreen() {
  gfx->fillScreen(C_BG);
  gfx->drawRect(4, 4, 792, 472, C_YELLOW);

  gfx->setTextColor(C_YELLOW);
  gfx->setTextSize(3);
  gfx->setCursor(30, 25);
  gfx->print("CONFIGURACION DE INSTALADOR (60 SEG)");

  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(2);
  gfx->setCursor(30, 85);
  gfx->printf("1. Distribuidora Activa:  %s", tariffs[currentUtil].name);

  gfx->setCursor(30, 135);
  gfx->printf("2. Modo de Conexion:      %s", wifiCloudMode ? "Pantalla + App (Con Wi-Fi)" : "Solo Pantalla (Sin Internet)");

  gfx->setCursor(30, 185);
  gfx->printf("3. Dia de Corte Mensual:  Dia %d", billingResetDay);

  gfx->setCursor(30, 235);
  gfx->printf("4. Ultima Sync Tarifas:   %s", lastSyncLabel.c_str());

  gfx->fillRoundRect(30, 300, 740, 120, 12, C_CARD);
  gfx->setTextColor(C_GREEN);
  gfx->setCursor(50, 320);
  gfx->print("Instrucciones Rapidas en Sitio:");
  gfx->setTextColor(C_TEXT);
  gfx->setCursor(50, 355);
  gfx->print("- Toque corto BOOT: Cambiar Distribuidora (7 grids RD)");
  gfx->setCursor(50, 385);
  gfx->print("- Mantener BOOT 3s: Guardar y Volver (Sync Tarifas si hay Wi-Fi)");
}

// ==========================================
// 7. SETUP & MAIN LOOP
// ==========================================
void setup() {
  Serial.begin(115200);
  pinMode(TFT_BL, OUTPUT);
  pinMode(BOOT_BTN, INPUT_PULLUP);
  setBacklightPercent(90);

  loadSavedPreferences();

  gfx->begin();
  setupNetworking();
  drawMainScreen();
}

void loop() {
  // Handle BOOT button for on-site installer setup without a computer
  if (digitalRead(BOOT_BTN) == LOW) {
    if (bootHoldStart == 0) bootHoldStart = millis();
    if (millis() - bootHoldStart > 2500) {
      installerMenuOpen = !installerMenuOpen;
      if (!installerMenuOpen) {
        saveStateToFlash();
        setupNetworking(); // Automatically syncs latest tariffs if Wi-Fi/hotspot connected
        drawMainScreen();
      } else {
        drawInstallerScreen();
      }
      bootHoldStart = 0;
      delay(600);
    }
  } else {
    if (bootHoldStart > 0 && (millis() - bootHoldStart < 1500) && installerMenuOpen) {
      // Short press inside installer menu cycles through the 7 Dominican utilities
      currentUtil = (currentUtil + 1) % 7;
      drawInstallerScreen();
      delay(250);
    }
    bootHoldStart = 0;
  }

  // Periodic tariff auto-sync every 6 hours when Wi-Fi / Hotspot is available
  if (!installerMenuOpen && WiFi.status() == WL_CONNECTED && (millis() - lastTariffSyncMs > 21600000UL)) {
    syncTariffsFromCloud();
    lastTariffSyncMs = millis();
    drawMainScreen();
  }

  // Refresh display every 5 seconds
  if (!installerMenuOpen && (millis() - lastPollMs > 5000)) {
    lastPollMs = millis();
    drawMainScreen();
  }
}
