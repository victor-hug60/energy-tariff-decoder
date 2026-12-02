/*
 * Monitor Residencial de Consumo Electrico en RD$ (ESP32-S3 4.3" HMI)
 * Servidor Cloud Activo: https://tariff-decoder-rd.onrender.com
 * Autor: Victor Hugo Guerrero Chanlate (Tamboril, Santiago, RD)
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <ArduinoJson.h>
#include <WiFiManager.h> // Instalar via Arduino Library Manager: "WiFiManager" by tzapu
#include <TFT_eSPI.h>    // Configurar User_Setup.h segun modelo exacto de pantalla 4.3"

TFT_eSPI tft = TFT_eSPI();

// --- CONFIGURACION DEL SERVIDOR EN LA NUBE ---
const char* DEVICE_ID    = "DEV_001";
const char* API_ENDPOINT = "https://tariff-decoder-rd.onrender.com/api/v1/display/DEV_001";
const char* SETUP_URL    = "https://tariff-decoder-rd.onrender.com/setup?id=DEV_001";

unsigned long lastFetch = 0;
const unsigned long FETCH_INTERVAL = 10000; // Actualiza cada 10 segundos

void drawSetupScreen() {
  tft.fillScreen(TFT_BLACK);
  tft.fillRect(0, 0, tft.width(), 40, TFT_BLUE);
  tft.setTextColor(TFT_WHITE, TFT_BLUE);
  tft.setTextSize(2);
  tft.drawString("CONFIGURACION INICIAL WIFI", 15, 12);

  tft.setTextColor(TFT_WHITE, TFT_BLACK);
  tft.setTextSize(2);
  tft.drawString("1. Conectese desde su celular al Wi-Fi:", 15, 60);
  tft.setTextColor(TFT_YELLOW, TFT_BLACK);
  tft.drawString("   EnergyMoney-Setup", 15, 90);

  tft.setTextColor(TFT_WHITE, TFT_BLACK);
  tft.drawString("2. Seleccione su red Wi-Fi de casa.", 15, 130);
  tft.drawString("3. Escanee el codigo QR de activacion:", 15, 170);
  tft.setTextColor(TFT_CYAN, TFT_BLACK);
  tft.setTextSize(1);
  tft.drawString(SETUP_URL, 15, 205);
}

void drawDashboard(JsonDocument& doc) {
  const char* status   = doc["status"] | "RED ACTIVA";
  const char* currency = doc["currency"] | "RD$";
  float todayMoney     = doc["today_money"] | 0.0;
  float todayKwh       = doc["today_kwh"] | 0.0;
  float monthMoney     = doc["month_money"] | 0.0;
  float monthKwh       = doc["month_kwh"] | 0.0;
  float kwhToCliff     = doc["kwh_left_before_cliff"] | 700.0;
  bool cliffAlert      = doc["cliff_alert"] | false;

  uint16_t themeColor = TFT_DARKGREEN;
  if (cliffAlert || kwhToCliff <= 75.0) {
    themeColor = TFT_RED;
  } else if (monthKwh > 300.0) {
    themeColor = TFT_ORANGE;
  }

  tft.fillScreen(TFT_BLACK);

  // Barra Superior
  tft.fillRect(0, 0, tft.width(), 38, themeColor);
  tft.setTextColor(TFT_WHITE, themeColor);
  tft.setTextSize(2);
  tft.drawString("GASTO ELECTRICO DE HOY", 12, 10);
  tft.drawRightString(status, tft.width() - 12, 10, 1);

  // Cifra Principal en Dinero (RD$)
  tft.setTextColor(TFT_WHITE, TFT_BLACK);
  tft.setTextSize(5);
  String moneyStr = String(currency) + " " + String(todayMoney, 2);
  tft.drawString(moneyStr, 20, 58);

  // Sub-etiqueta kWh de hoy
  tft.setTextColor(TFT_LIGHTGREY, TFT_BLACK);
  tft.setTextSize(2);
  tft.drawString(String(todayKwh, 2) + " kWh consumidos hoy", 22, 114);

  // Linea divisoria
  tft.drawLine(15, 142, tft.width() - 15, 142, TFT_DARKGREY);

  // Barra de Progreso Mensual (Escala 0 a 700 kWh)
  int barWidth = tft.width() - 40;
  float fillRatio = min(1.0f, monthKwh / 700.0f);
  tft.drawRect(20, 156, barWidth, 24, TFT_WHITE);
  tft.fillRect(22, 158, (int)((barWidth - 4) * fillRatio), 20, themeColor);

  // Alerta de Limite 700 kWh
  tft.setTextSize(2);
  if (cliffAlert) {
    tft.setTextColor(TFT_RED, TFT_BLACK);
    tft.drawString("LIMITE 700 kWh SUPERADO: Tarifa sin subsidio", 20, 192);
  } else {
    tft.setTextColor(TFT_YELLOW, TFT_BLACK);
    tft.drawString("Quedan " + String(kwhToCliff, 0) + " kWh antes del salto de tarifa", 20, 192);
  }

  // Totales del Ciclo Mensual
  tft.setTextColor(TFT_WHITE, TFT_BLACK);
  String footer = "Mes: " + String(currency) + " " + String(monthMoney, 2) +
                  " (" + String(monthKwh, 1) + " kWh)";
  tft.drawString(footer, 20, 232);
}

void setup() {
  Serial.begin(115200);
  tft.init();
  tft.setRotation(1);
  drawSetupScreen();

  WiFiManager wm;
  wm.setConfigPortalTimeout(180);
  if (!wm.autoConnect("EnergyMoney-Setup")) {
    Serial.println("Portal timeout - reiniciando...");
    delay(2000);
    ESP.restart();
  }

  tft.fillScreen(TFT_BLACK);
  tft.setTextColor(TFT_GREEN, TFT_BLACK);
  tft.setTextSize(2);
  tft.drawString("Wi-Fi Conectado! Sincronizando tarifas...", 20, 120);
}

void loop() {
  if (millis() - lastFetch >= FETCH_INTERVAL || lastFetch == 0) {
    lastFetch = millis();
    if (WiFi.status() == WL_CONNECTED) {
      WiFiClientSecure client;
      client.setInsecure(); // Permite HTTPS en Render sin certificado raiz fijo

      HTTPClient http;
      http.setTimeout(15000); // 15s por si el servidor gratuito despierta de reposo
      if (http.begin(client, API_ENDPOINT)) {
        int httpCode = http.GET();
        if (httpCode == 200) {
          String payload = http.getString();
          JsonDocument doc;
          if (!deserializeJson(doc, payload)) {
            drawDashboard(doc);
          }
        } else {
          Serial.printf("HTTP Error: %d\n", httpCode);
        }
        http.end();
      }
    }
  }
}
