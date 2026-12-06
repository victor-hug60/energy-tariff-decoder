#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiManager.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <Arduino_GFX_Library.h>
#include <Wire.h>
#include <TAMC_GT911.h>

// =========================================================================
// TARIFAVIVO - Guition ESP32-8048S043C (800x480 IPS Capacitive Touch)
// High-Visibility Room Alert Firmware (Perimeter Glow + Auto-100% Wake)
// =========================================================================

#define SERVER_BASE_URL "https://tariff-decoder-rd.onrender.com"
#define DEFAULT_DEVICE_ID "DEV_001"
#define POLL_INTERVAL_MS 10000

// Backlight & Boot Button Pins (Guition ESP32-8048S043C)
#define GFX_BL 2
#define BOOT_BTN 0

// GT911 Capacitive Touch Pins
#define TOUCH_SDA 19
#define TOUCH_SCL 20
#define TOUCH_INT -1
#define TOUCH_RST 38
#define TOUCH_WIDTH 800
#define TOUCH_HEIGHT 480

// ST7262 16-bit RGB Parallel Bus Pinout for Guition ESP32-8048S043C
Arduino_ESP32RGBPanel *rgbpanel = new Arduino_ESP32RGBPanel(
    40 /* DE */, 41 /* VSYNC */, 39 /* HSYNC */, 42 /* PCLK */,
    45 /* R0 */, 48 /* R1 */, 47 /* R2 */, 21 /* R3 */, 14 /* R4 */,
    5  /* G0 */, 6  /* G1 */, 7  /* G2 */, 15 /* G3 */, 16 /* G4 */, 4 /* G5 */,
    8  /* B0 */, 3  /* B1 */, 46 /* B2 */, 9  /* B3 */, 1  /* B4 */,
    0 /* hsync_polarity */, 8 /* hsync_front_porch */, 4 /* hsync_pulse_width */, 8 /* hsync_back_porch */,
    0 /* vsync_polarity */, 8 /* vsync_front_porch */, 4 /* vsync_pulse_width */, 8 /* vsync_back_porch */,
    1 /* pclk_active_neg */, 16000000 /* prefer_speed */
);

Arduino_RGB_Display *gfx = new Arduino_RGB_Display(
    800 /* width */, 480 /* height */, rgbpanel, 0 /* rotation */, true /* auto_flush */
);

TAMC_GT911 ts = TAMC_GT911(TOUCH_SDA, TOUCH_SCL, TOUCH_INT, TOUCH_RST, TOUCH_WIDTH, TOUCH_HEIGHT);
Preferences prefs;

String deviceId = DEFAULT_DEVICE_ID;
bool highBrightness = true;
bool autoAlertWakeActive = false;
unsigned long lastPollMs = 0;
unsigned long lastTouchMs = 0;

// Color Palette (RGB565)
#define C_BG          0x0842  // Deep Navy Slate
#define C_CARD        0x10A4  // Elevated Dark Card
#define C_CARD_WARN   0x2141  // Warm Amber-Tinted Card
#define C_CARD_ALERT  0x3000  // Deep Crimson-Tinted Card
#define C_BORDER      0x2968  // Subtle Card Outline
#define C_TEXT        0xFFFF  // Pure White
#define C_MUTED       0x9CD3  // Cool Silver Gray
#define C_GREEN       0x07E9  // Emerald Safe / Active Grid
#define C_YELLOW      0xFFE0  // High-Vis Warning Gold
#define C_ORANGE      0xFD20  // Inverter Mode Amber
#define C_RED         0xF800  // High-Vis Cliff Crimson
#define C_CYAN        0x3E7F  // Accent Blue

void setBacklight(bool fullBright) {
  highBrightness = fullBright;
  analogWrite(GFX_BL, fullBright ? 255 : 64);
}

void drawPerimeterFrame(uint16_t frameColor, int thickness = 6) {
  for (int i = 0; i < thickness; i++) {
    gfx->drawRect(i, i, 800 - (i * 2), 480 - (i * 2), frameColor);
  }
}

void drawBootSplash(const char *subtitle) {
  gfx->fillScreen(C_BG);
  drawPerimeterFrame(C_GREEN, 6);
  gfx->setTextColor(C_GREEN);
  gfx->setTextSize(4);
  gfx->setCursor(250, 175);
  gfx->print("TARIFAVIVO");

  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(2);
  gfx->setCursor(190, 240);
  gfx->print(subtitle);

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(1);
  gfx->setCursor(235, 290);
  gfx->print("Monitor Energetico Georreferenciado RD");
}

void launchCaptivePortal() {
  drawBootSplash("Wi-Fi Setup: TARIFAVIVO-Setup");
  gfx->setTextColor(C_YELLOW);
  gfx->setTextSize(2);
  gfx->setCursor(135, 340);
  gfx->print("Conectate al Wi-Fi TARIFAVIVO-Setup desde tu celular");

  WiFiManager wm;
  WiFiManagerParameter customDev("device_id", "ID Dispositivo (ej. DEV_001)", deviceId.c_str(), 32);
  wm.addParameter(&customDev);
  wm.setConfigPortalTimeout(180);

  if (wm.autoConnect("TARIFAVIVO-Setup")) {
    String newId = String(customDev.getValue());
    newId.trim();
    if (newId.length() > 0) {
      deviceId = newId;
      prefs.putString("device_id", deviceId);
    }
  }
}

void renderDashboard(JsonDocument &doc) {
  const char *utility = doc["utility_name"] | "Edenorte Dominicana";
  const char *status  = doc["status"] | "RED ACTIVA";
  bool gridActive     = doc["grid_active"] | true;
  float todayMoney    = doc["today_money"] | 0.0;
  float todayKwh      = doc["today_kwh"] | 0.0;
  float monthMoney    = doc["month_money"] | 0.0;
  float monthKwh      = doc["month_kwh"] | 0.0;
  float kwhLeft       = doc["kwh_left_before_cliff"] | 700.0;
  bool cliffAlert     = doc["cliff_alert"] | false;
  float watts         = doc["last_watts"] | 0.0;
  float voltage       = doc["voltage"] | 120.5;

  bool isWarning = (!cliffAlert && monthKwh >= 550.0);
  bool isAlert   = (cliffAlert || monthKwh > 700.0);

  // Determine Room-Scale Visual State
  uint16_t frameColor = C_GREEN;
  if (isAlert) {
    frameColor = C_RED;
  } else if (isWarning) {
    frameColor = C_YELLOW;
  } else if (!gridActive) {
    frameColor = C_ORANGE;
  }

  // Auto-wake to 100% brightness whenever a warning, cliff alert, or inverter event triggers
  if (isAlert || isWarning || !gridActive) {
    if (!autoAlertWakeActive) {
      setBacklight(true);
      autoAlertWakeActive = true;
    }
  } else {
    autoAlertWakeActive = false;
  }

  gfx->fillScreen(C_BG);
  drawPerimeterFrame(frameColor, 6);

  // Top Header Bar
  gfx->setTextColor(C_GREEN);
  gfx->setTextSize(3);
  gfx->setCursor(26, 22);
  gfx->print("TARIFAVIVO");

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(235, 27);
  gfx->print(utility);

  // Top-Right Status Pill (Green Grid vs Orange Inverter)
  uint16_t pillColor = gridActive ? C_GREEN : C_ORANGE;
  gfx->fillRoundRect(575, 18, 198, 36, 18, pillColor);
  gfx->setTextColor(0x0000);
  gfx->setTextSize(2);
  gfx->setCursor(gridActive ? 612 : 592, 29);
  gfx->print(status);

  // Left Card: TODAY'S USAGE (HOY)
  gfx->fillRoundRect(24, 72, 366, 175, 14, C_CARD);
  gfx->drawRoundRect(24, 72, 366, 175, 14, C_BORDER);

  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(44, 90);
  gfx->print("CONSUMO DE HOY");

  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(4);
  gfx->setCursor(44, 132);
  gfx->printf("RD$ %.2f", todayMoney);

  gfx->setTextColor(C_CYAN);
  gfx->setTextSize(2);
  gfx->setCursor(44, 198);
  gfx->printf("%.2f kWh hoy", todayKwh);

  // Right Card: BILLING CYCLE (CICLO ACTUAL) — Lights up Yellow or Red on Cliff Warning!
  uint16_t cycleBg     = isAlert ? C_CARD_ALERT : (isWarning ? C_CARD_WARN : C_CARD);
  uint16_t cycleBorder = isAlert ? C_RED : (isWarning ? C_YELLOW : C_BORDER);
  uint16_t cycleDigits = isAlert ? C_RED : (isWarning ? C_YELLOW : C_TEXT);

  gfx->fillRoundRect(410, 72, 366, 175, 14, cycleBg);
  gfx->drawRoundRect(410, 72, 366, 175, 14, cycleBorder);
  if (isAlert || isWarning) {
    gfx->drawRoundRect(411, 73, 364, 173, 13, cycleBorder);
    gfx->drawRoundRect(412, 74, 362, 171, 12, cycleBorder);
  }

  gfx->setTextColor(isAlert ? C_RED : (isWarning ? C_YELLOW : C_MUTED));
  gfx->setTextSize(2);
  gfx->setCursor(430, 90);
  gfx->print(isAlert ? "CICLO (TARIFA ALTA)" : (isWarning ? "CICLO (CUIDADO 700)" : "CICLO DE FACTURACION"));

  gfx->setTextColor(cycleDigits);
  gfx->setTextSize(4);
  gfx->setCursor(430, 132);
  gfx->printf("RD$ %.2f", monthMoney);

  gfx->setTextColor(isAlert ? C_TEXT : (isWarning ? C_YELLOW : C_GREEN));
  gfx->setTextSize(2);
  gfx->setCursor(430, 198);
  gfx->printf("%.2f kWh acumulados", monthKwh);

  // Bottom Card: 700 kWh SUBSIDY CLIFF BAR & ROOM WARNING BANNER
  gfx->fillRoundRect(24, 265, 752, 145, 14, isAlert ? C_CARD_ALERT : C_CARD);
  gfx->drawRoundRect(24, 265, 752, 145, 14, cycleBorder);

  gfx->setTextColor(C_TEXT);
  gfx->setTextSize(2);
  gfx->setCursor(44, 282);
  gfx->print("LIMITE SUBSIDIO 700 kWh");

  // High-Contrast Warning Banner Text
  gfx->setCursor(325, 282);
  if (isAlert) {
    gfx->setTextColor(C_RED);
    gfx->print("¡ALERTA! ESCALON 700 kWh SUPERADO");
  } else if (isWarning) {
    gfx->setTextColor(C_YELLOW);
    gfx->printf("¡CUIDADO! QUEDAN %.1f kWh ANTES RECARGO", kwhLeft);
  } else {
    gfx->setTextColor(C_GREEN);
    gfx->printf("Margen seguro: %.1f kWh disponibles", kwhLeft);
  }

  // Progress Bar Track & Fill
  gfx->fillRoundRect(44, 320, 712, 34, 10, 0x0841);
  float pct = monthKwh / 700.0;
  if (pct > 1.0) pct = 1.0;
  if (pct < 0.0) pct = 0.0;
  int fillW = (int)(712.0 * pct);
  if (fillW > 0) {
    uint16_t barColor = isAlert ? C_RED : (isWarning ? C_YELLOW : C_GREEN);
    gfx->fillRoundRect(44, 320, fillW, 34, 10, barColor);
  }

  // Bottom Telemetry Line inside Card
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(2);
  gfx->setCursor(44, 372);
  gfx->printf("Potencia: %.0f W   |   Voltaje: %.1f V   |   ID: %s", watts, voltage, deviceId.c_str());

  // Footer Disclaimer
  gfx->setTextColor(C_MUTED);
  gfx->setTextSize(1);
  gfx->setCursor(115, 435);
  gfx->print("Uso informativo residencial. No sustituye el medidor oficial de la distribuidora ni certificacion INDOCAL. (Toque pantalla = Brillo)");
}

void fetchAndUpdateDisplay() {
  if (WiFi.status() != WL_CONNECTED) return;

  HTTPClient http;
  String url = String(SERVER_BASE_URL) + "/api/v1/display/" + deviceId;
  http.begin(url);
  http.setTimeout(8000);

  int httpCode = http.GET();
  if (httpCode == 200) {
    String payload = http.getString();
    DynamicJsonDocument doc(2048);
    if (deserializeJson(doc, payload) == DeserializationError::Ok) {
      renderDashboard(doc);
    }
  }
  http.end();
}

void setup() {
  Serial.begin(115200);
  pinMode(GFX_BL, OUTPUT);
  pinMode(BOOT_BTN, INPUT_PULLUP);
  setBacklight(true);

  gfx->begin();
  ts.begin();
  ts.setRotation(ROTATION_NORMAL);

  prefs.begin("tarifavivo", false);
  deviceId = prefs.getString("device_id", DEFAULT_DEVICE_ID);

  drawBootSplash("Conectando a TARIFAVIVO Cloud...");

  WiFi.mode(WIFI_STA);
  WiFi.begin();
  unsigned long startAttempt = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - startAttempt < 10000) {
    delay(250);
  }

  if (WiFi.status() != WL_CONNECTED) {
    launchCaptivePortal();
  }

  fetchAndUpdateDisplay();
  lastPollMs = millis();
}

void loop() {
  // Hold BOOT button for 3 seconds to re-open Wi-Fi Setup Portal
  if (digitalRead(BOOT_BTN) == LOW) {
    unsigned long holdStart = millis();
    while (digitalRead(BOOT_BTN) == LOW) {
      if (millis() - holdStart > 3000) {
        launchCaptivePortal();
        fetchAndUpdateDisplay();
        break;
      }
      delay(50);
    }
  }

  // Tap Capacitive Glass to Toggle 100% / 25% Brightness
  ts.read();
  if (ts.isTouched && (millis() - lastTouchMs > 600)) {
    lastTouchMs = millis();
    setBacklight(!highBrightness);
  }

  // Poll Render Cloud Server every 10 seconds
  if (millis() - lastPollMs >= POLL_INTERVAL_MS) {
    lastPollMs = millis();
    fetchAndUpdateDisplay();
  }

  delay(20);
}
