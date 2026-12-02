import json
import os
from datetime import datetime
from typing import Optional
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import FileResponse
from pydantic import BaseModel
import paho.mqtt.client as mqtt

app = FastAPI(title="GPS Tariff Decoder & 3-in-1 Support API")

STATE_FILE = "device_state.json"
TICKETS_FILE = "support_tickets.json"
TARIFFS_FILE = "tariff_db.json"
ADMIN_PIN = os.getenv("ADMIN_PIN", "1978")
MQTT_BROKER = os.getenv("MQTT_BROKER", "broker.hivemq.com")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))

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
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return fallback

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

TARIFF_DB = load_json(TARIFFS_FILE, DEFAULT_TARIFF_DB)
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

def ensure_device(device_id: str):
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
            "grid_active": True,
            "last_watts": 0.0,
            "last_seen": datetime.now().isoformat(),
            "customer_name": "",
            "customer_phone": "",
            "install_address": "",
            "installer_name": "",
            "latitude": None,
            "longitude": None
        }
        save_json(STATE_FILE, devices)

def process_energy_delta(device_id: str, delta_kwh: float, grid_active: bool = True, watts: Optional[float] = None):
    ensure_device(device_id)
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
    dev["last_seen"] = now.isoformat()
    if watts is not None:
        dev["last_watts"] = watts

    if grid_active and delta_kwh > 0:
        prev_cost = dev["cycle_cost"]
        dev["cycle_kwh"] += delta_kwh
        dev["today_kwh"] += delta_kwh

        new_cost = calculate_cycle_cost(dev["cycle_kwh"], tariff)
        step_cost = new_cost - prev_cost

        dev["cycle_cost"] = new_cost
        dev["today_cost"] += step_cost

    save_json(STATE_FILE, devices)

# --- MQTT LISTENER ---
def on_connect(client, userdata, flags, rc):
    client.subscribe("victorhugo/meters/+/telemetry")

def on_message(client, userdata, msg):
    try:
        device_id = msg.topic.split("/")[2]
        data = json.loads(msg.payload.decode())
        watts = float(data["watts"]) if "watts" in data else None
        process_energy_delta(
            device_id,
            float(data.get("delta_kwh", 0.0)),
            bool(data.get("grid_active", True)),
            watts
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

# --- STATIC / PWA ROUTES ---
@app.get("/")
@app.get("/app")
def serve_app():
    if os.path.exists("app.html"):
        return FileResponse("app.html")
    return {"message": "Tariff Decoder API Online. Visit /app, /setup, /admin, or /docs"}

@app.get("/manifest.json")
def serve_manifest():
    return FileResponse("manifest.json", media_type="application/manifest+json")

@app.get("/setup")
def serve_setup():
    return FileResponse("setup.html")

# --- DEVICE & DISPLAY ENDPOINTS ---
class SetupRequest(BaseModel):
    latitude: float
    longitude: float
    reset_day: int
    customer_name: Optional[str] = ""
    customer_phone: Optional[str] = ""
    install_address: Optional[str] = ""
    installer_name: Optional[str] = ""

@app.post("/api/v1/setup/{device_id}")
def setup_device_gps(device_id: str, req: SetupRequest):
    if req.latitude >= 19.0:
        assigned_code = "DO_EDENORTE_BTS1"
    elif req.longitude >= -69.90:
        assigned_code = "DO_EDEESTE_BTS1"
    else:
        assigned_code = "DO_EDESUR_BTS1"

    ensure_device(device_id)
    dev = devices[device_id]
    dev["tariff_code"] = assigned_code
    dev["reset_day"] = max(1, min(28, req.reset_day))
    dev["latitude"] = req.latitude
    dev["longitude"] = req.longitude
    if req.customer_name:
        dev["customer_name"] = req.customer_name
    if req.customer_phone:
        dev["customer_phone"] = req.customer_phone
    if req.install_address:
        dev["install_address"] = req.install_address
    if req.installer_name:
        dev["installer_name"] = req.installer_name
    dev["last_seen"] = datetime.now().isoformat()
    save_json(STATE_FILE, devices)

    return {
        "device_id": device_id,
        "assigned_utility": TARIFF_DB[assigned_code]["utility_name"],
        "tariff_code": assigned_code
    }

class CustomerPrefsUpdate(BaseModel):
    reset_day: int

@app.patch("/api/v1/device/{device_id}/reset-day")
def update_reset_day(device_id: str, req: CustomerPrefsUpdate):
    ensure_device(device_id)
    devices[device_id]["reset_day"] = max(1, min(28, req.reset_day))
    save_json(STATE_FILE, devices)
    return {"status": "ok", "reset_day": devices[device_id]["reset_day"]}

@app.post("/api/v1/simulate/{device_id}")
def simulate_clamp_reading(device_id: str, delta_kwh: float, grid_active: bool = True, watts: Optional[float] = None):
    process_energy_delta(device_id, delta_kwh, grid_active, watts)
    return get_display_data(device_id)

@app.get("/api/v1/display/{device_id}")
def get_display_data(device_id: str):
    ensure_device(device_id)
    dev = devices[device_id]
    tariff = TARIFF_DB[dev["tariff_code"]]
    cliff_limit = tariff["cliff_rule"]["threshold_kwh"]
    kwh_left = max(0.0, cliff_limit - dev["cycle_kwh"])

    return {
        "device_id": device_id,
        "utility_name": tariff["utility_name"],
        "tariff_code": dev["tariff_code"],
        "reset_day": dev["reset_day"],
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
        "last_seen": dev.get("last_seen"),
        "customer_name": dev.get("customer_name", ""),
        "install_address": dev.get("install_address", "")
    }

# --- SUPPORT TICKETS & FLEET ADMIN ENDPOINTS ---
class TicketCreate(BaseModel):
    device_id: str
    contact_name: str
    contact_phone: str
    category: str
    description: str

@app.post("/api/v1/tickets")
def create_ticket(req: TicketCreate):
    ensure_device(req.device_id)
    dev = devices[req.device_id]
    ticket = {
        "ticket_id": f"TK-{len(tickets) + 1001}",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "status": "ABIERTO",
        "device_id": req.device_id,
        "utility_name": TARIFF_DB[dev["tariff_code"]]["utility_name"],
        "month_kwh": round(dev["cycle_kwh"], 1),
        "month_money": round(dev["cycle_cost"], 2),
        "contact_name": req.contact_name,
        "contact_phone": req.contact_phone,
        "category": req.category,
        "description": req.description
    }
    tickets.insert(0, ticket)
    save_json(TICKETS_FILE, tickets)
    return ticket

def verify_pin(pin: Optional[str]):
    if pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="PIN incorrecto")

@app.get("/api/v1/admin/overview")
def admin_overview(x_admin_pin: Optional[str] = Header(None)):
    verify_pin(x_admin_pin)
    fleet = []
    for dev_id, dev in devices.items():
        tariff = TARIFF_DB[dev["tariff_code"]]
        fleet.append({
            "device_id": dev_id,
            "utility_name": tariff["utility_name"],
            "tariff_code": dev["tariff_code"],
            "reset_day": dev["reset_day"],
            "today_money": round(dev["today_cost"], 2),
            "month_money": round(dev["cycle_cost"], 2),
            "month_kwh": round(dev["cycle_kwh"], 2),
            "grid_active": dev["grid_active"],
            "last_watts": dev.get("last_watts", 0.0),
            "last_seen": dev.get("last_seen"),
            "customer_name": dev.get("customer_name", ""),
            "customer_phone": dev.get("customer_phone", ""),
            "install_address": dev.get("install_address", ""),
            "installer_name": dev.get("installer_name", "")
        })
    return {"fleet": fleet, "tickets": tickets, "tariffs": TARIFF_DB}

class AdminDeviceAction(BaseModel):
    action: str  # "reset_day", "reset_cycle", "toggle_grid", "set_tariff"
    tariff_code: Optional[str] = None

@app.post("/api/v1/admin/device/{device_id}/action")
def admin_device_action(device_id: str, req: AdminDeviceAction, x_admin_pin: Optional[str] = Header(None)):
    verify_pin(x_admin_pin)
    ensure_device(device_id)
    dev = devices[device_id]
    tariff = TARIFF_DB[dev["tariff_code"]]

    if req.action == "reset_day":
        dev["today_kwh"] = 0.0
        dev["today_cost"] = get_fixed_charge(dev["cycle_kwh"], tariff) / 30.0
    elif req.action == "reset_cycle":
        dev["cycle_kwh"] = 0.0
        dev["cycle_cost"] = tariff["fixed_charge_low"]
        dev["today_kwh"] = 0.0
        dev["today_cost"] = tariff["fixed_charge_low"] / 30.0
    elif req.action == "toggle_grid":
        dev["grid_active"] = not dev["grid_active"]
    elif req.action == "set_tariff" and req.tariff_code in TARIFF_DB:
        dev["tariff_code"] = req.tariff_code
        dev["cycle_cost"] = calculate_cycle_cost(dev["cycle_kwh"], TARIFF_DB[req.tariff_code])

    save_json(STATE_FILE, devices)
    return {"status": "ok", "device": get_display_data(device_id)}

@app.post("/api/v1/admin/tickets/{ticket_id}/close")
def close_ticket(ticket_id: str, x_admin_pin: Optional[str] = Header(None)):
    verify_pin(x_admin_pin)
    for t in tickets:
        if t["ticket_id"] == ticket_id:
            t["status"] = "RESUELTO"
            save_json(TICKETS_FILE, tickets)
            return {"status": "ok"}
    raise HTTPException(status_code=404, detail="Ticket no encontrado")

@app.put("/api/v1/admin/tariffs/{tariff_code}")
def update_tariff(tariff_code: str, payload: dict, x_admin_pin: Optional[str] = Header(None)):
    verify_pin(x_admin_pin)
    if tariff_code not in TARIFF_DB:
        raise HTTPException(status_code=404, detail="Tarifa no encontrada")
    TARIFF_DB[tariff_code].update(payload)
    save_json(TARIFFS_FILE, TARIFF_DB)
    return {"status": "ok", "tariff": TARIFF_DB[tariff_code]}
