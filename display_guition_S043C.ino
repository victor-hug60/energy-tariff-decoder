#include <WiFi.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <TAMC_GT911.h>
#include <Arduino_GFX_Library.h>

// =========================================================================
// TARIFAVIVO - Guition ESP32-8048S043C (800x480 IPS Capacitive Touch)
// Hardware: ESP32-S3 (16MB Flash / 8MB PSRAM) + ST7262 RGB + GT911 Touch
// =========================================================================

#define GFX_BL 2
#define BOOT_BTN 0

// GT911 Capacitive Touch Pins for ESP32-8048S043C
#define TOUCH_SDA 19
#define TOUCH_SCL 20
#define TOUCH_INT -1
#define TOUCH_RST 38
#define TOUCH_WIDTH 800
#define TOUCH_HEIGHT 480

Arduino_ESP32RGBPanel *rgbpanel = new Arduino_ESP32RGBPanel(
    40 /* DE */, 41 /* VSYNC */, 39 /* HSYNC */, 42 /* PCLK */,
    45 /* R0 */, 48 /* R1 */, 47 /* R2 */, 21 /* R3 */, 14 /* R4 */,
    5 /* G0 */, 6 /* G1 */, 7 /* G2 */, 15 /* G3 */, 16 /* G4 */, 4 /* G5 */,
    8 /* B0 */, 3 /* B1 */, 46 /* B2 */, 9 /* B3 */, 1 /* B4 */,
    0 /* hsync_polarity */, 8 /* hsync_front_porch */, 4 /* hsync_pulse_width */, 8 /* hsync_back_porch */,
    0 /* vsync_polarity */, 8 /* vsync_front_porch */, 4 /* vsync_pulse_width */, 8 /* vsync_back_porch */,
    1 /* pclk_active_neg */, 16000000 /* prefer_speed */
);

Arduino_RGB_Display *gfx = new Arduino_RGB_Display(
    800 /* width */, 480 /* height */, rgbpanel, 0 /* rotation */, true /* auto_flush */
);

TAMC_GT911 tp = TAMC_GT911(TOUCH_SDA, TOUCH_SCL, TOUCH_INT, TOUCH_RST, TOUCH_WIDTH, TOUCH_HEIGHT);

Preferences prefs;
WebServer portalServer(80);

String wifiSsid = "";
String wifiPass = "";
String deviceId = "DEV_001";
const char* serverBase = "https://tariff-decoder-rd.onrender.com/api/v1/display/";

bool portalMode = false;
bool brightHigh = true;
unsigned long lastPoll = 0;
unsigned long lastTouchMs = 0;
const unsigned long pollInterval = 15000; // 15 seconds

void setBacklight(bool high) {
  brightHigh = high;
  analogWrite(GFX_BL, high ? 255 : 65);
}

void drawHeader() {
  gfx->fillScreen(0x0841); // Deep Navy #080A0F
  gfx->fillRect(0, 0, 800, 62, 0x0D6B);
  gfx->setTextColor(0x07F3); // Mint Green #00FF9D
  gfx->setTextSize(3);
  gfx->setCursor(24, 18);
  gfx->print("TARIFAVIVO");

  gfx->setTextColor(0xAD75);
  gfx->setTextSize(2);
  gfx->setCursor(235, 23);
  gfx->print("| MONITOR RD$ EN VIVO");

  gfx->setTextColor(0xFFFF);
  gfx->setCursor(655, 23);
  gfx->print(deviceId);
}

void drawPortalScreen() {
  drawHeader();
  gfx->fillRoundRect(40, 95, 720, 340, 16, 0x10A3);
  gfx->drawRoundRect(40, 95, 720, 340, 16, 0x07F3);

  gfx->setTextColor(0x07F3);
  gfx->setTextSize(3);
  gfx->setCursor(70, 125);
  gfx->print("CONFIGURACION WI-FI INICIAL");

  gfx->setTextColor(0xFFFF);
  gfx->setTextSize(2);
  gfx->setCursor(70, 185);
  gfx->print("1. Conecte su celular a la red Wi-Fi:");
  gfx->setTextColor(0xFFE0);
  gfx->setTextSize(3);
  gfx->setCursor(95, 220);
  gfx->print("TARIFAVIVO-Setup");

  gfx->setTextColor(0xFFFF);
  gfx->setTextSize(2);
  gfx->setCursor(70, 275);
  gfx->print("2. Abra el navegador en:  http://192.168.4.1");
  gfx->setCursor(70, 315);
  gfx->print("3. Ingrese su Wi-Fi del hogar y ID (" + deviceId + ")");

  gfx->setTextColor(0xAD75);
  gfx->setCursor(70, 380);
  gfx->print("Tip: Mantenga presionado BOOT 3 seg para volver aqui.");
}

void handlePortalRoot() {
  String html = "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<style>body{font-family:sans-serif;background:#0b1120;color:#fff;padding:24px;}"
                "input,button{width:100%;padding:12px;margin:8px 0;border-radius:8px;border:1px solid #334155;font-size:16px;}"
                "button{background:#00e68a;color:#052e16;font-weight:bold;border:none;}</style></head><body>"
                "<h2>TARIFAVIVO Setup (Guition S043C)</h2>"
                "<form method='POST' action='/save'>"
                "<label>Red Wi-Fi (2.4 GHz):</label><input name='ssid' value='" + wifiSsid + "' required>"
                "<label>Clave Wi-Fi:</label><input name='pass' type='password' value='" + wifiPass + "'>"
                "<label>ID Dispositivo:</label><input name='dev' value='" + deviceId + "' required>"
                "<button type='submit'>Guardar y Conectar</button></form></body></html>";
  portalServer.send(200, "text/html", html);
}

void handlePortalSave() {
  if (portalServer.hasArg("ssid")) {
    prefs.begin("tarifavivo", false);
    prefs.putString("ssid", portalServer.arg("ssid"));
    prefs.putString("pass", portalServer.arg("pass"));
    prefs.putString("dev", portalServer.arg("dev"));
    prefs.end();
    portalServer.send(200, "text/html", "<h3>Guardado! Reiniciando TARIFAVIVO...</h3>");
    delay(1200);
    ESP.restart();
  }
}

void startPortal() {
  portalMode = true;
  WiFi.mode(WIFI_AP);
  WiFi.softAP("TARIFAVIVO-Setup");
  portalServer.on("/", handlePortalRoot);
  portalServer.on("/save", HTTP_POST, handlePortalSave);
  portalServer.begin();
  drawPortalScreen();
}

void renderDashboard(JsonDocument& doc) {
  const char* utility = doc["utility_name"] | "Edenorte Dominicana";
  const char* status = doc["status"] | "RED ACTIVA";
  bool gridActive = doc["grid_active"] | true;
  float todayMoney = doc["today_money"] | 0.0;
  float todayKwh = doc["today_kwh"] | 0.0;
  float monthMoney = doc["month_money"] | 0.0;
  float monthKwh = doc["month_kwh"] | 0.0;
  float kwhLeft = doc["kwh_left_before_cliff"] | 700.0;
  bool cliffAlert = doc["cliff_alert"] | false;
  float watts = doc["last_watts"] | 0.0;
  float voltage = doc["voltage"] | 120.5;

  drawHeader();

  // Sub-banner: Utility + Grid/Inverter Status
  gfx->setTextColor(0xCE79);
  gfx->setTextSize(2);
  gfx->setCursor(28, 76);
  gfx->print(utility);

  uint16_t badgeColor = gridActive ? 0x05E8 : 0xFD20;
  gfx->fillRoundRect(545, 70, 230, 32, 8, badgeColor);
  gfx->setTextColor(0x0000);
  gfx->setTextSize(2);
  gfx->setCursor(562, 78);
  gfx->print(status);

  // Left Card: TODAY (HOY)
  gfx->fillRoundRect(24, 114, 364, 210, 14, 0x10A3);
  gfx->drawRoundRect(24, 114, 364, 210, 14, 0x2965);
  gfx->setTextColor(0x9CD3);
  gfx->setTextSize(2);
  gfx->setCursor(44, 132);
  gfx->print("CONSUMO DE HOY");

  gfx->setTextColor(0xFFFF);
  gfx->setTextSize(4);
  gfx->setCursor(44, 178);
  gfx->printf("RD$ %.2f", todayMoney);

  gfx->setTextColor(0x07F3);
  gfx->setTextSize(2);
  gfx->setCursor(44, 240);
  gfx->printf("%.2f kWh  |  %.0f W", todayKwh, watts);

  gfx->setTextColor(0x9CD3);
  gfx->setCursor(44, 280);
  gfx->printf("Voltaje Linea: %.1f V", voltage);

  // Right Card: BILLING CYCLE (CICLO ACTUAL)
  uint16_t cycleBorder = cliffAlert ? 0xF800 : 0x07F3;
  gfx->fillRoundRect(412, 114, 364, 210, 14, 0x10A3);
  gfx->drawRoundRect(412, 114, 364, 210, 14, cycleBorder);
  gfx->setTextColor(0x9CD3);
  gfx->setTextSize(2);
  gfx->setCursor(432, 132);
  gfx->print("ACUMULADO DEL CICLO");

  gfx->setTextColor(cliffAlert ? 0xF986 : 0x07F3);
  gfx->setTextSize(4);
  gfx->setCursor(432, 178);
  gfx->printf("RD$ %.2f", monthMoney);

  gfx->setTextColor(0xFFFF);
  gfx->setTextSize(2);
  gfx->setCursor(432, 240);
  gfx->printf("%.1f kWh acumulados", monthKwh);

  gfx->setTextColor(cliffAlert ? 0xF986 : 0xFFE0);
  gfx->setCursor(432, 280);
  if (cliffAlert) {
    gfx->print("ALERTA: SUPERADO 700 kWh!");
  } else {
    gfx->printf("Restan %.1f kWh subsidio", kwhLeft);
  }

  // Bottom Progress Bar: 700 kWh Subsidy Cliff Gauge
  gfx->fillRoundRect(24, 342, 752, 114, 14, 0x10A3);
  gfx->setTextColor(0xCE79);
  gfx->setTextSize(2);
  gfx->setCursor(44, 358);
  gfx->print("LIMITE SUBSIDIO ESCALONADO (700 kWh / CICLO)");

  gfx->drawRoundRect(44, 392, 712, 32, 8, 0x4A69);
  float ratio = monthKwh / 700.0;
  if (ratio > 1.0) ratio = 1.0;
  if (ratio < 0.0) ratio = 0.0;
  int barW = (int)(706.0 * ratio);
  uint16_t barColor = (monthKwh > 700.0) ? 0xF800 : ((monthKwh > 550.0) ? 0xFFE0 : 0x07F3);
  if (barW > 4) {
    gfx->fillRoundRect(47, 395, barW, 26, 6, barColor);
  }

  gfx->setTextColor(0x8410);
  gfx->setTextSize(1);
  gfx->setCursor(44, 436);
  gfx->print("Toque la pantalla para ajustar brillo  |  Uso informativo y de gestion domestica (No sustituye medidor oficial)");
}

void fetchAndRender() {
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  String url = String(serverBase) + deviceId;
  http.begin(url);
  http.setTimeout(8000);
  int code = http.GET();
  if (code == 200) {
    String payload = http.getString();
    StaticJsonDocument<1024> doc;
    if (!deserializeJson(doc, payload)) {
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
  tp.begin();
  tp.setRotation(ROTATION_NORMAL);

  prefs.begin("tarifavivo", true);
  wifiSsid = prefs.getString("ssid", "");
  wifiPass = prefs.getString("pass", "");
  deviceId = prefs.getString("dev", "DEV_001");
  prefs.end();

  if (wifiSsid == "") {
    startPortal();
    return;
  }

  drawHeader();
  gfx->setTextColor(0xFFFF);
  gfx->setTextSize(2);
  gfx->setCursor(40, 140);
  gfx->print("Conectando a Wi-Fi: " + wifiSsid + " ...");

  WiFi.mode(WIFI_STA);
  WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
  int tries = 0;
  while (WiFi.status() != WL_CONNECTED && tries < 25) {
    delay(400);
    tries++;
  }

  if (WiFi.status() != WL_CONNECTED) {
    startPortal();
  } else {
    fetchAndRender();
    lastPoll = millis();
  }
}

void loop() {
  if (digitalRead(BOOT_BTN) == LOW) {
    delay(3000);
    if (digitalRead(BOOT_BTN) == LOW) {
      startPortal();
    }
  }

  if (portalMode) {
    portalServer.handleClient();
    return;
  }

  tp.read();
  if (tp.isTouched && (millis() - lastTouchMs > 600)) {
    lastTouchMs = millis();
    setBacklight(!brightHigh);
  }

  if (millis() - lastPoll >= pollInterval) {
    lastPoll = millis();
    fetchAndRender();
  }
}
