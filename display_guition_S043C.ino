/*
 * TARIFAVIVO - Guition ESP32-8048S043C (4.3" 800x480 IPS Capacitive)
 * Dual-Mode Firmware:
 *   Mode 1: Solo Pantalla (Sin Internet / 100% Offline Standalone DR BTS-1 Engine)
 *   Mode 2: Pantalla + App Movil (Con Wi-Fi + Render Cloud Sync + Offline Fallback)
 *
 * Features:
 * - On-screen touch installer menu (Tap header 5x or hold BOOT 3s)
 * - Built-in Edenorte / Edesur / Edeeste tiered tariff + 700 kWh retroactive cliff math
 * - Non-volatile flash storage (Preferences) + automatic billing reset day
 * - Full-screen 6px glowing perimeter alerts + 100% PWM backlight wake-up
 *
 * Arduino IDE Board Settings:
 * - Board: ESP32S3 Dev Module | Flash: 16MB | PSRAM: OPI PSRAM
 * - Libraries: GFX Library for Arduino, TAMC_GT911, ArduinoJson
 */

#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <DNSServer.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <time.h>
#include <Arduino_GFX_Library.h>
#include <TAMC_GT911.h>

// --- Guition ESP32-8048S043C Pinout ---
#define TFT_BL 2
#define TOUCH_SDA 19
#define TOUCH_SCL 20
#define TOUCH_INT -1
#define TOUCH_RST 38
#define BOOT_BTN 0

Arduino_ESP32RGBPanel *rgbpanel = new Arduino_ESP32RGBPanel(
    40 /* DE */, 41 /* VSYNC */, 39 /* HSYNC */, 42 /* PCLK */,
    45 /* R0 */, 48 /* R1 */, 47 /* R2 */, 21 /* R3 */, 14 /* R4 */,
    5 /* G0 */, 6 /* G1 */, 7 /* G2 */, 15 /* G3 */, 16 /* G4 */, 4 /* G5 */,
    8 /* B0 */, 3 /* B1 */, 46 /* B2 */, 9 /* B3 */, 1 /* B4 */,
    0 /* hsync_polarity */, 8 /* hsync_front_porch */, 4 /* hsync_pulse_width */, 43 /* hsync_back_porch */,
    0 /* vsync_polarity */, 8 /* vsync_front_porch */, 4 /* vsync_pulse_width */, 12 /* vsync_back_porch */,
    1 /* pclk_active_neg */, 16000000 /* prefer_speed */
);
Arduino_RGB_Display *gfx = new Arduino_RGB_Display(800, 480, rgbpanel, 0, true);
TAMC_GT911 ts = TAMC_GT911(TOUCH_SDA, TOUCH_SCL, TOUCH_INT, TOUCH_RST, 800, 480);

// --- Colors (RGB565) ---
#define C_BG        0x0882
#define C_CARD      0x1105
#define C_CARD_RED  0x2841
#define C_BORDER    0x29A8
#define C_WHITE     0xFFFF
#define C_MUTED     0x94B2
#define C_GREEN     0x168A
#define C_YELLOW    0xFEA0
#define C_ORANGE    0xFC60
#define C_RED       0xF986
#define C_BLUE      0x34DF

Preferences prefs;
WebServer webServer(80);
DNSServer dnsServer;

// --- Persistent Settings ---
bool offlineOnlyMode = true;   // true = Solo Pantalla (Sin Internet), false = Con Wi-Fi + App
int utilityIndex = 0;          // 0 = Edenorte, 1 = Edesur, 2 = Edeeste
int resetDay = 15;             // 1..28
int lastResetMonth = 0;
String wifiSsid = "";
String wifiPass = "";
String deviceId = "DEV_001";
String serverUrl = "https://tariff-decoder-rd.onrender.com";

// --- Live Telemetry & Counters ---
float todayKwh = 0.0;
float todayMoney = 1.34;
float cycleKwh = 0.0;
float cycleMoney = 40.33;
float lastWatts = 0.0;
float lineVoltage = 120.5;
bool gridActive = true;
bool cloudOnline = false;

bool setupMenuOpen = false;
bool portalActive = false;
bool brightHigh = true;
int headerTapCount = 0;
unsigned long lastHeaderTap = 0;
unsigned long lastPollMs = 0;
unsigned long lastSimMs = 0;
unsigned long bootHoldStart = 0;

// --- Dominican Republic BTS-1 Official Rate Tables ---
struct UtilityTariff {
  const char* name;
  float fixedLow;
  float fixedHigh;
  float t1Rate;   // 0..200 kWh
  float t2Rate;   // 201..300 kWh
  float t3Rate;   // 301..700 kWh
  float cliffRate; // >700 kWh retroactive flat rate
};

const UtilityTariff DR_TARIFFS[3] = {
  {"Edenorte Dominicana", 40.33, 126.81, 5.97, 8.51, 13.83, 14.04},
  {"Edesur Dominicana",   42.10, 128.59, 6.05, 8.59, 12.89, 13.09},
  {"Edeeste Dominicana",  41.34, 127.83, 6.17, 8.71, 13.04, 13.26}
};

float calculateCyclePesos(float kwh, int uIdx) {
  const UtilityTariff &t = DR_TARIFFS[uIdx];
  float fixed = (kwh <= 100.0) ? t.fixedLow : t.fixedHigh;
  if (kwh > 700.0) {
    return fixed + (kwh * t.cliffRate);
  }
  float cost = fixed;
  float rem = kwh;
  float b1 = min(rem, 200.0f); cost += b1 * t.t1Rate; rem -= b1;
  if (rem > 0) { float b2 = min(rem, 100.0f); cost += b2 * t.t2Rate; rem -= b2; }
  if (rem > 0) { float b3 = min(rem, 400.0f); cost += b3 * t.t3Rate; }
  return cost;
}

void setBacklight(bool full) {
  brightHigh = full;
  ledcWrite(TFT_BL, full ? 255 : 65);
}

void saveLocalState() {
  prefs.putBool("offline", offlineOnlyMode);
  prefs.putInt("util", utilityIndex);
  prefs.putInt("rday", resetDay);
  prefs.putInt("rmon", lastResetMonth);
  prefs.putFloat("tkwh", todayKwh);
  prefs.putFloat("ckwh", cycleKwh);
}

void loadLocalState() {
  prefs.begin("tarifavivo", false);
  offlineOnlyMode = prefs.getBool("offline", true);
  utilityIndex = constrain(prefs.getInt("util", 0), 0, 2);
  resetDay = constrain(prefs.getInt("rday", 15), 1, 28);
  lastResetMonth = prefs.getInt("rmon", 0);
  todayKwh = prefs.getFloat("tkwh", 0.0);
  cycleKwh = prefs.getFloat("ckwh", 0.0);
  wifiSsid = prefs.getString("ssid", "");
  wifiPass = prefs.getString("pass", "");
  deviceId = prefs.getString("devid", "DEV_001");
  cycleMoney = calculateCyclePesos(cycleKwh, utilityIndex);
  todayMoney = (cycleKwh <= 0.01) ? (DR_TARIFFS[utilityIndex].fixedLow / 30.0) : calculateCyclePesos(todayKwh, utilityIndex);
}

void checkOfflineAutoReset() {
  struct tm timeinfo;
  if (getLocalTime(&timeinfo, 10)) {
    int curMonth = timeinfo.tm_mon + 1;
    if (lastResetMonth != 0 && curMonth != lastResetMonth && timeinfo.tm_mday >= resetDay) {
      cycleKwh = 0.0;
      todayKwh = 0.0;
      lastResetMonth = curMonth;
      cycleMoney = DR_TARIFFS[utilityIndex].fixedLow;
      todayMoney = DR_TARIFFS[utilityIndex].fixedLow / 30.0;
      saveLocalState();
    } else if (lastResetMonth == 0) {
      lastResetMonth = curMonth;
      saveLocalState();
    }
  }
}

void drawMainDashboard() {
  if (setupMenuOpen) return;

  bool cliffExceeded = (cycleKwh > 700.0);
  bool cliffWarning = (!cliffExceeded && cycleKwh >= 550.0);
  uint16_t frameColor = C_GREEN;
  if (!gridActive) frameColor = C_ORANGE;
  else if (cliffExceeded) frameColor = C_RED;
  else if (cliffWarning) frameColor = C_YELLOW;

  if (!gridActive || cliffExceeded || cliffWarning) {
    setBacklight(true);
  }

  gfx->fillScreen(C_BG);

  // Glowing 6px Full-Screen Perimeter Border
  for (int i = 0; i < 6; i++) {
    gfx->drawRect(i, i, 800 - (i * 2), 480 - (i * 2), frameColor);
  }

  // Header
  gfx->fillCircle(30, 34, 8, C_GREEN);
  gfx->setTextColor(C_WHITE);
  gfx->setTextSize(3);
  gfx->setCursor(48, 22);
  gfx->print("TARIFAVIVO");

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(250, 26);
  gfx->print(DR_TARIFFS[utilityIndex].name);

  // Mode Badge (SIN INTERNET vs WI-FI)
  gfx->fillRoundRect(500, 16, 118, 34, 8, C_CARD);
  gfx->drawRoundRect(500, 16, 118, 34, 8, offlineOnlyMode ? C_BLUE : C_GREEN);
  gfx->setTextColor(C_WHITE);
  gfx->setTextSize(1);
  gfx->setCursor(514, 29);
  gfx->print(offlineOnlyMode ? "SIN INTERNET" : (cloudOnline ? "NUBE ACTIVA" : "LOCAL WI-FI"));

  // Grid vs Inverter Pill
  uint16_t pillColor = gridActive ? C_GREEN : C_ORANGE;
  gfx->fillRoundRect(626, 16, 154, 34, 8, pillColor);
  gfx->setTextColor(C_BG);
  gfx->setTextSize(2);
  gfx->setCursor(638, 25);
  gfx->print(gridActive ? "RED ACTIVA" : "INVERSOR");

  // Left Card: TODAY
  gfx->fillRoundRect(20, 66, 370, 185, 14, C_CARD);
  gfx->drawRoundRect(20, 66, 370, 185, 14, C_BORDER);
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(38, 84);
  gfx->print("CONSUMO DE HOY");

  gfx->setTextColor(C_WHITE);
  gfx->setTextSize(4);
  gfx->setCursor(38, 126);
  gfx->printf("RD$ %.2f", todayMoney);

  gfx->setTextColor(C_GREEN);
  gfx->setTextSize(2);
  gfx->setCursor(38, 188);
  gfx->printf("%.2f kWh hoy", todayKwh);

  // Right Card: BILLING CYCLE (Highlights Yellow or Red)
  uint16_t cycleBg = cliffExceeded ? C_CARD_RED : C_CARD;
  uint16_t cycleBorder = cliffExceeded ? C_RED : (cliffWarning ? C_YELLOW : C_BORDER);
  uint16_t cycleText = cliffExceeded ? C_RED : (cliffWarning ? C_YELLOW : C_WHITE);

  gfx->fillRoundRect(410, 66, 370, 185, 14, cycleBg);
  gfx->drawRoundRect(410, 66, 370, 185, 14, cycleBorder);
  gfx->drawRoundRect(411, 67, 368, 183, 13, cycleBorder);
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(428, 84);
  gfx->printf("CICLO ACTUAL (Corte dia %d)", resetDay);

  gfx->setTextColor(cycleText);
  gfx->setTextSize(4);
  gfx->setCursor(428, 126);
  gfx->printf("RD$ %.2f", cycleMoney);

  gfx->setTextColor(cycleText);
  gfx->setTextSize(2);
  gfx->setCursor(428, 188);
  gfx->printf("%.2f kWh acumulados", cycleKwh);

  // Bottom Card: 700 kWh Subsidy Cliff & Live Telemetry
  gfx->fillRoundRect(20, 268, 760, 192, 14, C_CARD);
  gfx->drawRoundRect(20, 268, 760, 192, 14, cycleBorder);

  gfx->setTextColor(C_WHITE);
  gfx->setTextSize(2);
  gfx->setCursor(38, 286);
  gfx->print("Escalon de Subsidio (700 kWh)");

  gfx->setTextColor(C_MUTED);
  gfx->setCursor(520, 286);
  gfx->printf("%.0f W  |  %.1f V", lastWatts, lineVoltage);

  // Progress Bar
  int barW = 720;
  float pct = constrain(cycleKwh / 700.0f, 0.0f, 1.0f);
  int fillW = (int)(barW * pct);
  uint16_t barColor = cliffExceeded ? C_RED : (cliffWarning ? C_YELLOW : C_GREEN);

  gfx->fillRoundRect(38, 322, barW, 34, 10, C_BG);
  if (fillW > 8) {
    gfx->fillRoundRect(38, 322, fillW, 34, 10, barColor);
  }

  gfx->setTextSize(2);
  gfx->setCursor(38, 376);
  if (cliffExceeded) {
    gfx->setTextColor(C_RED);
    gfx->print("ALERTA: ESCALON 700 kWh SUPERADO (TARIFA ALTA)");
  } else if (cliffWarning) {
    gfx->setTextColor(C_YELLOW);
    gfx->printf("CUIDADO: Solo faltan %.1f kWh antes del recargo", 700.0 - cycleKwh);
  } else {
    gfx->setTextColor(C_GREEN);
    gfx->printf("Faltan %.1f kWh antes del escalon  |  Toca 5x arriba para Ajustes", 700.0 - cycleKwh);
  }
}

void drawInstallerSetupMenu() {
  setupMenuOpen = true;
  setBacklight(true);
  gfx->fillScreen(C_BG);
  gfx->drawRect(4, 4, 792, 472, C_BLUE);

  gfx->setTextColor(C_WHITE);
  gfx->setTextSize(3);
  gfx->setCursor(28, 22);
  gfx->print("CONFIGURACION DE INSTALADOR");

  // 1. Operation Mode Buttons
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(28, 70);
  gfx->print("1. Modo de Operacion:");

  gfx->fillRoundRect(28, 100, 360, 56, 10, offlineOnlyMode ? C_BLUE : C_CARD);
  gfx->drawRoundRect(28, 100, 360, 56, 10, C_BLUE);
  gfx->setTextColor(C_WHITE);
  gfx->setCursor(48, 120);
  gfx->print("Solo Pantalla (Sin Internet)");

  gfx->fillRoundRect(410, 100, 360, 56, 10, !offlineOnlyMode ? C_GREEN : C_CARD);
  gfx->drawRoundRect(410, 100, 360, 56, 10, C_GREEN);
  gfx->setTextColor(!offlineOnlyMode ? C_BG : C_WHITE);
  gfx->setCursor(430, 120);
  gfx->print("Pantalla + App (Con Wi-Fi)");

  // 2. Utility Selector Buttons
  gfx->setTextColor(C_MUTED);
  gfx->setCursor(28, 174);
  gfx->print("2. Distribuidora Electrica:");

  const char* uLabels[3] = {"Edenorte", "Edesur", "Edeeste"};
  for (int i = 0; i < 3; i++) {
    int bx = 28 + (i * 252);
    bool sel = (utilityIndex == i);
    gfx->fillRoundRect(bx, 204, 236, 54, 10, sel ? C_GREEN : C_CARD);
    gfx->drawRoundRect(bx, 204, 236, 54, 10, C_GREEN);
    gfx->setTextColor(sel ? C_BG : C_WHITE);
    gfx->setCursor(bx + 58, 223);
    gfx->print(uLabels[i]);
  }

  // 3. Reset Day & Reset Cycle
  gfx->setTextColor(C_MUTED);
  gfx->setCursor(28, 276);
  gfx->print("3. Dia de Corte Mensual:");

  gfx->fillRoundRect(28, 306, 80, 54, 10, C_CARD);
  gfx->drawRoundRect(28, 306, 80, 54, 10, C_WHITE);
  gfx->setTextColor(C_WHITE);
  gfx->setCursor(58, 325);
  gfx->print("-");

  gfx->fillRoundRect(120, 306, 140, 54, 10, C_CARD);
  gfx->setCursor(150, 325);
  gfx->printf("Dia %d", resetDay);

  gfx->fillRoundRect(272, 306, 80, 54, 10, C_CARD);
  gfx->drawRoundRect(272, 306, 80, 54, 10, C_WHITE);
  gfx->setCursor(302, 325);
  gfx->print("+");

  // Demo / Reset Cycle Button
  gfx->fillRoundRect(410, 306, 360, 54, 10, C_CARD_RED);
  gfx->drawRoundRect(410, 306, 360, 54, 10, C_RED);
  gfx->setTextColor(C_WHITE);
  gfx->setCursor(455, 325);
  gfx->print("Reiniciar Ciclo a 0 kWh");

  // Save & Exit Button
  gfx->fillRoundRect(28, 392, 742, 62, 12, C_GREEN);
  gfx->setTextColor(C_BG);
  gfx->setTextSize(3);
  gfx->setCursor(250, 412);
  gfx->print("GUARDAR Y SALIR");
}

void startLocalPortal() {
  if (portalActive) return;
  portalActive = true;
  WiFi.mode(WIFI_AP_STA);
  WiFi.softAP("TARIFAVIVO-Link");
  dnsServer.start(53, "*", WiFi.softAPIP());

  // Local meter ingest endpoint (Works 100% offline with zero internet!)
  webServer.on("/meter", HTTP_POST, []() {
    if (webServer.hasArg("plain")) {
      StaticJsonDocument<256> doc;
      if (!deserializeJson(doc, webServer.arg("plain"))) {
        float delta = doc["delta_kwh"] | 0.0f;
        lastWatts = doc["watts"] | lastWatts;
        lineVoltage = doc["voltage"] | lineVoltage;
        gridActive = (lineVoltage >= 85.0);
        if (gridActive && delta > 0) {
          todayKwh += delta;
          cycleKwh += delta;
          cycleMoney = calculateCyclePesos(cycleKwh, utilityIndex);
          todayMoney = calculateCyclePesos(todayKwh, utilityIndex);
          saveLocalState();
        }
        drawMainDashboard();
      }
    }
    webServer.send(200, "application/json", "{"ok":true}");
  });

  webServer.on("/", HTTP_GET, []() {
    String html = "<html><body style='font-family:sans-serif;background:#0a192f;color:#fff;padding:24px;'>"
                  "<h2>TARIFAVIVO - Configuracion Wi-Fi</h2>"
                  "<form method='POST' action='/save'>"
                  "Device ID:<br><input name='devid' value='" + deviceId + "' style='width:100%;padding:10px;margin:8px 0;'><br>"
                  "Wi-Fi Router (Opcional):<br><input name='ssid' value='" + wifiSsid + "' style='width:100%;padding:10px;margin:8px 0;'><br>"
                  "Wi-Fi Password:<br><input name='pass' type='password' style='width:100%;padding:10px;margin:8px 0;'><br>"
                  "<button type='submit' style='background:#00e676;border:0;padding:14px 24px;font-weight:bold;border-radius:8px;'>Guardar</button>"
                  "</form></body></html>";
    webServer.send(200, "text/html", html);
  });

  webServer.on("/save", HTTP_POST, []() {
    deviceId = webServer.arg("devid");
    wifiSsid = webServer.arg("ssid");
    wifiPass = webServer.arg("pass");
    prefs.putString("devid", deviceId);
    prefs.putString("ssid", wifiSsid);
    prefs.putString("pass", wifiPass);
    webServer.send(200, "text/html", "<h3>Guardado! Reiniciando...</h3>");
    delay(1000);
    ESP.restart();
  });

  webServer.begin();
}

void pollCloudIfEnabled() {
  if (offlineOnlyMode || WiFi.status() != WL_CONNECTED) {
    cloudOnline = false;
    return;
  }
  HTTPClient http;
  String url = serverUrl + "/api/v1/display/" + deviceId;
  http.begin(url);
  http.setTimeout(3500);
  int code = http.GET();
  if (code == 200) {
    StaticJsonDocument<768> doc;
    if (!deserializeJson(doc, http.getString())) {
      cloudOnline = true;
      todayMoney = doc["today_money"] | todayMoney;
      todayKwh = doc["today_kwh"] | todayKwh;
      cycleMoney = doc["month_money"] | cycleMoney;
      cycleKwh = doc["month_kwh"] | cycleKwh;
      lastWatts = doc["last_watts"] | lastWatts;
      lineVoltage = doc["voltage"] | lineVoltage;
      gridActive = doc["grid_active"] | true;
      saveLocalState();
    }
  } else {
    cloudOnline = false;
  }
  http.end();
}

void handleTouch() {
  ts.read();
  if (!ts.isTouched) return;
  int x = ts.points[0].x;
  int y = ts.points[0].y;
  delay(220);

  if (setupMenuOpen) {
    if (y >= 100 && y <= 156) {
      offlineOnlyMode = (x < 400);
      drawInstallerSetupMenu();
    } else if (y >= 204 && y <= 258) {
      if (x < 275) utilityIndex = 0;
      else if (x < 525) utilityIndex = 1;
      else utilityIndex = 2;
      cycleMoney = calculateCyclePesos(cycleKwh, utilityIndex);
      drawInstallerSetupMenu();
    } else if (y >= 306 && y <= 360) {
      if (x >= 28 && x <= 108) { resetDay = max(1, resetDay - 1); drawInstallerSetupMenu(); }
      else if (x >= 272 && x <= 352) { resetDay = min(28, resetDay + 1); drawInstallerSetupMenu(); }
      else if (x >= 410) {
        todayKwh = 0.0;
        cycleKwh = 0.0;
        cycleMoney = DR_TARIFFS[utilityIndex].fixedLow;
        todayMoney = DR_TARIFFS[utilityIndex].fixedLow / 30.0;
        saveLocalState();
        drawInstallerSetupMenu();
      }
    } else if (y >= 392) {
      saveLocalState();
      setupMenuOpen = false;
      if (!offlineOnlyMode && wifiSsid.length() > 0) {
        WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
      }
      drawMainDashboard();
    }
    return;
  }

  // Tap top-left header 5 times to open Installer Setup Menu
  if (x < 320 && y < 65) {
    if (millis() - lastHeaderTap < 2500) headerTapCount++;
    else headerTapCount = 1;
    lastHeaderTap = millis();
    if (headerTapCount >= 5) {
      headerTapCount = 0;
      drawInstallerSetupMenu();
      return;
    }
  } else {
    setBacklight(!brightHigh);
  }
}

void setup() {
  pinMode(BOOT_BTN, INPUT_PULLUP);
  ledcAttach(TFT_BL, 1000, 8);
  setBacklight(true);

  loadLocalState();
  gfx->begin();
  ts.begin();

  startLocalPortal();

  if (!offlineOnlyMode && wifiSsid.length() > 0) {
    WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
    configTime(-4 * 3600, 0, "pool.ntp.org");
  }

  drawMainDashboard();
}

void loop() {
  dnsServer.processNextRequest();
  webServer.handleClient();
  handleTouch();

  // Hold BOOT button 3s to open Installer Setup
  if (digitalRead(BOOT_BTN) == LOW) {
    if (bootHoldStart == 0) bootHoldStart = millis();
    else if (millis() - bootHoldStart > 3000 && !setupMenuOpen) {
      bootHoldStart = 0;
      drawInstallerSetupMenu();
    }
  } else {
    bootHoldStart = 0;
  }

  if (millis() - lastPollMs > 5000) {
    lastPollMs = millis();
    checkOfflineAutoReset();
    pollCloudIfEnabled();
    drawMainDashboard();
  }
}
