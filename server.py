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
devices = load_json(STATE_FILE, {})
tickets = load_json(TICKETS_FILE, [])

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

def get_effective_reset_day(year: int, month: int, configured_day: int) -> int:
    max_day = calendar.monthrange(year, month)[1]
    return max(1, min(configured_day, max_day))

def archive_and_reset_cycle(dev: dict, tariff: dict, now: datetime, reason: str = "auto"):
    history = dev.setdefault("cycle_history", [])
    if dev.get("cycle_kwh", 0.0) > 0 or reason == "auto":
        prev_y = dev.get("last_reset_year", now.year)
        prev_m = dev.get("last_reset_month", now.month)
        history.insert(0, {
            "closed_at": now.strftime("%Y-%m-%d %H:%M"),
            "period_label": f"{prev_y}-{prev_m:02d}",
            "utility_name": tariff["utility_name"],
            "total_kwh": round(dev.get("cycle_kwh", 0.0), 2),
            "total_money": round(dev.get("cycle_cost", tariff["fixed_charge_low"]), 2),
            "cliff_exceeded": dev.get("cycle_kwh", 0.0) > tariff["cliff_rule"]["threshold_kwh"],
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
    tariff = TARIFF_DB[dev["tariff_code"]]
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
        device_id = msg.topic.split("/")[2] if len(msg.topic.split("/")) >= 3 else msg.topic.split("/")[1]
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
    latitude: float
    longitude: float
    reset_day: int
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

@app.post("/api/v1/setup/{device_id}")
def setup_device_gps(device_id: str, req: SetupRequest):
    ensure_device(device_id)
    if req.latitude >= 19.0:
        assigned_code = "DO_EDENORTE_BTS1"
    elif req.longitude >= -69.90:
        assigned_code = "DO_EDEESTE_BTS1"
    else:
        assigned_code = "DO_EDESUR_BTS1"

    dev = devices[device_id]
    dev["tariff_code"] = assigned_code
    dev["reset_day"] = req.reset_day
    if req.customer_name:
        dev["customer_name"] = req.customer_name
    if req.customer_phone:
        dev["customer_phone"] = req.customer_phone
    if req.location_label:
        dev["location_label"] = req.location_label
    if req.installer_name:
        dev["installer_name"] = req.installer_name
    dev["last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_json(STATE_FILE, devices)
    return {"device_id": device_id, "assigned_utility": TARIFF_DB[assigned_code]["utility_name"]}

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
    tariff = TARIFF_DB[dev["tariff_code"]]
    if check_periodic_resets(dev, tariff, datetime.now()):
        save_json(STATE_FILE, devices)

    cliff_limit = tariff["cliff_rule"]["threshold_kwh"]
    kwh_left = max(0.0, cliff_limit - dev["cycle_kwh"])
    return {
        "device_id": device_id,
        "utility_name": tariff["utility_name"],
        "customer_name": dev.get("customer_name", ""),
        "reset_day": dev.get("reset_day", 15),
        "status": "RED ACTIVA" if dev["grid_active"] else "MODO INVERSOR",
        "grid_active": dev["grid_active"],
        "currency": tariff["currency"],
        "today_money": round(dev["today_cost"], 2),
        "today_kwh": round(dev["today_kwh"], 2),
        "month_money": round(dev["cycle_cost"], 2),
        "month_kwh": round(dev["cycle_kwh"], 2),
        "kwh_left_before_cliff": round(kwh_left, 1),
        "cliff_alert": dev["cycle_kwh"] > cliff_limit,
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
        tariff = TARIFF_DB[dev["tariff_code"]]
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
    tariff = TARIFF_DB[dev["tariff_code"]]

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
