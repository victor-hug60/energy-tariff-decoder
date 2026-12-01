import json
import os
from datetime import datetime
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel
import paho.mqtt.client as mqtt

app = FastAPI(title="GPS Tariff Decoder API")

STATE_FILE = "device_state.json"
TARIFF_FILE = "tariffs_data.json"
MQTT_BROKER = os.getenv("MQTT_BROKER", "broker.hivemq.com")
MQTT_PORT = 1883
ADMIN_PIN = os.getenv("ADMIN_PIN", "1978")

DEFAULT_TARIFF_DB = {
    "DO_EDENORTE_BTS1": {
        "utility_name": "Edenorte Dominicana",
        "currency": "RD$",
        "fixed_charge_low": 40.33,
        "fixed_charge_high": 126.81,
        "cliff_rule": {"threshold_kwh": 700.0, "retroactive_flat_rate": 14.04},
        "tiers": [
            {"min": 0,   "max": 200, "rate": 5.97},
            {"min": 200, "max": 300, "rate": 8.51},
            {"min": 300, "max": 700, "rate": 13.83}
        ]
    },
    "DO_EDESUR_BTS1": {
        "utility_name": "Edesur Dominicana",
        "currency": "RD$",
        "fixed_charge_low": 42.10,
        "fixed_charge_high": 128.59,
        "cliff_rule": {"threshold_kwh": 700.0, "retroactive_flat_rate": 13.09},
        "tiers": [
            {"min": 0,   "max": 200, "rate": 6.05},
            {"min": 200, "max": 300, "rate": 8.59},
            {"min": 300, "max": 700, "rate": 12.89}
        ]
    },
    "DO_EDEESTE_BTS1": {
        "utility_name": "Edeeste Dominicana",
        "currency": "RD$",
        "fixed_charge_low": 41.34,
        "fixed_charge_high": 127.83,
        "cliff_rule": {"threshold_kwh": 700.0, "retroactive_flat_rate": 13.26},
        "tiers": [
            {"min": 0,   "max": 200, "rate": 6.17},
            {"min": 200, "max": 300, "rate": 8.71},
            {"min": 300, "max": 700, "rate": 13.04}
        ]
    }
}

def load_json(path, fallback):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return fallback

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

TARIFF_DB = load_json(TARIFF_FILE, DEFAULT_TARIFF_DB)
devices = load_json(STATE_FILE, {})

def get_fixed_charge(total_kwh: float, tariff: dict) -> float:
    return tariff["fixed_charge_low"] if total_kwh <= 100.0 else tariff["fixed_charge_high"]

def calculate_cycle_cost(total_kwh: float, tariff: dict) -> float:
    fixed = get_fixed_charge(total_kwh, tariff)
    cliff_limit = tariff["cliff_rule"]["threshold_kwh"]
    retro_rate = tariff["cliff_rule"]["retroactive_flat_rate"]

    if total_kwh > cliff_limit:
        return fixed + (total_kwh * retro_rate)

    cost = fixed
    remaining = total_kwh
    for tier in tariff["tiers"]:
        if remaining <= 0:
            break
        span = tier["max"] - tier["min"]
        kwh_in_tier = min(remaining, span)
        cost += kwh_in_tier * tier["rate"]
        remaining -= kwh_in_tier
    return cost

def process_energy_delta(device_id: str, delta_kwh: float, grid_active: bool = True):
    if device_id not in devices:
        default_tariff = TARIFF_DB["DO_EDENORTE_BTS1"]
        devices[device_id] = {
            "tariff_code": "DO_EDENORTE_BTS1",
            "reset_day": 15,
            "last_reset_month": datetime.now().month,
            "last_day": datetime.now().day,
            "cycle_kwh": 0.0,
            "cycle_cost": default_tariff["fixed_charge_low"],
            "today_kwh": 0.0,
            "today_cost": default_tariff["fixed_charge_low"] / 30.0,
            "grid_active": True
        }

    dev = devices[device_id]
    tariff = TARIFF_DB[dev["tariff_code"]]
    now = datetime.now()

    if now.day != dev["last_day"]:
        dev["today_kwh"] = 0.0
        dev["today_cost"] = get_fixed_charge(dev["cycle_kwh"], tariff) / 30.0
        dev["last_day"] = now.day

    if now.day == dev["reset_day"] and now.month != dev["last_reset_month"]:
        dev["cycle_kwh"] = 0.0
        dev["cycle_cost"] = tariff["fixed_charge_low"]
        dev["last_reset_month"] = now.month

    dev["grid_active"] = grid_active

    if grid_active and delta_kwh > 0:
        prev_cost = dev["cycle_cost"]
        dev["cycle_kwh"] += delta_kwh
        dev["today_kwh"] += delta_kwh

        new_cost = calculate_cycle_cost(dev["cycle_kwh"], tariff)
        step_cost = new_cost - prev_cost

        dev["cycle_cost"] = new_cost
        dev["today_cost"] += step_cost

    save_json(STATE_FILE, devices)

def on_connect(client, userdata, flags, rc):
    client.subscribe("victorhugo/meters/+/telemetry")

def on_message(client, userdata, msg):
    try:
        device_id = msg.topic.split("/")[2]
        data = json.loads(msg.payload.decode())
        process_energy_delta(
            device_id,
            float(data.get("delta_kwh", 0.0)),
            bool(data.get("grid_active", True))
        )
    except Exception as e:
        print(f"MQTT Error: {e}")

mqtt_client = mqtt.Client()
mqtt_client.on_connect = on_connect
mqtt_client.on_message = on_message
try:
    mqtt_client.connect_async(MQTT_BROKER, MQTT_PORT, 60)
    mqtt_client.loop_start()
except Exception:
    pass

class SetupRequest(BaseModel):
    latitude: float
    longitude: float
    reset_day: int

class TariffUpdate(BaseModel):
    pin: str
    utility_code: str
    fixed_charge_low: float
    fixed_charge_high: float
    tier1_rate: float
    tier2_rate: float
    tier3_rate: float
    cliff_rate: float

@app.get("/")
def root_info():
    return {
        "service": "GPS Tariff Decoder API",
        "qr_setup_url": "/setup?id=DEV_001",
        "admin_panel_url": "/admin",
        "api_docs_url": "/docs"
    }

@app.get("/setup")
def serve_setup_page():
    return FileResponse("setup.html")

@app.get("/admin", response_class=HTMLResponse)
def serve_admin_page():
    return """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Admin Tarifas SIE - Decodificador GPS</title>
  <style>
    body { font-family: -apple-system, sans-serif; background: #f8fafc; color: #0f172a; padding: 20px; max-width: 520px; margin: auto; }
    .card { background: #fff; padding: 24px; border-radius: 12px; border: 1px solid #cbd5e1; box-shadow: 0 4px 12px rgba(0,0,0,0.05); }
    h2 { margin-top: 0; color: #0f172a; }
    label { display: block; margin-top: 12px; font-weight: 600; font-size: 0.9rem; }
    input, select, button { width: 100%; padding: 10px; margin-top: 6px; border-radius: 8px; border: 1px solid #94a3b8; font-size: 1rem; box-sizing: border-box; }
    button { background: #2563eb; color: #fff; border: none; font-weight: bold; cursor: pointer; margin-top: 20px; }
    .row { display: flex; gap: 10px; }
    .row > div { flex: 1; }
    .msg { margin-top: 14px; padding: 10px; border-radius: 8px; background: #e2e8f0; font-size: 0.9rem; }
  </style>
</head>
<body>
  <div class="card">
    <h2>⚙️ Actualizar Tarifas Eléctricas (SIE)</h2>
    <label>PIN de Administrador (Por defecto: 1978)</label>
    <input type="password" id="pin" placeholder="1978" />

    <label>Distribuidora</label>
    <select id="utility" onchange="loadCurrent()">
      <option value="DO_EDENORTE_BTS1">Edenorte (BTS-1)</option>
      <option value="DO_EDESUR_BTS1">Edesur (BTS-1)</option>
      <option value="DO_EDEESTE_BTS1">Edeeste (BTS-1)</option>
    </select>

    <div class="row">
      <div><label>Cargo Fijo (0–100 kWh)</label><input type="number" step="0.01" id="fLow" /></div>
      <div><label>Cargo Fijo (>100 kWh)</label><input type="number" step="0.01" id="fHigh" /></div>
    </div>
    <div class="row">
      <div><label>Bloque 1 (0–200)</label><input type="number" step="0.01" id="t1" /></div>
      <div><label>Bloque 2 (201–300)</label><input type="number" step="0.01" id="t2" /></div>
    </div>
    <div class="row">
      <div><label>Bloque 3 (301–700)</label><input type="number" step="0.01" id="t3" /></div>
      <div><label>Sin Subsidio (>700)</label><input type="number" step="0.01" id="cliff" /></div>
    </div>

    <button onclick="saveTariff()">Guardar Tarifas en Vivo</button>
    <div class="msg" id="msg">Listo para editar tarifas oficiales.</div>
  </div>

  <script>
    let allTariffs = {};
    async function fetchTariffs() {
      const res = await fetch('/api/v1/tariffs');
      allTariffs = await res.json();
      loadCurrent();
    }
    function loadCurrent() {
      const code = document.getElementById('utility').value;
      const t = allTariffs[code];
      if (!t) return;
      document.getElementById('fLow').value = t.fixed_charge_low;
      document.getElementById('fHigh').value = t.fixed_charge_high;
      document.getElementById('t1').value = t.tiers[0].rate;
      document.getElementById('t2').value = t.tiers[1].rate;
      document.getElementById('t3').value = t.tiers[2].rate;
      document.getElementById('cliff').value = t.cliff_rule.retroactive_flat_rate;
    }
    async function saveTariff() {
      const payload = {
        pin: document.getElementById('pin').value,
        utility_code: document.getElementById('utility').value,
        fixed_charge_low: parseFloat(document.getElementById('fLow').value),
        fixed_charge_high: parseFloat(document.getElementById('fHigh').value),
        tier1_rate: parseFloat(document.getElementById('t1').value),
        tier2_rate: parseFloat(document.getElementById('t2').value),
        tier3_rate: parseFloat(document.getElementById('t3').value),
        cliff_rate: parseFloat(document.getElementById('cliff').value)
      };
      const res = await fetch('/api/v1/tariffs/update', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      document.getElementById('msg').innerText = res.ok ? '✅ ' + data.message : '❌ ' + (data.detail || 'Error');
    }
    fetchTariffs();
  </script>
</body>
</html>"""

@app.get("/api/v1/tariffs")
def list_tariffs():
    return TARIFF_DB

@app.post("/api/v1/tariffs/update")
def update_tariff(req: TariffUpdate):
    if req.pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="PIN incorrecto")
    if req.utility_code not in TARIFF_DB:
        raise HTTPException(status_code=404, detail="Distribuidora no encontrada")

    t = TARIFF_DB[req.utility_code]
    t["fixed_charge_low"] = req.fixed_charge_low
    t["fixed_charge_high"] = req.fixed_charge_high
    t["tiers"][0]["rate"] = req.tier1_rate
    t["tiers"][1]["rate"] = req.tier2_rate
    t["tiers"][2]["rate"] = req.tier3_rate
    t["cliff_rule"]["retroactive_flat_rate"] = req.cliff_rate
    save_json(TARIFF_FILE, TARIFF_DB)
    return {"message": f"Tarifas de {t['utility_name']} actualizadas en vivo."}

@app.post("/api/v1/setup/{device_id}")
def setup_device_gps(device_id: str, req: SetupRequest):
    if req.latitude >= 19.0:
        assigned_code = "DO_EDENORTE_BTS1"
    elif req.longitude >= -69.90:
        assigned_code = "DO_EDEESTE_BTS1"
    else:
        assigned_code = "DO_EDESUR_BTS1"

    if device_id not in devices:
        process_energy_delta(device_id, 0.0, True)

    devices[device_id]["tariff_code"] = assigned_code
    devices[device_id]["reset_day"] = req.reset_day
    save_json(STATE_FILE, devices)
    return {"device_id": device_id, "assigned_utility": TARIFF_DB[assigned_code]["utility_name"]}

@app.post("/api/v1/simulate/{device_id}")
def simulate_clamp_reading(device_id: str, delta_kwh: float, grid_active: bool = True):
    process_energy_delta(device_id, delta_kwh, grid_active)
    return get_display_data(device_id)

@app.get("/api/v1/display/{device_id}")
def get_display_data(device_id: str):
    if device_id not in devices:
        process_energy_delta(device_id, 0.0, True)

    dev = devices[device_id]
    tariff = TARIFF_DB[dev["tariff_code"]]
    cliff_limit = tariff["cliff_rule"]["threshold_kwh"]
    kwh_left = max(0.0, cliff_limit - dev["cycle_kwh"])

    return {
        "status": "RED ACTIVA" if dev["grid_active"] else "MODO INVERSOR",
        "currency": tariff["currency"],
        "today_money": round(dev["today_cost"], 2),
        "today_kwh": round(dev["today_kwh"], 2),
        "month_money": round(dev["cycle_cost"], 2),
        "month_kwh": round(dev["cycle_kwh"], 2),
        "kwh_left_before_cliff": round(kwh_left, 1),
        "cliff_alert": dev["cycle_kwh"] > cliff_limit
    }
