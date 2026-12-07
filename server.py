import os
import json
import sqlite3
import datetime
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel

app = FastAPI(title="TARIFAVIVO Cloud API", version="2.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DB_PATH = os.environ.get("DB_PATH", "tarifavivo.db")
ADMIN_PIN = "1978"

DEFAULT_TARIFFS = {
    "Edenorte": {
        "name": "Edenorte Dominicana",
        "type": "tiered",
        "fixed_0_100": 40.33,
        "fixed_over_100": 145.67,
        "t1": 5.97,
        "t2": 8.51,
        "t3": 13.83,
        "cliff_kwh": 700.0,
        "cliff_rate": 14.04,
        "flat_rate": 0.0
    },
    "Edesur": {
        "name": "Edesur Dominicana",
        "type": "tiered",
        "fixed_0_100": 40.33,
        "fixed_over_100": 145.67,
        "t1": 6.05,
        "t2": 8.59,
        "t3": 12.89,
        "cliff_kwh": 700.0,
        "cliff_rate": 13.09,
        "flat_rate": 0.0
    },
    "Edeeste": {
        "name": "Edeeste Dominicana",
        "type": "tiered",
        "fixed_0_100": 40.33,
        "fixed_over_100": 145.67,
        "t1": 6.17,
        "t2": 8.71,
        "t3": 13.04,
        "cliff_kwh": 700.0,
        "cliff_rate": 13.26,
        "flat_rate": 0.0
    },
    "CEPM": {
        "name": "CEPM Punta Cana / Bávaro",
        "type": "flat",
        "fixed_0_100": 145.67,
        "fixed_over_100": 145.67,
        "t1": 0.0,
        "t2": 0.0,
        "t3": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 22.90
    },
    "PPEL": {
        "name": "PPEL Costambar / Puerto Plata",
        "type": "flat",
        "fixed_0_100": 145.67,
        "fixed_over_100": 145.67,
        "t1": 0.0,
        "t2": 0.0,
        "t3": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 28.43
    },
    "CEB": {
        "name": "CEB Bayahíbe / Dominicus",
        "type": "flat",
        "fixed_0_100": 145.67,
        "fixed_over_100": 145.67,
        "t1": 0.0,
        "t2": 0.0,
        "t3": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 22.90
    },
    "LuzFuerza": {
        "name": "Luz y Fuerza Las Terrenas",
        "type": "flat",
        "fixed_0_100": 145.67,
        "fixed_over_100": 145.67,
        "t1": 0.0,
        "t2": 0.0,
        "t3": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 24.08
    }
}

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS tariffs (
            code TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS devices (
            device_id TEXT PRIMARY KEY,
            client_name TEXT DEFAULT 'Cliente Piloto',
            utility TEXT DEFAULT 'Edenorte',
            reset_day INTEGER DEFAULT 15,
            budget_rd REAL DEFAULT 15000.0,
            today_kwh REAL DEFAULT 0.0,
            cycle_kwh REAL DEFAULT 0.0,
            power_w REAL DEFAULT 0.0,
            voltage_v REAL DEFAULT 120.5,
            grid_active INTEGER DEFAULT 1,
            updated_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS cycle_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            utility TEXT NOT NULL,
            total_kwh REAL NOT NULL,
            total_rd REAL NOT NULL,
            closed_at TEXT NOT NULL
        )
    """)
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for code, tdata in DEFAULT_TARIFFS.items():
        cur.execute("SELECT code FROM tariffs WHERE code = ?", (code,))
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO tariffs (code, data, updated_at) VALUES (?, ?, ?)",
                (code, json.dumps(tdata), now_str)
            )
    cur.execute("SELECT device_id FROM devices WHERE device_id = 'DEV_001'")
    if not cur.fetchone():
        cur.execute(
            """INSERT INTO devices (device_id, client_name, utility, reset_day, budget_rd, today_kwh, cycle_kwh, power_w, voltage_v, grid_active, updated_at)
               VALUES ('DEV_001', 'Cliente Piloto', 'Edenorte', 15, 15000.0, 0.0, 0.0, 0.0, 120.5, 1, ?)""",
            (now_str,)
        )
    conn.commit()
    conn.close()

init_db()

def load_all_tariffs():
    conn = get_db()
    rows = conn.execute("SELECT code, data, updated_at FROM tariffs").fetchall()
    conn.close()
    res = {}
    for r in rows:
        item = json.loads(r["data"])
        item["updated_at"] = r["updated_at"]
        res[r["code"]] = item
    return res

def detect_utility_from_gps(lat: float, lon: float) -> str:
    if 18.30 <= lat <= 18.85 and lon >= -68.90:
        if 18.30 <= lat <= 18.50 and -68.95 <= lon <= -68.75:
            return "CEB"
        return "CEPM"
    if 19.78 <= lat <= 19.86 and -70.76 <= lon <= -70.70:
        return "PPEL"
    if 19.28 <= lat <= 19.35 and -69.62 <= lon <= -69.45:
        return "LuzFuerza"
    if lat >= 18.95:
        return "Edenorte"
    if lon >= -69.90:
        return "Edeeste"
    return "Edesur"

def calculate_bill(kwh: float, utility_code: str, tariffs_map: dict) -> float:
    t = tariffs_map.get(utility_code, tariffs_map["Edenorte"])
    if t.get("type") == "flat":
        return round(t.get("fixed_over_100", 145.67) + kwh * t.get("flat_rate", 22.90), 2)
    fixed = t.get("fixed_0_100", 40.33) if kwh <= 100.0 else t.get("fixed_over_100", 145.67)
    cliff_kwh = t.get("cliff_kwh", 700.0)
    if kwh > cliff_kwh:
        energy = kwh * t.get("cliff_rate", 14.04)
    elif kwh <= 200.0:
        energy = kwh * t.get("t1", 5.97)
    elif kwh <= 300.0:
        energy = (200.0 * t.get("t1", 5.97)) + ((kwh - 200.0) * t.get("t2", 8.51))
    else:
        energy = (200.0 * t.get("t1", 5.97)) + (100.0 * t.get("t2", 8.51)) + ((kwh - 300.0) * t.get("t3", 13.83))
    return round(fixed + energy, 2)

class SetupPayload(BaseModel):
    client_name: Optional[str] = "Cliente Piloto"
    utility: Optional[str] = "AUTO"
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    reset_day: Optional[int] = 15
    budget_rd: Optional[float] = 15000.0

class TelemetryPayload(BaseModel):
    device_id: str
    delta_kwh: float = 0.0
    power_w: float = 0.0
    voltage_v: float = 120.5

class AdminTariffUpdate(BaseModel):
    pin: str
    code: str
    type: str
    fixed_0_100: float = 40.33
    fixed_over_100: float = 145.67
    t1: float = 0.0
    t2: float = 0.0
    t3: float = 0.0
    cliff_kwh: float = 700.0
    cliff_rate: float = 0.0
    flat_rate: float = 0.0

@app.get("/", response_class=HTMLResponse)
@app.get("/app", response_class=HTMLResponse)
def serve_app():
    if os.path.exists("app.html"):
        return FileResponse("app.html")
    return HTMLResponse("<h1>TARIFAVIVO API Online</h1><p>Upload app.html to repository root.</p>")

@app.get("/api/v1/tariffs")
def get_tariffs():
    return {"status": "ok", "tariffs": load_all_tariffs()}

@app.post("/api/v1/admin/tariffs")
def update_tariff(payload: AdminTariffUpdate):
    if payload.pin != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="Invalid Admin PIN")
    tariffs_map = load_all_tariffs()
    if payload.code not in tariffs_map:
        raise HTTPException(status_code=404, detail="Unknown utility code")
    existing = tariffs_map[payload.code]
    updated = {
        "name": existing["name"],
        "type": payload.type,
        "fixed_0_100": round(payload.fixed_0_100, 2),
        "fixed_over_100": round(payload.fixed_over_100, 2),
        "t1": round(payload.t1, 4),
        "t2": round(payload.t2, 4),
        "t3": round(payload.t3, 4),
        "cliff_kwh": round(payload.cliff_kwh, 1),
        "cliff_rate": round(payload.cliff_rate, 4),
        "flat_rate": round(payload.flat_rate, 4)
    }
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    conn.execute(
        "UPDATE tariffs SET data = ?, updated_at = ? WHERE code = ?",
        (json.dumps(updated), now_str, payload.code)
    )
    conn.commit()
    conn.close()
    return {"status": "ok", "code": payload.code, "tariff": updated, "updated_at": now_str}

@app.post("/api/v1/setup/{device_id}")
def setup_device(device_id: str, payload: SetupPayload):
    tariffs_map = load_all_tariffs()
    chosen_utility = payload.utility or "AUTO"
    if chosen_utility == "AUTO":
        if payload.latitude is not None and payload.longitude is not None:
            chosen_utility = detect_utility_from_gps(payload.latitude, payload.longitude)
        else:
            chosen_utility = "Edenorte"
    if chosen_utility not in tariffs_map:
        chosen_utility = "Edenorte"

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    row = conn.execute("SELECT device_id FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    if row:
        conn.execute(
            """UPDATE devices SET client_name = ?, utility = ?, reset_day = ?, budget_rd = ?, updated_at = ?
               WHERE device_id = ?""",
            (payload.client_name, chosen_utility, payload.reset_day, payload.budget_rd, now_str, device_id)
        )
    else:
        conn.execute(
            """INSERT INTO devices (device_id, client_name, utility, reset_day, budget_rd, today_kwh, cycle_kwh, power_w, voltage_v, grid_active, updated_at)
               VALUES (?, ?, ?, ?, ?, 0.0, 0.0, 0.0, 120.5, 1, ?)""",
            (device_id, payload.client_name, chosen_utility, payload.reset_day, payload.budget_rd, now_str)
        )
    conn.commit()
    conn.close()
    return get_status(device_id)

@app.post("/api/v1/telemetry")
def post_telemetry(payload: TelemetryPayload):
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    grid_ok = 1 if payload.voltage_v >= 85.0 else 0
    conn = get_db()
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (payload.device_id,)).fetchone()
    if not row:
        conn.execute(
            """INSERT INTO devices (device_id, client_name, utility, reset_day, budget_rd, today_kwh, cycle_kwh, power_w, voltage_v, grid_active, updated_at)
               VALUES (?, 'Cliente Piloto', 'Edenorte', 15, 15000.0, 0.0, 0.0, ?, ?, ?, ?)""",
            (payload.device_id, payload.power_w, payload.voltage_v, grid_ok, now_str)
        )
        row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (payload.device_id,)).fetchone()

    add_kwh = payload.delta_kwh if grid_ok else 0.0
    new_today = round(row["today_kwh"] + add_kwh, 3)
    new_cycle = round(row["cycle_kwh"] + add_kwh, 3)
    conn.execute(
        """UPDATE devices SET today_kwh = ?, cycle_kwh = ?, power_w = ?, voltage_v = ?, grid_active = ?, updated_at = ?
           WHERE device_id = ?""",
        (new_today, new_cycle, payload.power_w, payload.voltage_v, grid_ok, now_str, payload.device_id)
    )
    conn.commit()
    conn.close()
    return get_status(payload.device_id)

@app.post("/api/v1/simulate/{device_id}")
def simulate_usage(device_id: str, delta_kwh: float = 15.0):
    return post_telemetry(TelemetryPayload(device_id=device_id, delta_kwh=delta_kwh, power_w=1850.0, voltage_v=120.5))

@app.post("/api/v1/toggle_grid/{device_id}")
def toggle_grid(device_id: str):
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Device not found")
    new_grid = 0 if row["grid_active"] == 1 else 1
    new_volt = 120.5 if new_grid == 1 else 0.0
    conn.execute(
        "UPDATE devices SET grid_active = ?, voltage_v = ?, updated_at = ? WHERE device_id = ?",
        (new_grid, new_volt, now_str, device_id)
    )
    conn.commit()
    conn.close()
    return get_status(device_id)

@app.post("/api/v1/reset/{device_id}")
def reset_cycle(device_id: str):
    tariffs_map = load_all_tariffs()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Device not found")
    if row["cycle_kwh"] > 0:
        final_rd = calculate_bill(row["cycle_kwh"], row["utility"], tariffs_map)
        conn.execute(
            "INSERT INTO cycle_history (device_id, utility, total_kwh, total_rd, closed_at) VALUES (?, ?, ?, ?, ?)",
            (device_id, row["utility"], round(row["cycle_kwh"], 2), final_rd, now_str)
        )
    conn.execute(
        "UPDATE devices SET today_kwh = 0.0, cycle_kwh = 0.0, power_w = 0.0, voltage_v = 120.5, grid_active = 1, updated_at = ? WHERE device_id = ?",
        (now_str, device_id)
    )
    conn.commit()
    conn.close()
    return get_status(device_id)

@app.get("/api/v1/status/{device_id}")
def get_status(device_id: str):
    tariffs_map = load_all_tariffs()
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    if not row:
        conn.execute(
            """INSERT INTO devices (device_id, client_name, utility, reset_day, budget_rd, today_kwh, cycle_kwh, power_w, voltage_v, grid_active, updated_at)
               VALUES (?, 'Cliente Piloto', 'Edenorte', 15, 15000.0, 0.0, 0.0, 0.0, 120.5, 1, ?)""",
            (device_id, now_str)
        )
        conn.commit()
        row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()

    history_rows = conn.execute(
        "SELECT utility, total_kwh, total_rd, closed_at FROM cycle_history WHERE device_id = ? ORDER BY id DESC LIMIT 24",
        (device_id,)
    ).fetchall()
    conn.close()

    u_code = row["utility"]
    t_info = tariffs_map.get(u_code, tariffs_map["Edenorte"])
    today_rd = calculate_bill(row["today_kwh"], u_code, tariffs_map)
    cycle_rd = calculate_bill(row["cycle_kwh"], u_code, tariffs_map)

    return {
        "device_id": row["device_id"],
        "client_name": row["client_name"],
        "utility": u_code,
        "utility_name": t_info["name"],
        "tariff_type": t_info["type"],
        "tariff_details": t_info,
        "reset_day": row["reset_day"],
        "budget_rd": row["budget_rd"],
        "today_kwh": round(row["today_kwh"], 2),
        "today_rd": today_rd,
        "cycle_kwh": round(row["cycle_kwh"], 2),
        "cycle_rd": cycle_rd,
        "power_w": round(row["power_w"], 1),
        "voltage_v": round(row["voltage_v"], 1),
        "grid_active": bool(row["grid_active"]),
        "updated_at": row["updated_at"],
        "history": [dict(h) for h in history_rows]
    }
