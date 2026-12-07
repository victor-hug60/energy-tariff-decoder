import calendar
import json
import os
from datetime import datetime
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
import paho.mqtt.client as mqtt

app = FastAPI(title="TARIFAVIVO GPS Tariff Decoder & Support Suite")

STATE_FILE = "device_state.json"
TICKETS_FILE = "support_tickets.json"
ADMIN_PIN = os.getenv("ADMIN_PIN", "1978")
MQTT_BROKER = os.getenv("MQTT_BROKER", "broker.hivemq.com")
MQTT_PORT = 1883

DEFAULT_TARIFFS = {
    "DO_EDENORTE_BTS1": {
        "utility_name": "Edenorte Dominicana",
        "tariff_type": "tiered",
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
        "tariff_type": "tiered",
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
        "tariff_type": "tiered",
        "currency": "RD$",
        "fixed_charge_low": 41.34,
        "fixed_charge_high": 127.83,
        "cliff_rule": {"threshold_kwh": 700.0, "retroactive_flat_rate": 13.26},
        "tiers": [
            {"min": 0,   "max": 200, "rate": 6.17},
            {"min": 200, "max": 300, "rate": 8.71},
            {"min": 300, "max": 700, "rate": 13.04}
        ]
    },
    "DO_CEPM_RBT1": {
        "utility_name": "CEPM Punta Cana / Bavaro",
        "tariff_type": "flat",
        "currency": "RD$",
        "fixed_charge_low": 150.00,
        "fixed_charge_high": 150.00,
        "flat_rate": 22.90,
        "cliff_rule": {"threshold_kwh": 0.0, "retroactive_flat_rate": 22.90},
        "tiers": []
    },
    "DO_CEB_RBT1": {
        "utility_name": "CEB Bayahibe / Dominicus",
        "tariff_type": "flat",
        "currency": "RD$",
        "fixed_charge_low": 150.00,
        "fixed_charge_high": 150.00,
        "flat_rate": 22.90,
        "cliff_rule": {"threshold_kwh": 0.0, "retroactive_flat_rate": 22.90},
        "tiers": []
    },
    "DO_PPEL_RBT1": {
        "utility_name": "PPEL Costambar / Cofresi",
        "tariff_type": "flat",
        "currency": "RD$",
        "fixed_charge_low": 150.00,
        "fixed_charge_high": 150.00,
        "flat_rate": 28.43,
        "cliff_rule": {"threshold_kwh": 0.0, "retroactive_flat_rate": 28.43},
        "tiers": []
    },
    "DO_LYF_SAMANA": {
        "utility_name": "Luz y Fuerza Las Terrenas",
        "tariff_type": "flat",
        "currency": "RD$",
        "fixed_charge_low": 150.00,
        "fixed_charge_high": 150.00,
        "flat_rate": 24.08,
        "cliff_rule": {"threshold_kwh": 0.0, "retroactive_flat_rate": 24.08},
        "tiers": []
    }
}

def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

TARIFF_DB = load_json("tariffs.json", DEFAULT_TARIFFS)
for k, v in DEFAULT_TARIFFS.items():
    if k not in TARIFF_DB:
        TARIFF_DB[k] = v

devices = load_json(STATE_FILE, {})
tickets = load_json(TICKETS_FILE, [])

def get_fixed_charge(total_kwh: float, tariff: dict) -> float:
    if tariff.get("tariff_type") == "flat":
        return tariff["fixed_charge_low"]
    return tariff["fixed_charge_low"] if total_kwh <= 100.0 else tariff["fixed_charge_high"]

def calculate_cycle_cost(total_kwh: float, tariff: dict) -> float:
    fixed = get_fixed_charge(total_kwh, tariff)
    if tariff.get("tariff_type") == "flat":
        return fixed + (total_kwh * tariff.get("flat_rate", 22.90))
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

def detect_utility_from_gps(lat: float, lon: float) -> str:
    if 19.79 <= lat <= 19.85 and -70.76 <= lon <= -70.70:
        return "DO_PPEL_RBT1"
    if 19.25 <= lat <= 19.35 and -69.62 <= lon <= -69.45:
        return "DO_LYF_SAMANA"
    if 18.32 <= lat <= 18.42 and -68.87 <= lon <= -68.78:
        return "DO_CEB_RBT1"
    if 18.42 < lat <= 18.88 and -68.78 <= lon <= -68.30:
        return "DO_CEPM_RBT1"
    if lat >= 19.0:
        return "DO_EDENORTE_BTS1"
    if lon >= -69.90:
        return "DO_EDEESTE_BTS1"
    return "DO_EDESUR_BTS1"

def get_effective_reset_day(year: int, month: int, configured_day: int) -> int:
    max_day = calendar.monthrange(year, month)[1]
    return max(1, min(configured_day, max_day))

def archive_and_reset_cycle(dev: dict, tariff: dict, now: datetime, reason: str = "auto"):
    history = dev.setdefault("cycle_history", [])
    is_flat = tariff.get("tariff_type") == "flat"
    budget_limit = float(dev.get("monthly_budget_rd", 12000.0))
    alert_hit = (dev.get("cycle_cost", 0.0) > budget_limit) if is_flat else (dev.get("cycle_kwh", 0.0) > tariff["cliff_rule"]["threshold_kwh"])
    if dev.get("cycle_kwh", 0.0) > 0 or reason == "auto":
        history.insert(0, {
            "closed_at": now.strftime("%Y-%m-%d %H:%M"),
            "period_label": f"{dev.get('last_reset_year', now.year)}-{dev.get('last_reset_month', now.month):02d}",
            "utility_name": tariff["utility_name"],
            "total_kwh": round(dev.get("cycle_kwh", 0.0), 2),
            "total_money": round(dev.get("cycle_cost", tariff["fixed_charge_low"]), 2),
            "cliff_exceeded": alert_hit,
            "reset_type": reason
        })
        dev["cycle_history"] = history[:24]

    dev["cycle_kwh"] = 0.0
    dev["cycle_cost"] = tariff["fixed_charge_low"]
    dev["today_kwh"] = 0.0
    dev["today_cost"] = tariff["fixed_charge_low"] / 30.0
    dev["last_reset_month"] = now.month
    dev["last_reset_year"] = now.year
    dev["last_day"] = now.day

def check_periodic_resets(dev: dict, tariff: dict, now: datetime) -> bool:
    changed = False
    dev.setdefault("cycle_history", [])
    dev.setdefault("last_reset_year", now.year)
    dev.setdefault("monthly_budget_rd", 12000.0)
    effective_day = get_effective_reset_day(now.year, now.month, int(dev.get("reset_day", 15)))
    is_new_month = (now.year, now.month) != (dev["last_reset_year"], dev["last_reset_month"])

    if is_new_month and now.day >= effective_day:
        archive_and_reset_cycle(dev, tariff, now, reason="auto")
        changed = True
    elif now.day != dev["last_day"]:
        dev["today_kwh"] = 0.0
        dev["today_cost"] = get_fixed_charge(dev["cycle_kwh"], tariff) / 30.0
        dev["last_day"] = now.day
        changed = True
    return changed

def ensure_device(device_id: str):
    now = datetime.now()
    if device_id not in devices:
        t = TARIFF_DB["DO_EDENORTE_BTS1"]
        devices[device_id] = {
            "device_id": device_id,
            "customer_name": "Cliente Piloto",
            "customer_phone": "",
            "location_label": "Tamboril, Santiago",
            "installer_name": "INFOTEC / ITESA",
            "tariff_code": "DO_EDENORTE_BTS1",
            "reset_day": 15,
            "monthly_budget_rd": 12000.0,
            "last_reset_month": now.month,
            "last_reset_year": now.year,
            "last_day": now.day,
            "cycle_kwh": 0.0,
            "cycle_cost": t["fixed_charge_low"],
            "today_kwh": 0.0,
            "today_cost": t["fixed_charge_low"] / 30.0,
            "grid_active": True,
            "last_watts": 0.0,
            "voltage": 120.5,
            "last_meter_total_kwh": None,
            "cycle_history": [],
            "last_seen": now.strftime("%Y-%m-%d %H:%M:%S")
        }
        save_json(STATE_FILE, devices)

def process_energy_delta(device_id: str, delta_kwh: float, grid_active: bool = True, watts: float = 0.0, voltage: float = 120.5):
    ensure_device(device_id)
    dev = devices[device_id]
    tariff = TARIFF_DB.get(dev["tariff_code"], TARIFF_DB["DO_EDENORTE_BTS1"])
    now = datetime.now()

    check_periodic_resets(dev, tariff, now)

    dev["grid_active"] = grid_active
    dev["last_watts"] = watts
    dev["voltage"] = voltage
    dev["last_seen"] = now.strftime("%Y-%m-%d %H:%M:%S")

    if grid_active and delta_kwh > 0:
        prev_cost = dev["cycle_cost"]
        dev["cycle_kwh"] += delta_kwh
        dev["today_kwh"] += delta_kwh
        new_cost = calculate_cycle_cost(dev["cycle_kwh"], tariff)
        dev["cycle_cost"] = new_cost
        dev["today_cost"] += (new_cost - prev_cost)

    save_json(STATE_FILE, devices)

def process_cumulative_meter_reading(device_id: str, total_kwh: float, watts: float = 0.0, voltage: float = 120.5):
    ensure_device(device_id)
    dev = devices[device_id]
    prev_total = dev.get("last_meter_total_kwh")
    grid_active = voltage >= 85.0

    if prev_total is None or total_kwh < prev_total:
        delta_kwh = 0.0
    else:
        delta_kwh = round(total_kwh - prev_total, 5)

    dev["last_meter_total_kwh"] = total_kwh
    process_energy_delta(device_id, delta_kwh, grid_active, watts, voltage)

def on_connect(client, userdata, flags, rc):
    client.subscribe("victorhugo/meters/+/telemetry")
    client.subscribe("tarifavivo/meters/+/telemetry")
    client.subscribe("eastron/+/telemetry")

def on_message(client, userdata, msg):
    try:
        parts = msg.topic.split("/")
        device_id = parts[2] if len(parts) >= 3 else parts[1]
        data = json.loads(msg.payload.decode())
        watts = float(data.get("watts", data.get("P", data.get("power", 0.0))))
        voltage = float(data.get("voltage", data.get("V", data.get("U", 120.5))))

        if any(k in data for k in ("total_kwh", "import_kwh", "Ea")):
            total_val = float(data.get("total_kwh", data.get("import_kwh", data.get("Ea", 0.0))))
            process_cumulative_meter_reading(device_id, total_val, watts, voltage)
        else:
            delta_val = float(data.get("delta_kwh", 0.0))
            grid_flag = bool(data.get("grid_active", voltage >= 85.0))
            process_energy_delta(device_id, delta_val, grid_flag, watts, voltage)
    except Exception:
        pass

mqtt_client = mqtt.Client()
mqtt_client.on_connect = on_connect
mqtt_client.on_message = on_message
try:
    mqtt_client.connect_async(MQTT_BROKER, MQTT_PORT, 60)
    mqtt_client.loop_start()
except Exception:
    pass

class SetupRequest(BaseModel):
    latitude: float = 19.45
    longitude: float = -70.69
    reset_day: int = 15
    tariff_code: Optional[str] = None
    monthly_budget_rd: Optional[float] = None
    customer_name: str = ""
    customer_phone: str = ""
    location_label: str = ""
    installer_name: str = ""

class EastronMeterPayload(BaseModel):
    total_kwh: Optional[float] = None
    import_kwh: Optional[float] = None
    Ea: Optional[float] = None
    delta_kwh: Optional[float] = None
    watts: Optional[float] = 0.0
    P: Optional[float] = None
    voltage: Optional[float] = 120.5
    V: Optional[float] = None

class TicketRequest(BaseModel):
    device_id: str
    customer_name: str
    phone: str
    category: str
    description: str

class AdminActionRequest(BaseModel):
    pin: str
    action: str
    value: str = ""

@app.get("/")
@app.get("/app")
def serve_support_app():
    return FileResponse("app.html")

@app.get("/manifest.json")
def serve_manifest():
    return FileResponse("manifest.json", media_type="application/manifest+json")

@app.get("/setup")
def serve_legacy_setup():
    return FileResponse("app.html")

@app.get("/api/v1/tariffs")
def list_tariffs():
    return TARIFF_DB

@app.post("/api/v1/setup/{device_id}")
def setup_device_gps(device_id: str, req: SetupRequest):
    ensure_device(device_id)
    if req.tariff_code and req.tariff_code in TARIFF_DB:
        assigned_code = req.tariff_code
    else:
        assigned_code = detect_utility_from_gps(req.latitude, req.longitude)

    dev = devices[device_id]
    dev["tariff_code"] = assigned_code
    dev["reset_day"] = req.reset_day
    if req.monthly_budget_rd is not None and req.monthly_budget_rd > 0:
        dev["monthly_budget_rd"] = float(req.monthly_budget_rd)
    if req.customer_name:
        dev["customer_name"] = req.customer_name
    if req.customer_phone:
        dev["customer_phone"] = req.customer_phone
    if req.location_label:
        dev["location_label"] = req.location_label
    if req.installer_name:
        dev["installer_name"] = req.installer_name
    tariff = TARIFF_DB[assigned_code]
    dev["cycle_cost"] = calculate_cycle_cost(dev["cycle_kwh"], tariff)
    dev["last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_json(STATE_FILE, devices)
    return {
        "device_id": device_id,
        "tariff_code": assigned_code,
        "assigned_utility": tariff["utility_name"],
        "tariff_type": tariff.get("tariff_type", "tiered")
    }

@app.post("/api/v1/meter/{device_id}/eastron")
def ingest_eastron_meter(device_id: str, payload: EastronMeterPayload):
    watts = payload.P if payload.P is not None else (payload.watts or 0.0)
    voltage = payload.V if payload.V is not None else (payload.voltage or 120.5)
    cumulative = payload.total_kwh if payload.total_kwh is not None else (
        payload.import_kwh if payload.import_kwh is not None else payload.Ea
    )

    if cumulative is not None:
        process_cumulative_meter_reading(device_id, float(cumulative), float(watts), float(voltage))
    elif payload.delta_kwh is not None:
        process_energy_delta(device_id, float(payload.delta_kwh), voltage >= 85.0, float(watts), float(voltage))
    else:
        raise HTTPException(status_code=400, detail="Provide total_kwh, import_kwh, Ea, or delta_kwh")

    return get_display_data(device_id)

@app.get("/api/v1/display/{device_id}")
def get_display_data(device_id: str):
    ensure_device(device_id)
    dev = devices[device_id]
    tariff = TARIFF_DB.get(dev["tariff_code"], TARIFF_DB["DO_EDENORTE_BTS1"])
    if check_periodic_resets(dev, tariff, datetime.now()):
        save_json(STATE_FILE, devices)

    is_flat = tariff.get("tariff_type") == "flat"
    budget_rd = float(dev.get("monthly_budget_rd", 12000.0))
    cliff_limit = tariff["cliff_rule"]["threshold_kwh"]
    kwh_left = 0.0 if is_flat else max(0.0, cliff_limit - dev["cycle_kwh"])
    budget_left = max(0.0, budget_rd - dev["cycle_cost"]) if is_flat else 0.0
    alert_active = (dev["cycle_cost"] > budget_rd) if is_flat else (dev["cycle_kwh"] > cliff_limit)

    return {
        "device_id": device_id,
        "tariff_code": dev["tariff_code"],
        "utility_name": tariff["utility_name"],
        "tariff_type": "flat" if is_flat else "tiered",
        "flat_rate": tariff.get("flat_rate", 0.0),
        "customer_name": dev.get("customer_name", ""),
        "reset_day": dev.get("reset_day", 15),
        "monthly_budget_rd": round(budget_rd, 2),
        "budget_left_rd": round(budget_left, 2),
        "status": "RED ACTIVA" if dev["grid_active"] else "MODO INVERSOR",
        "grid_active": dev["grid_active"],
        "currency": tariff["currency"],
        "today_money": round(dev["today_cost"], 2),
        "today_kwh": round(dev["today_kwh"], 2),
        "month_money": round(dev["cycle_cost"], 2),
        "month_kwh": round(dev["cycle_kwh"], 2),
        "kwh_left_before_cliff": round(kwh_left, 1),
        "cliff_alert": alert_active,
        "last_watts": dev.get("last_watts", 0.0),
        "voltage": dev.get("voltage", 120.5),
        "last_seen": dev.get("last_seen", "")
    }

@app.get("/api/v1/history/{device_id}")
def get_cycle_history(device_id: str):
    ensure_device(device_id)
    return {
        "device_id": device_id,
        "history": devices[device_id].get("cycle_history", [])
    }

@app.post("/api/v1/simulate/{device_id}")
def simulate_clamp_reading(device_id: str, delta_kwh: float, grid_active: bool = True, watts: float = 1250.0):
    process_energy_delta(device_id, delta_kwh, grid_active, watts, 120.5 if grid_active else 0.0)
    return get_display_data(device_id)

@app.post("/api/v1/tickets")
def create_ticket(req: TicketRequest):
    ticket = {
        "ticket_id": f"TK-{1001 + len(tickets)}",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "device_id": req.device_id,
        "customer_name": req.customer_name,
        "phone": req.phone,
        "category": req.category,
        "description": req.description,
        "status": "ABIERTO"
    }
    tickets.insert(0, ticket)
    save_json(TICKETS_FILE, tickets)
    return ticket

@app.get("/api/v1/fleet")
def get_fleet_overview(pin: str):
    if pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="PIN incorrecto")
    ensure_device("DEV_001")
    fleet = []
    for did, dev in devices.items():
        tariff = TARIFF_DB.get(dev["tariff_code"], TARIFF_DB["DO_EDENORTE_BTS1"])
        fleet.append({
            "device_id": did,
            "customer_name": dev.get("customer_name", "Sin asignar"),
            "location": dev.get("location_label", ""),
            "utility": tariff["utility_name"],
            "today_money": round(dev["today_cost"], 2),
            "month_kwh": round(dev["cycle_kwh"], 1),
            "month_money": round(dev["cycle_cost"], 2),
            "grid_active": dev["grid_active"],
            "history_count": len(dev.get("cycle_history", [])),
            "last_seen": dev.get("last_seen", "")
        })
    return {"fleet": fleet, "tickets": tickets}

@app.post("/api/v1/fleet/{device_id}/action")
def run_fleet_action(device_id: str, req: AdminActionRequest):
    if req.pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="PIN incorrecto")
    ensure_device(device_id)
    dev = devices[device_id]
    tariff = TARIFF_DB.get(dev["tariff_code"], TARIFF_DB["DO_EDENORTE_BTS1"])

    if req.action == "reset_day":
        dev["today_kwh"] = 0.0
        dev["today_cost"] = get_fixed_charge(dev["cycle_kwh"], tariff) / 30.0
    elif req.action == "reset_cycle":
        archive_and_reset_cycle(dev, tariff, datetime.now(), reason="manual")
        dev["last_meter_total_kwh"] = None
    elif req.action == "toggle_grid":
        dev["grid_active"] = not dev["grid_active"]
    elif req.action == "resolve_ticket":
        for t in tickets:
            if t["ticket_id"] == req.value:
                t["status"] = "RESUELTO"
        save_json(TICKETS_FILE, tickets)

    save_json(STATE_FILE, devices)
    return {"ok": True}
