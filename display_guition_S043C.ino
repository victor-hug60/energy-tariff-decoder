/*
 * TARIFAVIVO - Guition ESP32-8048S043C (4.3" 800x480 IPS Capacitive)
 * Nationwide Dominican Republic Edition (7 Utilities + Offline/Online)
 * Hardware: ESP32-S3 (16MB Flash, 8MB OPI PSRAM), ST7262 RGB, GT911 Touch
 * Boards/Libs: ESP32S3 Dev Module, GFX Library for Arduino, TAMC_GT911, ArduinoJson
 */

#include <WiFi.h>
#include <WebServer.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <Wire.h>
#include <ArduinoJson.h>
#include <Arduino_GFX_Library.h>
#include <TAMC_GT911.h>

// --- GUITION ESP32-8048S043C PINOUT ---
#define TFT_BL 2
#define TOUCH_SDA 19
#define TOUCH_SCL 20
#define TOUCH_INT -1
#define TOUCH_RST 38
#define BOOT_BTN 0

Arduino_ESP32RGBPanel *rgbpanel = new Arduino_ESP32RGBPanel(
  40 /* DE */, 41 /* VSYNC */, 39 /* HSYNC */, 42 /* PCLK */,
  45 /* R0 */, 48 /* R1 */, 47 /* R2 */, 21 /* R3 */, 14 /* R4 */,
  5  /* G0 */, 6  /* G1 */, 7  /* G2 */, 15 /* G3 */, 16 /* G4 */, 4 /* G5 */,
  8  /* B0 */, 3  /* B1 */, 46 /* B2 */, 9  /* B3 */, 1  /* B4 */,
  0 /* hsync_polarity */, 8 /* hsync_front_porch */, 4 /* hsync_pulse_width */, 8 /* hsync_back_porch */,
  0 /* vsync_polarity */, 8 /* vsync_front_porch */, 4 /* vsync_pulse_width */, 8 /* vsync_back_porch */,
  1 /* pclk_active_neg */, 16000000 /* prefer_speed */
);
Arduino_RGB_Display *gfx = new Arduino_RGB_Display(800, 480, rgbpanel, 0, true);
TAMC_GT911 ts = TAMC_GT911(TOUCH_SDA, TOUCH_SCL, TOUCH_INT, TOUCH_RST, 800, 480);

Preferences prefs;
WebServer portalServer(80);

// --- 7 DOMINICAN UTILITIES ---
// 0: Edenorte, 1: Edesur, 2: Edeeste (Tiered + 700kWh Cliff)
// 3: CEPM Punta Cana, 4: PPEL Costambar, 5: CEB Bayahibe, 6: Luz y Fuerza Las Terrenas (Flat Rate)
const char* UTIL_NAMES[] = {
  "Edenorte Dominicana",
  "Edesur Dominicana",
  "Edeeste Dominicana",
  "CEPM Punta Cana / Bavaro",
  "PPEL Costambar (Pto. Plata)",
  "CEB Bayahibe / Dominicus",
  "Luz y Fuerza Las Terrenas"
};
const bool UTIL_IS_FLAT[] = {false, false, false, true, true, true, true};
const float UTIL_FLAT_RATE[] = {0.0, 0.0, 0.0, 22.90, 28.43, 22.90, 24.08};

// --- STATE VARIABLES ---
bool offlineMode = true;
int utilIndex = 0;
int resetDay = 15;
float monthlyBudgetRD = 12000.0;
String wifiSSID = "";
String wifiPass = "";
String deviceId = "DEV_001";
String serverUrl = "https://tariff-decoder-rd.onrender.com";

float todayKwh = 0.0;
float cycleKwh = 0.0;
float activeWatts = 0.0;
float lineVoltage = 120.5;
bool inverterMode = false;

bool setupScreenActive = false;
int headerTapCount = 0;
unsigned long lastTapTime = 0;
unsigned long lastPollTime = 0;
bool dimmed = false;

// --- COLORS ---
#define C_BG      0x0861
#define C_CARD    0x10C3
#define C_BORDER  0x2987
#define C_TEXT    0xFFFF
#define C_MUTED   0x9CD3
#define C_GREEN   0x1E6B
#define C_YELLOW  0xFE40
#define C_ORANGE  0xFC60
#define C_RED     0xF9A6
#define C_RED_BG  0x3000

void setBacklight(int pct) {
  int duty = map(constrain(pct, 10, 100), 0, 100, 0, 255);
  ledcWrite(TFT_BL, duty);
}

// --- DOMINICAN TARIFF ENGINE (OFFLINE & FALLBACK) ---
float computeDominicanBillRD(float kwh, int uIdx) {
  if (kwh <= 0.0) return 40.33;
  if (UTIL_IS_FLAT[uIdx]) {
    return 145.00 + (kwh * UTIL_FLAT_RATE[uIdx]);
  }
  float t1 = 5.97, t2 = 8.51, t3 = 13.83, cliff = 14.04, fixed = 40.33;
  if (uIdx == 1) { t1 = 6.05; t2 = 8.59; t3 = 12.89; cliff = 13.09; fixed = 41.05; }
  if (uIdx == 2) { t1 = 6.17; t2 = 8.71; t3 = 13.04; cliff = 13.26; fixed = 41.88; }

  if (kwh > 700.0) {
    return fixed + (kwh * cliff);
  }
  float energy = 0.0;
  if (kwh <= 200.0) {
    energy = kwh * t1;
  } else if (kwh <= 300.0) {
    energy = (200.0 * t1) + ((kwh - 200.0) * t2);
  } else {
    energy = (200.0 * t1) + (100.0 * t2) + ((kwh - 300.0) * t3);
  }
  return fixed + energy;
}

void drawDashboard() {
  float todayRD = computeDominicanBillRD(todayKwh, utilIndex);
  float cycleRD = computeDominicanBillRD(cycleKwh, utilIndex);
  bool isFlat = UTIL_IS_FLAT[utilIndex];

  // Determine Alert Level: 0=Safe(Green), 1=Warn(Yellow), 2=Alert(Red), 3=Inverter(Orange)
  int alertLevel = 0;
  if (inverterMode || lineVoltage < 85.0) {
    alertLevel = 3;
  } else if (!isFlat) {
    if (cycleKwh > 700.0) alertLevel = 2;
    else if (cycleKwh >= 550.0) alertLevel = 1;
  } else {
    if (cycleRD >= monthlyBudgetRD) alertLevel = 2;
    else if (cycleRD >= monthlyBudgetRD * 0.80) alertLevel = 1;
  }

  uint16_t frameColor = C_GREEN;
  if (alertLevel == 1) frameColor = C_YELLOW;
  if (alertLevel == 2) frameColor = C_RED;
  if (alertLevel == 3) frameColor = C_ORANGE;

  if (alertLevel > 0 && dimmed) {
    dimmed = false;
    setBacklight(100);
  }

  gfx->fillScreen(C_BG);

  // 6px Full-Screen Perimeter Frame
  for (int i = 0; i < 6; i++) {
    gfx->drawRect(i, i, 800 - 2 * i, 480 - 2 * i, frameColor);
  }

  // Header
  gfx->fillCircle(30, 34, 8, C_GREEN);
  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(3);
  gfx->setCursor(48, 22);
  gfx->print("TARIFAVIVO");

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(250, 26);
  gfx->print(UTIL_NAMES[utilIndex]);

  // Status Pill Top Right
  uint16_t pillCol = (alertLevel == 3) ? C_ORANGE : C_GREEN;
  gfx->fillRoundRect(585, 16, 195, 36, 18, pillCol);
  gfx->setTextColor(0x0000);
  gfx->setTextSize(2);
  gfx->setCursor(605, 26);
  gfx->print((alertLevel == 3) ? "MODO INVERSOR" : "RED ACTIVA");

  // Card 1: Today
  gfx->fillRoundRect(20, 72, 370, 175, 14, C_CARD);
  gfx->drawRoundRect(20, 72, 370, 175, 14, C_BORDER);
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(38, 90);
  gfx->print("CONSUMO HOY");
  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(4);
  gfx->setCursor(38, 130);
  gfx->printf("RD$ %.2f", todayRD);
  gfx->setTextColor(C_GREEN);
  gfx->setTextSize(2);
  gfx->setCursor(38, 195);
  gfx->printf("%.2f kWh", todayKwh);

  // Card 2: Billing Cycle
  uint16_t c2Fill = (alertLevel == 2) ? C_RED_BG : C_CARD;
  uint16_t c2Bord = (alertLevel == 2) ? C_RED : ((alertLevel == 1) ? C_YELLOW : C_BORDER);
  uint16_t c2Text = (alertLevel == 2) ? C_RED : ((alertLevel == 1) ? C_YELLOW : C_TEXT);

  gfx->fillRoundRect(410, 72, 370, 175, 14, c2Fill);
  gfx->drawRoundRect(410, 72, 370, 175, 14, c2Bord);
  gfx->drawRoundRect(411, 73, 368, 173, 13, c2Bord);
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(428, 90);
  gfx->print("CICLO ACTUAL");
  gfx->setTextColor(c2Text);
  gfx->setTextSize(4);
  gfx->setCursor(428, 130);
  gfx->printf("RD$ %.2f", cycleRD);
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(428, 195);
  if (isFlat) {
    gfx->printf("%.2f kWh (RD$%.2f/kWh)", cycleKwh, UTIL_FLAT_RATE[utilIndex]);
  } else {
    gfx->printf("%.2f kWh | Corte dia %d", cycleKwh, resetDay);
  }

  // Card 3: Adaptive Progress Bar (700 kWh Cliff OR Peso Budget)
  gfx->fillRoundRect(20, 265, 760, 115, 14, C_CARD);
  gfx->drawRoundRect(20, 265, 760, 115, 14, c2Bord);

  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(2);
  gfx->setCursor(38, 282);
  float pct = 0.0;
  if (!isFlat) {
    gfx->print("Escalon Subsidio 700 kWh");
    pct = constrain((cycleKwh / 700.0) * 100.0, 0.0, 100.0);
    gfx->setTextColor(c2Text);
    gfx->setCursor(430, 282);
    if (cycleKwh > 700.0) {
      gfx->print("¡ALERTA! ESCALON SUPERADO");
    } else {
      gfx->printf("Faltan %.1f kWh", 700.0 - cycleKwh);
    }
  } else {
    gfx->printf("Presupuesto Mensual (RD$ %.0f)", monthlyBudgetRD);
    pct = constrain((cycleRD / monthlyBudgetRD) * 100.0, 0.0, 100.0);
    gfx->setTextColor(c2Text);
    gfx->setCursor(450, 282);
    if (cycleRD >= monthlyBudgetRD) {
      gfx->print("¡PRESUPUESTO SUPERADO!");
    } else {
      gfx->printf("Quedan RD$ %.0f", monthlyBudgetRD - cycleRD);
    }
  }

  // Bar
  gfx->fillRoundRect(38, 318, 724, 26, 12, 0x0841);
  int barW = (int)((724.0 * pct) / 100.0);
  if (barW > 8) {
    uint16_t bCol = (alertLevel == 2) ? C_RED : ((alertLevel == 1) ? C_YELLOW : C_GREEN);
    gfx->fillRoundRect(38, 318, barW, 26, 12, bCol);
  }

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(1);
  gfx->setCursor(38, 356);
  gfx->print(offlineMode ? "MODO: SOLO PANTALLA (SIN INTERNET) | Toque 5x en TARIFAVIVO para configurar" : "MODO: WIFI + NUBE ACTIVA | Toque pantalla para brillo");

  // Bottom Row: Watts, Voltage, Device ID
  gfx->fillRoundRect(20, 395, 240, 65, 12, C_CARD);
  gfx->setTextColor(C_MUTED); gfx->setTextSize(1); gfx->setCursor(35, 406); gfx->print("POTENCIA ACTIVA");
  gfx->setTextColor(C_TEXT);  gfx->setTextSize(3); gfx->setCursor(35, 424); gfx->printf("%.0f W", activeWatts);

  gfx->fillRoundRect(280, 395, 240, 65, 12, C_CARD);
  gfx->setTextColor(C_MUTED); gfx->setTextSize(1); gfx->setCursor(295, 406); gfx->print("VOLTAJE LINEA");
  gfx->setTextColor(C_TEXT);  gfx->setTextSize(3); gfx->setCursor(295, 424); gfx->printf("%.1f V", lineVoltage);

  gfx->fillRoundRect(540, 395, 240, 65, 12, C_CARD);
  gfx->setTextColor(C_MUTED); gfx->setTextSize(1); gfx->setCursor(555, 406); gfx->print("ID UNIDAD");
  gfx->setTextColor(C_GREEN); gfx->setTextSize(2); gfx->setCursor(555, 428); gfx->print(deviceId);
}

void drawSetupMenu() {
  gfx->fillScreen(C_BG);
  gfx->drawRect(4, 4, 792, 472, C_GREEN);
  gfx->setTextColor(C_GREEN);
  gfx->setTextSize(3);
  gfx->setCursor(30, 24);
  gfx->print("CONFIGURACION INSTALADOR");

  // Button 1: Utility Selector
  gfx->fillRoundRect(30, 80, 740, 75, 12, C_CARD);
  gfx->drawRoundRect(30, 80, 740, 75, 12, C_GREEN);
  gfx->setTextColor(C_MUTED); gfx->setTextSize(2); gfx->setCursor(50, 92);
  gfx->print("1. DISTRIBUIDORA (Toque para cambiar):");
  gfx->setTextColor(C_TEXT); gfx->setTextSize(2); gfx->setCursor(50, 122);
  gfx->print(UTIL_NAMES[utilIndex]);

  // Button 2: Offline vs WiFi Mode
  gfx->fillRoundRect(30, 175, 740, 75, 12, C_CARD);
  gfx->drawRoundRect(30, 175, 740, 75, 12, C_GREEN);
  gfx->setTextColor(C_MUTED); gfx->setTextSize(2); gfx->setCursor(50, 187);
  gfx->print("2. MODO CONEXION (Toque para alternar):");
  gfx->setTextColor(C_YELLOW); gfx->setTextSize(2); gfx->setCursor(50, 217);
  gfx->print(offlineMode ? "SOLO PANTALLA (SIN INTERNET)" : "PANTALLA + APP MOVIL (CON WIFI)");

  // Button 3: Reset Day
  gfx->fillRoundRect(30, 270, 740, 75, 12, C_CARD);
  gfx->drawRoundRect(30, 270, 740, 75, 12, C_GREEN);
  gfx->setTextColor(C_MUTED); gfx->setTextSize(2); gfx->setCursor(50, 282);
  gfx->print("3. DIA DE CORTE FACTURA (Toque +1):");
  gfx->setTextColor(C_TEXT); gfx->setTextSize(2); gfx->setCursor(50, 312);
  gfx->printf("Dia %d de cada mes", resetDay);

  // Button 4: Save & Exit
  gfx->fillRoundRect(30, 375, 740, 75, 14, C_GREEN);
  gfx->setTextColor(0x0000); gfx->setTextSize(3); gfx->setCursor(230, 400);
  gfx->print("GUARDAR Y SALIR");
}

void syncFromCloud() {
  if (offlineMode || WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  String url = serverUrl + "/api/v1/status/" + deviceId;
  http.begin(url);
  int code = http.GET();
  if (code == 200) {
    String payload = http.getString();
    StaticJsonDocument<1024> doc;
    if (!deserializeJson(doc, payload)) {
      todayKwh = doc["today_kwh"] | todayKwh;
      cycleKwh = doc["cycle_kwh"] | cycleKwh;
      activeWatts = doc["active_watts"] | activeWatts;
      lineVoltage = doc["voltage"] | lineVoltage;
      inverterMode = doc["inverter_mode"] | false;
      prefs.putFloat("todayKwh", todayKwh);
      prefs.putFloat("cycleKwh", cycleKwh);
    }
  }
  http.end();
}

void setup() {
  Serial.begin(115200);
  pinMode(BOOT_BTN, INPUT_PULLUP);
  ledcAttach(TFT_BL, 5000, 8);
  setBacklight(100);

  prefs.begin("tarifavivo", false);
  offlineMode = prefs.getBool("offlineMode", true);
  utilIndex = prefs.getInt("utilIndex", 0);
  resetDay = prefs.getInt("resetDay", 15);
  todayKwh = prefs.getFloat("todayKwh", 0.0);
  cycleKwh = prefs.getFloat("cycleKwh", 0.0);
  wifiSSID = prefs.getString("wifiSSID", "");
  wifiPass = prefs.getString("wifiPass", "");
  deviceId = prefs.getString("deviceId", "DEV_001");

  gfx->begin();
  ts.begin();
  ts.setRotation(ROTATION_NORMAL);

  if (!offlineMode && wifiSSID.length() > 0) {
    WiFi.begin(wifiSSID.c_str(), wifiPass.c_str());
  } else {
    WiFi.softAP("TARIFAVIVO-Link", "12345678");
  }

  drawDashboard();
}

void loop() {
  ts.read();
  if (ts.isTouched) {
    int x = ts.points[0].x;
    int y = ts.points[0].y;
    delay(220);

    if (setupScreenActive) {
      if (y >= 80 && y <= 155) {
        utilIndex = (utilIndex + 1) % 7;
        drawSetupMenu();
      } else if (y >= 175 && y <= 250) {
        offlineMode = !offlineMode;
        drawSetupMenu();
      } else if (y >= 270 && y <= 345) {
        resetDay = (resetDay % 28) + 1;
        drawSetupMenu();
      } else if (y >= 375 && y <= 450) {
        prefs.putInt("utilIndex", utilIndex);
        prefs.putBool("offlineMode", offlineMode);
        prefs.putInt("resetDay", resetDay);
        setupScreenActive = false;
        drawDashboard();
      }
    } else {
      if (x < 260 && y < 65) {
        if (millis() - lastTapTime < 1500) headerTapCount++;
        else headerTapCount = 1;
        lastTapTime = millis();
        if (headerTapCount >= 5) {
          headerTapCount = 0;
          setupScreenActive = true;
          drawSetupMenu();
        }
      } else {
        dimmed = !dimmed;
        setBacklight(dimmed ? 25 : 100);
      }
    }
  }

  if (!setupScreenActive && millis() - lastPollTime > 8000) {
    lastPollTime = millis();
    if (!offlineMode) {
      syncFromCloud();
      drawDashboard();
    }
  }
}
