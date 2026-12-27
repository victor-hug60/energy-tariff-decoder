import os
import re
import json
import sqlite3
import asyncio
import urllib.request
import time
import hmac
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List
from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

app = FastAPI(title="TARIFAVIVO — Dominican Republic Energy Tariff Decoder API", version="3.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DB_PATH = os.environ.get("DB_PATH") or os.environ.get("TARIFAVIVO_DB", "tarifavivo.db")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True) if os.path.dirname(DB_PATH) else None
ADMIN_PIN = os.environ.get("TARIFAVIVO_ADMIN_PIN", "1978")
AST_TZ = timezone(timedelta(hours=-4))

DEFAULT_TARIFFS: Dict[str, Dict[str, Any]] = {
    "edenorte": {
        "code": "edenorte",
        "name": "Edenorte Dominicana",
        "region": "Cibao / Norte / Puerto Plata",
        "type": "tiered",
        "fixed_charge": 40.33,
        "tier1_max": 200.0,
        "tier1_rate": 5.97,
        "tier2_max": 300.0,
        "tier2_rate": 8.51,
        "tier3_max": 700.0,
        "tier3_rate": 13.83,
        "cliff_kwh": 700.0,
        "cliff_rate": 14.04,
        "flat_rate": 0.0,
        "default_budget_rd": 6000.0,
        "source_url": "https://www.sie.gob.do/",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "edesur": {
        "code": "edesur",
        "name": "Edesur Dominicana",
        "region": "Distrito Nacional Oeste / Sur",
        "type": "tiered",
        "fixed_charge": 40.33,
        "tier1_max": 200.0,
        "tier1_rate": 6.05,
        "tier2_max": 300.0,
        "tier2_rate": 8.59,
        "tier3_max": 700.0,
        "tier3_rate": 12.89,
        "cliff_kwh": 700.0,
        "cliff_rate": 13.09,
        "flat_rate": 0.0,
        "default_budget_rd": 6000.0,
        "source_url": "https://www.sie.gob.do/",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "edeeste": {
        "code": "edeeste",
        "name": "Edeeste Dominicana",
        "region": "Santo Domingo Este / Este",
        "type": "tiered",
        "fixed_charge": 40.33,
        "tier1_max": 200.0,
        "tier1_rate": 6.17,
        "tier2_max": 300.0,
        "tier2_rate": 8.71,
        "tier3_max": 700.0,
        "tier3_rate": 13.04,
        "cliff_kwh": 700.0,
        "cliff_rate": 13.26,
        "flat_rate": 0.0,
        "default_budget_rd": 6000.0,
        "source_url": "https://www.sie.gob.do/",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "cepm": {
        "code": "cepm",
        "name": "CEPM Punta Cana / Bavaro",
        "region": "Punta Cana / Bavaro / Cap Cana",
        "type": "flat",
        "fixed_charge": 150.00,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 22.90,
        "default_budget_rd": 12000.0,
        "source_url": "https://cepm.com.do/en/electricity-rate/",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "ppel": {
        "code": "ppel",
        "name": "PPEL Costambar / Cofresi (Puerto Plata)",
        "region": "Costambar / Cofresi, Puerto Plata",
        "type": "flat",
        "fixed_charge": 150.00,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 28.43,
        "default_budget_rd": 12000.0,
        "source_url": "https://www.sie.gob.do/",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "ceb": {
        "code": "ceb",
        "name": "CEB Bayahibe / Dominicus",
        "region": "Bayahibe / Dominicus, La Altagracia",
        "type": "flat",
        "fixed_charge": 150.00,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 22.90,
        "default_budget_rd": 12000.0,
        "source_url": "https://www.sie.gob.do/",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "luzyfuerza": {
        "code": "luzyfuerza",
        "name": "Luz y Fuerza Las Terrenas",
        "region": "Las Terrenas / El Limon, Samana",
        "type": "flat",
        "fixed_charge": 150.00,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 24.08,
        "default_budget_rd": 12000.0,
        "source_url": "https://www.sie.gob.do/",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "COSTASUR": {
        "code": "COSTASUR",
        "name": "Costasur Dominicana (La Romana)",
        "region": "Casa de Campo / La Romana",
        "type": "flat",
        "fixed_charge": 126.81,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 21.95,
        "default_budget_rd": 15000.0,
        "source_url": "https://sie.gob.do",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "EDP": {
        "code": "EDP",
        "name": "EDP (El Progreso)",
        "region": "Este / El Seibo / Hato Mayor",
        "type": "flat",
        "fixed_charge": 126.81,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 19.75,
        "default_budget_rd": 12000.0,
        "source_url": "https://sie.gob.do",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "CAP CANA": {
        "code": "CAP CANA",
        "name": "Cap Cana Energy",
        "region": "Cap Cana / Punta Cana",
        "type": "flat",
        "fixed_charge": 126.81,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 23.10,
        "default_budget_rd": 18000.0,
        "source_url": "https://sie.gob.do",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "BAVARO": {
        "code": "BAVARO",
        "name": "Bávaro Isolated Systems",
        "region": "Bávaro / Verón",
        "type": "flat",
        "fixed_charge": 126.81,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 22.50,
        "default_budget_rd": 15000.0,
        "source_url": "https://sie.gob.do",
        "updated_at": "2026-12-01 00:00:00 AST"
    },
    "AISLADO": {
        "code": "AISLADO",
        "name": "Sistemas Aislados RD",
        "region": "Zonas Aisladas / Turismo",
        "type": "flat",
        "fixed_charge": 126.81,
        "tier1_max": 0.0,
        "tier1_rate": 0.0,
        "tier2_max": 0.0,
        "tier2_rate": 0.0,
        "tier3_max": 0.0,
        "tier3_rate": 0.0,
        "cliff_kwh": 0.0,
        "cliff_rate": 0.0,
        "flat_rate": 21.00,
        "default_budget_rd": 12000.0,
        "source_url": "https://sie.gob.do",
        "updated_at": "2026-12-01 00:00:00 AST"
    }
}

def now_ast_str() -> str:
    return datetime.now(AST_TZ).strftime("%Y-%m-%d %H:%M:%S AST")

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
            data_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS rate_watcher_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            utility_code TEXT NOT NULL,
            utility_name TEXT NOT NULL,
            source_url TEXT NOT NULL,
            detected_rate REAL,
            current_rate REAL,
            summary TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            detected_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS watcher_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS devices (
            device_id TEXT PRIMARY KEY,
            client_name TEXT DEFAULT 'Cliente Piloto',
            utility_code TEXT DEFAULT 'edenorte',
            auto_gps INTEGER DEFAULT 1,
            lat REAL DEFAULT 19.4517,
            lon REAL DEFAULT -70.6970,
            reset_day INTEGER DEFAULT 15,
            last_reset_month TEXT DEFAULT '',
            monthly_budget_rd REAL DEFAULT 6000.0,
            cycle_kwh REAL DEFAULT 0.0,
            today_kwh REAL DEFAULT 0.0,
            today_date TEXT DEFAULT '',
            active_watts REAL DEFAULT 0.0,
            voltage REAL DEFAULT 120.5,
            updated_at TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS cycle_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            utility_code TEXT NOT NULL,
            period_label TEXT NOT NULL,
            total_kwh REAL NOT NULL,
            total_rd REAL NOT NULL,
            closed_at TEXT NOT NULL
        )
    """)

    for code, tdata in DEFAULT_TARIFFS.items():
        cur.execute("SELECT code FROM tariffs WHERE code = ?", (code,))
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO tariffs (code, data_json, updated_at) VALUES (?, ?, ?)",
                (code, json.dumps(tdata), tdata["updated_at"])
            )

    today_str = datetime.now(AST_TZ).strftime("%Y-%m-%d")
    month_str = datetime.now(AST_TZ).strftime("%Y-%m")
    cur.execute("SELECT device_id FROM devices WHERE device_id = 'DEV_001'")
    if not cur.fetchone():
        cur.execute("""
            INSERT INTO devices (
                device_id, client_name, utility_code, auto_gps, lat, lon,
                reset_day, last_reset_month, monthly_budget_rd,
                cycle_kwh, today_kwh, today_date, active_watts, voltage, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            "DEV_001", "Cliente Piloto", "edenorte", 1, 19.4517, -70.6970,
        15, month_str, 6000.0, 0.0, 0.0, today_str, 420.0, 120.5, now_ast_str()
    ))
    try:
        cur.execute("ALTER TABLE devices ADD COLUMN viewer_pin TEXT DEFAULT ''")
    except Exception:
        pass
    try:
        cur.execute("ALTER TABLE devices ADD COLUMN last_raw_kwh REAL DEFAULT NULL")
    except Exception:
        pass
    cur.execute("UPDATE devices SET viewer_pin = '2580' WHERE device_id = 'DEV_001' AND (viewer_pin IS NULL OR viewer_pin = '')")
    cur.execute(
        "INSERT OR IGNORE INTO devices (device_id, client_name, utility_code, auto_gps, lat, lon, reset_day, last_reset_month, monthly_budget_rd, cycle_kwh, today_kwh, today_date, active_watts, voltage, updated_at, viewer_pin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("DEMO_001", "Cliente Demo", "edenorte", 1, 19.4517, -70.6970, 15, month_str, 6000.0, 142.5, 6.4, today_str, 485.0, 120.5, now_ast_str(), "")
    )
    for col_sql in [
        "ALTER TABLE devices ADD COLUMN installer_name TEXT DEFAULT 'Soporte Técnico'",
        "ALTER TABLE devices ADD COLUMN installer_whatsapp TEXT DEFAULT ''",
    ]:
        try:
            cur.execute(col_sql)
        except Exception:
            pass

    cur.execute(
        "UPDATE devices SET installer_name = ?, installer_whatsapp = ? WHERE device_id = 'DEMO_001'",
        ("Ventas Fábrica TARIFAVIVO", "18495457219"),
    )
    conn.commit()
    conn.close()
class DirectTelemetryIn(BaseModel):
    device_id: str
    pin: str = ""
    voltage: float = 120.0
    watts: float = 0.0
    kwh: float = 0.0

@app.post("/api/v1/telemetry")
async def ingest_direct_telemetry(payload: DirectTelemetryIn):
    dev_id = payload.device_id.strip().upper()
    if not dev_id:
        raise HTTPException(status_code=400, detail="Falta device_id")

    today_str = datetime.now(AST_TZ).strftime("%Y-%m-%d")
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT viewer_pin, cycle_kwh, today_kwh, today_date, last_raw_kwh FROM devices WHERE device_id = ?",
        (dev_id,),
    )
    row = cur.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail=f"Dispositivo {dev_id} no registrado")

    saved_pin = str(row["viewer_pin"] or "").strip()
    if saved_pin and payload.pin.strip() != saved_pin:
        conn.close()
        raise HTTPException(status_code=403, detail="PIN inválido")

    meter_kwh = float(payload.kwh)
    saved_last = row["last_raw_kwh"]
    delta_kwh = 0.0
    if saved_last is not None and meter_kwh >= float(saved_last):
        delta_kwh = meter_kwh - float(saved_last)

    base_today = float(row["today_kwh"]) if row["today_date"] == today_str else 0.0
    new_cycle = round(float(row["cycle_kwh"]) + delta_kwh, 4)
    new_today = round(base_today + delta_kwh, 4)

    cur.execute(
        """UPDATE devices
           SET cycle_kwh = ?, today_kwh = ?, today_date = ?, last_raw_kwh = ?,
               active_watts = ?, voltage = ?, updated_at = ?
           WHERE device_id = ?""",
        (
            new_cycle,
            new_today,
            today_str,
            meter_kwh,
            round(float(payload.watts), 1),
            round(float(payload.voltage), 1),
            now_ast_str(),
            dev_id,
        ),
    )
    conn.commit()
    conn.close()

    return {
        "status": "ok",
        "device_id": dev_id,
        "cycle_kwh": new_cycle,
        "today_kwh": new_today,
        "watts": round(float(payload.watts), 1),
        "voltage": round(float(payload.voltage), 1),
    }
init_db()
# --- TUYA CLOUD LIVE METER BRIDGE (EARU DUAL-CT -> DEV_001) ---
TUYA_ACCESS_ID = os.environ.get("TUYA_ACCESS_ID", "").strip()
TUYA_ACCESS_SECRET = os.environ.get("TUYA_ACCESS_SECRET", "").strip()
TUYA_DEVICE_ID = os.environ.get("TUYA_DEVICE_ID", "").strip()
TUYA_BASE_URL = os.environ.get("TUYA_BASE_URL", "https://tuyaus.com").strip()
_last_tuya_raw_kwh: Optional[float] = None

def _tuya_sign(client_id: str, secret: str, t: str, method: str, path: str, access_token: str = "", body: str = "") -> str:
    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    string_to_sign = f"{method}\n{body_hash}\n\n{path}"
    raw = f"{client_id}{access_token}{t}{string_to_sign}"
    return hmac.new(secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest().upper()

def fetch_tuya_meter_dps() -> Dict[str, Any]:
    if not (TUYA_ACCESS_ID and TUYA_ACCESS_SECRET and TUYA_DEVICE_ID):
        return {}
    t1 = str(int(time.time() * 1000))
    token_path = "/v1.0/token?grant_type=1"
    req1 = urllib.request.Request(
        f"{TUYA_BASE_URL}{token_path}",
        headers={
            "client_id": TUYA_ACCESS_ID,
            "sign": _tuya_sign(TUYA_ACCESS_ID, TUYA_ACCESS_SECRET, t1, "GET", token_path),
            "t": t1,
            "sign_method": "HMAC-SHA256",
        },
    )
    with urllib.request.urlopen(req1, timeout=10) as r1:
        token_data = json.loads(r1.read().decode("utf-8"))
    access_token = token_data.get("result", {}).get("access_token", "")
    if not access_token:
        return {}

    t2 = str(int(time.time() * 1000))
    status_path = f"/v1.0/iot-03/devices/{TUYA_DEVICE_ID}/status"
    req2 = urllib.request.Request(
        f"{TUYA_BASE_URL}{status_path}",
        headers={
            "client_id": TUYA_ACCESS_ID,
            "access_token": access_token,
            "sign": _tuya_sign(TUYA_ACCESS_ID, TUYA_ACCESS_SECRET, t2, "GET", status_path, access_token),
            "t": t2,
            "sign_method": "HMAC-SHA256",
        },
    )
    with urllib.request.urlopen(req2, timeout=10) as r2:
        status_data = json.loads(r2.read().decode("utf-8"))
    return {item["code"]: item["value"] for item in status_data.get("result", [])}

async def tuya_polling_loop():
    global _last_tuya_raw_kwh
    while True:
        try:
            dps = await asyncio.to_thread(fetch_tuya_meter_dps)
            if dps:
                # Active power (W) across both CT clamps
                raw_power = dps.get("power_total")
                if raw_power is None:
                    raw_power = float(dps.get("power_1", 0)) + float(dps.get("power_2", 0))
                watts = max(0.0, float(raw_power))

                # Cumulative energy (kWh, Tuya scale=2 -> divide by 100)
                raw_energy = dps.get("forward_energy_total")
                if raw_energy is None:
                    raw_energy = float(dps.get("forward_energy_1", 0)) + float(dps.get("forward_energy_2", 0))
                meter_kwh = max(0.0, float(raw_energy) / 100.0)

                # Line voltage (V, Tuya scale=1 -> divide by 10 if > 400)
                raw_v = float(dps.get("voltage_1", dps.get("cur_voltage", 1205)))
                volts = (raw_v / 10.0) if raw_v > 400 else raw_v

                today_str = datetime.now(AST_TZ).strftime("%Y-%m-%d")
                conn = get_db()
                cur = conn.cursor()
                cur.execute(
                    "SELECT cycle_kwh, today_kwh, today_date, last_raw_kwh FROM devices WHERE device_id = 'DEV_001'"
                )
                row = cur.fetchone()
                if row:
                    saved_last = row["last_raw_kwh"]
                    delta_kwh = 0.0
                    if saved_last is not None and meter_kwh >= float(saved_last):
                        delta_kwh = meter_kwh - float(saved_last)

                    base_today = float(row["today_kwh"]) if row["today_date"] == today_str else 0.0
                    new_cycle = round(float(row["cycle_kwh"]) + delta_kwh, 4)
                    new_today = round(base_today + delta_kwh, 4)

                    cur.execute(
                        """UPDATE devices
                           SET cycle_kwh = ?, today_kwh = ?, today_date = ?, last_raw_kwh = ?,
                               active_watts = ?, voltage = ?, updated_at = ?
                           WHERE device_id = 'DEV_001'""",
                        (new_cycle, new_today, today_str, meter_kwh, round(watts, 1), round(volts, 1), now_ast_str()),
                    )
                    conn.commit()
                conn.close()
              
        except Exception as e:
            print(f"[TUYA POLL ERROR] {e}")
        await asyncio.sleep(300)

@app.on_event("startup")
async def _start_tuya_poller():
    if TUYA_ACCESS_ID and TUYA_ACCESS_SECRET and TUYA_DEVICE_ID:
        asyncio.create_task(tuya_polling_loop())
def get_all_tariffs() -> Dict[str, Dict[str, Any]]:
    conn = get_db()
    rows = conn.execute("SELECT code, data_json FROM tariffs").fetchall()
    conn.close()
    res = {}
    for r in rows:
        res[r["code"]] = json.loads(r["data_json"])
    return res

def detect_utility_from_gps(lat: float, lon: float) -> str:
    # CEPM Punta Cana / Bavaro / Cap Cana
    if 18.30 <= lat <= 18.88 and lon >= -68.75:
        return "cepm"
    # CEB Bayahibe / Dominicus
    if 18.30 <= lat <= 18.52 and -68.95 <= lon < -68.75:
        return "ceb"
    # PPEL Costambar / Cofresi (Puerto Plata)
    if 19.79 <= lat <= 19.86 and -70.76 <= lon <= -70.70:
        return "ppel"
    # Luz y Fuerza Las Terrenas (Samana)
    if 19.27 <= lat <= 19.36 and -69.63 <= lon <= -69.44:
        return "luzyfuerza"
    # Edenorte (Cibao / North)
    if lat >= 18.95:
        return "edenorte"
    # Edeeste vs Edesur split in Santo Domingo / South / East
    if lon >= -69.90:
        return "edeeste"
    return "edesur"

def calculate_bill(kwh: float, tariff: Dict[str, Any]) -> Dict[str, Any]:
    kwh = max(0.0, float(kwh))
    ttype = tariff.get("type", "tiered")
    fixed = 126.81 if (ttype == "tiered" and kwh > 100.0) else float(tariff.get("fixed_charge", 40.33))

    if ttype == "flat":
        rate = float(tariff.get("flat_rate", 22.90))
        energy_cost = kwh * rate
        total_rd = fixed + energy_cost
        return {
            "total_rd": round(total_rd, 2),
            "energy_rd": round(energy_cost, 2),
            "fixed_rd": round(fixed, 2),
            "effective_rate": round(rate, 2),
            "cliff_triggered": False
        }

    # Progressive BTS-1 Tiered Calculation with 700 kWh Retroactive Cliff
    t1_max = float(tariff.get("tier1_max", 200.0))
    t1_rate = float(tariff.get("tier1_rate", 5.97))
    t2_max = float(tariff.get("tier2_max", 300.0))
    t2_rate = float(tariff.get("tier2_rate", 8.51))
    t3_max = float(tariff.get("tier3_max", 700.0))
    t3_rate = float(tariff.get("tier3_rate", 13.83))
    cliff_kwh = float(tariff.get("cliff_kwh", 700.0))
    cliff_rate = float(tariff.get("cliff_rate", 14.04))

    if kwh > cliff_kwh:
        energy_cost = kwh * cliff_rate
        total_rd = fixed + energy_cost
        return {
            "total_rd": round(total_rd, 2),
            "energy_rd": round(energy_cost, 2),
            "fixed_rd": round(fixed, 2),
            "effective_rate": round(cliff_rate, 2),
            "cliff_triggered": True
        }

    energy_cost = 0.0
    if kwh <= t1_max:
        energy_cost = kwh * t1_rate
        eff_rate = t1_rate
    elif kwh <= t2_max:
        energy_cost = (t1_max * t1_rate) + ((kwh - t1_max) * t2_rate)
        eff_rate = t2_rate
    else:
        energy_cost = (t1_max * t1_rate) + ((t2_max - t1_max) * t2_rate) + ((kwh - t2_max) * t3_rate)
        eff_rate = t3_rate

    total_rd = fixed + energy_cost
    return {
        "total_rd": round(total_rd, 2),
        "energy_rd": round(energy_cost, 2),
        "fixed_rd": round(fixed, 2),
        "effective_rate": round(eff_rate, 2),
        "cliff_triggered": False
    }

def check_and_roll_cycles(conn, device_row):
    now = datetime.now(AST_TZ)
    today_str = now.strftime("%Y-%m-%d")
    current_ym = now.strftime("%Y-%m")
    dev_id = device_row["device_id"]
    reset_day = int(device_row["reset_day"] or 15)
    last_reset_ym = device_row["last_reset_month"] or ""
    today_date = device_row["today_date"] or ""
    today_kwh = float(device_row["today_kwh"] or 0.0)
    cycle_kwh = float(device_row["cycle_kwh"] or 0.0)
    ucode = device_row["utility_code"] or "edenorte"

    if today_date != today_str:
        today_kwh = 0.0
        today_date = today_str

    if now.day >= reset_day and last_reset_ym != current_ym:
        if cycle_kwh > 0.01:
            tariffs = get_all_tariffs()
            t = tariffs.get(ucode, DEFAULT_TARIFFS["edenorte"])
            bill = calculate_bill(cycle_kwh, t)
            conn.execute("""
                INSERT INTO cycle_history (device_id, utility_code, period_label, total_kwh, total_rd, closed_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (dev_id, ucode, f"Ciclo {last_reset_ym or current_ym}", round(cycle_kwh, 2), bill["total_rd"], now_ast_str()))
        cycle_kwh = 0.0
        last_reset_ym = current_ym

    conn.execute("""
        UPDATE devices
        SET today_kwh = ?, today_date = ?, cycle_kwh = ?, last_reset_month = ?
        WHERE device_id = ?
    """, (today_kwh, today_date, cycle_kwh, last_reset_ym, dev_id))

# --- AUTOMATIC DAILY RATE WATCHER (CEPM & SIE.GOB.DO) ---
def fetch_url_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (TARIFAVIVO-RateWatcher/1.0; +https://tariff-decoder-rd.onrender.com)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(250000)
        return raw.decode("utf-8", errors="ignore")

def run_rate_watcher_scan() -> Dict[str, Any]:
    tariffs = get_all_tariffs()
    conn = get_db()
    findings: List[Dict[str, Any]] = []
    scan_time = now_ast_str()

    # 1. Check CEPM Punta Cana public rate page
    try:
        cepm_html = fetch_url_text("https://cepm.com.do/en/electricity-rate/")
        clean_text = re.sub(r"<[^>]+>", " ", cepm_html)
        matches = re.findall(r"(?:RD\$|DOP)\s*([1-4][0-9]\.[0-9]{2})", clean_text)
        current_cepm = float(tariffs["cepm"]["flat_rate"])
        detected_val = None
        for m in matches:
            val = float(m)
            if 18.0 <= val <= 45.0:
                detected_val = val
                break
        if detected_val is not None and abs(detected_val - current_cepm) >= 0.05:
            existing = conn.execute(
                "SELECT id FROM rate_watcher_alerts WHERE utility_code = 'cepm' AND detected_rate = ? AND status = 'pending'",
                (detected_val,)
            ).fetchone()
            if not existing:
                msg = f"CEPM publico tarifa RD$ {detected_val:.2f}/kWh (actual: RD$ {current_cepm:.2f}/kWh)."
                conn.execute("""
                    INSERT INTO rate_watcher_alerts (utility_code, utility_name, source_url, detected_rate, current_rate, summary, status, detected_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """, ("cepm", "CEPM Punta Cana / Bavaro", "https://cepm.com.do/en/electricity-rate/", detected_val, current_cepm, msg, scan_time))
                findings.append({"utility": "cepm", "detected_rate": detected_val, "summary": msg})
    except Exception as e:
        findings.append({"utility": "cepm", "error": str(e)[:120]})

    # 2. Check SIE.GOB.DO regulatory resolutions page for new tariff resolution announcements
    try:
        sie_html = fetch_url_text("https://www.sie.gob.do/")
        sie_clean = re.sub(r"<[^>]+>", " ", sie_html)
        res_matches = re.findall(r"(SIE-[0-9]{3,4}-202[6-9]-TF)", sie_clean, flags=re.IGNORECASE)
        if res_matches:
            latest_res = res_matches[0].upper()
            prev_row = conn.execute("SELECT value FROM watcher_state WHERE key = 'last_sie_resolution'").fetchone()
            prev_res = prev_row["value"] if prev_row else ""
            if latest_res != prev_res:
                conn.execute("INSERT OR REPLACE INTO watcher_state (key, value) VALUES ('last_sie_resolution', ?)", (latest_res,))
                msg = f"Nueva resolucion tarifaria detectada en SIE.GOB.DO: {latest_res}. Verificar pliego vigente."
                conn.execute("""
                    INSERT INTO rate_watcher_alerts (utility_code, utility_name, source_url, detected_rate, current_rate, summary, status, detected_at)
                    VALUES (?, ?, ?, NULL, NULL, ?, 'pending', ?)
                """, ("edenorte", "SIE.GOB.DO (Resolucion Nacional)", "https://www.sie.gob.do/", msg, scan_time))
                findings.append({"utility": "sie", "resolution": latest_res, "summary": msg})
    except Exception as e:
        findings.append({"utility": "sie", "error": str(e)[:120]})

    conn.execute("INSERT OR REPLACE INTO watcher_state (key, value) VALUES ('last_scan_at', ?)", (scan_time,))
    conn.commit()
    conn.close()
    return {"scanned_at": scan_time, "findings": findings}

async def periodic_rate_watcher():
    await asyncio.sleep(20)
    while True:
        try:
            await asyncio.to_thread(run_rate_watcher_scan)
        except Exception:
            pass
        await asyncio.sleep(86400)  # Run once every 24 hours

@app.on_event("startup")
async def on_startup():
    asyncio.create_task(periodic_rate_watcher())

# --- PYDANTIC MODELS ---
class TelemetryIn(BaseModel):
    device_id: str = "DEV_001"
    delta_kwh: float = 0.0
    total_kwh: Optional[float] = None
    active_watts: float = 0.0
    voltage: float = 120.5

class SetupIn(BaseModel):
    client_name: Optional[str] = None
    utility_code: Optional[str] = None
    auto_gps: Optional[bool] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    reset_day: Optional[int] = None
    monthly_budget_rd: Optional[float] = None
    installer_name: Optional[str] = None
    installer_whatsapp: Optional[str] = None

class TariffUpdateIn(BaseModel):
    pin: str
    utility_code: str
    fixed_charge: float
    tier1_max: float = 200.0
    tier1_rate: float = 5.97
    tier2_max: float = 300.0
    tier2_rate: float = 8.51
    tier3_max: float = 700.0
    tier3_rate: float = 13.83
    cliff_kwh: float = 700.0
    cliff_rate: float = 14.04
    flat_rate: float = 22.90
    default_budget_rd: float = 6000.0

class WatcherActionIn(BaseModel):
    pin: str
    alert_id: int
    action: str  # "approve" or "dismiss"

# --- ROUTES ---
@app.get("/")
def root():
    return {
        "service": "TARIFAVIVO API",
        "version": "3.2.0",
        "utilities_supported": list(DEFAULT_TARIFFS.keys()),
        "rate_watcher": "active (daily automatic check on cepm.com.do & sie.gob.do)"
    }
import struct, zlib
from fastapi.responses import Response, JSONResponse
def _build_tarifavivo_png(size: int = 192) -> bytes:
    bg = (16, 185, 129, 255)
    bolt = (250, 204, 21, 255)
    poly = [
        (0.54, 0.14), (0.24, 0.56), (0.48, 0.56),
        (0.44, 0.86), (0.76, 0.44), (0.52, 0.44)
    ]

    def in_poly(x: float, y: float) -> bool:
        inside = False
        j = len(poly) - 1
        for i in range(len(poly)):
            xi, yi = poly[i]
            xj, yj = poly[j]
            if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-9) + xi):
                inside = not inside
            j = i
        return inside

    raw = bytearray()
    for py in range(size):
        raw.append(0)
        ny = (py + 0.5) / size
        for px in range(size):
            nx = (px + 0.5) / size
            raw.extend(bolt if in_poly(nx, ny) else bg)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")

@app.get("/apple-touch-icon.png")
@app.get("/icon-192.png")
def get_app_icon():
    return Response(content=_build_tarifavivo_png(192), media_type="image/png")

@app.get("/manifest.webmanifest")
def get_manifest():
    return JSONResponse({
        "name": "TARIFAVIVO | Monitor Eléctrico RD",
        "short_name": "TARIFAVIVO",
        "start_url": "/app",
        "display": "standalone",
        "background_color": "#0b1120",
        "theme_color": "#10b981",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"}
        ]
    })
@app.get("/app")
def serve_app():
    if os.path.exists("app.html"):
        return FileResponse("app.html", media_type="text/html")
    return JSONResponse({"error": "app.html not found"}, status_code=404)

@app.get("/api/v1/tariffs")
def api_get_tariffs():
    return {"tariffs": get_all_tariffs()}

@app.post("/api/v1/admin/tariffs")
def api_update_tariff(payload: TariffUpdateIn):
    if payload.pin.strip() != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="PIN incorrecto")
    code = payload.utility_code.strip().lower()
    tariffs = get_all_tariffs()
    if code not in tariffs:
        raise HTTPException(status_code=404, detail="Distribuidora no encontrada")

    t = tariffs[code]
    t["fixed_charge"] = round(float(payload.fixed_charge), 2)
    if t["type"] == "flat":
        t["flat_rate"] = round(float(payload.flat_rate), 2)
        t["default_budget_rd"] = round(float(payload.default_budget_rd), 2)
    else:
        t["tier1_max"] = float(payload.tier1_max)
        t["tier1_rate"] = round(float(payload.tier1_rate), 2)
        t["tier2_max"] = float(payload.tier2_max)
        t["tier2_rate"] = round(float(payload.tier2_rate), 2)
        t["tier3_max"] = float(payload.tier3_max)
        t["tier3_rate"] = round(float(payload.tier3_rate), 2)
        t["cliff_kwh"] = float(payload.cliff_kwh)
        t["cliff_rate"] = round(float(payload.cliff_rate), 2)
    t["updated_at"] = now_ast_str()

    conn = get_db()
    conn.execute("UPDATE tariffs SET data_json = ?, updated_at = ? WHERE code = ?", (json.dumps(t), t["updated_at"], code))
    conn.commit()
    conn.close()
    return {"status": "ok", "tariff": t}

@app.get("/api/v1/admin/watcher")
def api_get_watcher_status(pin: str = ""):
    if pin.strip() != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="PIN incorrecto")
    conn = get_db()
    scan_row = conn.execute("SELECT value FROM watcher_state WHERE key = 'last_scan_at'").fetchone()
    alerts = conn.execute("SELECT * FROM rate_watcher_alerts WHERE status = 'pending' ORDER BY id DESC LIMIT 10").fetchall()
    conn.close()
    return {
        "last_scan_at": scan_row["value"] if scan_row else "Pendiente",
        "pending_alerts": [dict(a) for a in alerts]
    }

@app.post("/api/v1/admin/watcher/scan")
def api_trigger_watcher_scan(pin: str = ""):
    if pin.strip() != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="PIN incorrecto")
    result = run_rate_watcher_scan()
    return {"status": "ok", "result": result}

@app.post("/api/v1/admin/watcher/resolve")
def api_resolve_watcher_alert(payload: WatcherActionIn):
    if payload.pin.strip() != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="PIN incorrecto")
    conn = get_db()
    alert = conn.execute("SELECT * FROM rate_watcher_alerts WHERE id = ?", (payload.alert_id,)).fetchone()
    if not alert:
        conn.close()
        raise HTTPException(status_code=404, detail="Alerta no encontrada")

    if payload.action == "approve" and alert["detected_rate"] is not None:
        ucode = alert["utility_code"]
        tariffs = get_all_tariffs()
        if ucode in tariffs:
            t = tariffs[ucode]
            if t["type"] == "flat":
                t["flat_rate"] = round(float(alert["detected_rate"]), 2)
            t["updated_at"] = now_ast_str()
            conn.execute("UPDATE tariffs SET data_json = ?, updated_at = ? WHERE code = ?", (json.dumps(t), t["updated_at"], ucode))
        conn.execute("UPDATE rate_watcher_alerts SET status = 'approved' WHERE id = ?", (payload.alert_id,))
    else:
        conn.execute("UPDATE rate_watcher_alerts SET status = 'dismissed' WHERE id = ?", (payload.alert_id,))

    conn.commit()
    conn.close()
    return {"status": "ok"}

@app.get("/api/v1/dashboard/{device_id}")
def get_dashboard(device_id: str, pin: str = ""):
    conn = get_db()
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    if row:
        req_pin = (row["viewer_pin"] or "").strip() if "viewer_pin" in row.keys() else ""
        if req_pin and pin.strip() != req_pin and pin.strip() != ADMIN_PIN:
            conn.close()
            raise HTTPException(status_code=401, detail="PIN requerido para ver este medidor")
    if not row:
        today_str = datetime.now(AST_TZ).strftime("%Y-%m-%d")
        month_str = datetime.now(AST_TZ).strftime("%Y-%m")
        conn.execute("""
            INSERT INTO devices (
                device_id, client_name, utility_code, auto_gps, lat, lon,
                reset_day, last_reset_month, monthly_budget_rd,
                cycle_kwh, today_kwh, today_date, active_watts, voltage, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (device_id, "Cliente Piloto", "edenorte", 1, 19.4517, -70.6970, 15, month_str, 6000.0, 0.0, 0.0, today_str, 0.0, 120.5, now_ast_str()))
        conn.commit()
        row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()

    check_and_roll_cycles(conn, row)
    conn.commit()
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    hist_rows = conn.execute("SELECT * FROM cycle_history WHERE device_id = ? ORDER BY id DESC LIMIT 24", (device_id,)).fetchall()
    conn.close()

    tariffs = get_all_tariffs()
    ucode = row["utility_code"] if row["utility_code"] in tariffs else "edenorte"
    tariff = tariffs[ucode]

    cycle_kwh = float(row["cycle_kwh"] or 0.0)
    today_kwh = float(row["today_kwh"] or 0.0)
    voltage = float(row["voltage"] or 120.5)
    watts = float(row["active_watts"] or 0.0)
    budget_rd = float(row["monthly_budget_rd"] or tariff.get("default_budget_rd", 6000.0))

    cycle_bill = calculate_bill(cycle_kwh, tariff)
    today_bill = calculate_bill(today_kwh, tariff)
    grid_active = voltage >= 85.0

    return {
        "device_id": device_id,
        "client_name": row["client_name"],
        "utility_code": ucode,
        "utility_name": tariff["name"],
        "utility_type": tariff["type"],
        "auto_gps": bool(row["auto_gps"]),
        "lat": row["lat"],
        "lon": row["lon"],
        "installer_name": (row["installer_name"] or "Soporte Técnico") if "installer_name" in row.keys() else "Soporte Técnico",
        "installer_whatsapp": (row["installer_whatsapp"] or "") if "installer_whatsapp" in row.keys() else "",
        "reset_day": int(row["reset_day"] or 15),
        "monthly_budget_rd": budget_rd,
        "grid_active": grid_active,
        "voltage": round(voltage, 1),
        "active_watts": round(watts, 1),
        "today_kwh": round(today_kwh, 2),
        "today_rd": today_bill["total_rd"],
        "cycle_kwh": round(cycle_kwh, 2),
        "cycle_rd": cycle_bill["total_rd"],
        "effective_rate": cycle_bill["effective_rate"],
        "cliff_kwh": float(tariff.get("cliff_kwh", 700.0)),
        "cliff_triggered": cycle_bill["cliff_triggered"],
        "tariff": tariff,
        "history": [dict(h) for h in hist_rows],
        "updated_at": row["updated_at"] or now_ast_str()
    }

@app.post("/api/v1/setup/{device_id}")
def setup_device(device_id: str, payload: SetupIn):
    get_dashboard(device_id)
    conn = get_db()
    
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (device_id,)).fetchone()
    tariffs = get_all_tariffs()

    client_name = payload.client_name.strip() if payload.client_name else row["client_name"]
    auto_gps = int(payload.auto_gps) if payload.auto_gps is not None else int(row["auto_gps"])
    lat = float(payload.lat) if payload.lat is not None else float(row["lat"])
    lon = float(payload.lon) if payload.lon is not None else float(row["lon"])
    reset_day = max(1, min(28, int(payload.reset_day))) if payload.reset_day is not None else int(row["reset_day"])

    if auto_gps:
        ucode = detect_utility_from_gps(lat, lon)
    else:
        ucode = payload.utility_code.strip().lower() if payload.utility_code else row["utility_code"]
        if ucode not in tariffs:
            ucode = "edenorte"

    budget_rd = float(payload.monthly_budget_rd) if payload.monthly_budget_rd is not None else float(row["monthly_budget_rd"])
    inst_name = payload.installer_name.strip() if payload.installer_name is not None and payload.installer_name.strip() else (row["installer_name"] or "Soporte Técnico")
    inst_wa = re.sub(r"\D", "", payload.installer_whatsapp) if payload.installer_whatsapp is not None else (row["installer_whatsapp"] or "")

    conn.execute("""
        UPDATE devices
        SET client_name = ?, utility_code = ?, auto_gps = ?, lat = ?, lon = ?,
            reset_day = ?, monthly_budget_rd = ?, installer_name = ?, installer_whatsapp = ?, updated_at = ?
        WHERE device_id = ?
    """, (client_name, ucode, auto_gps, lat, lon, reset_day, budget_rd, inst_name, inst_wa, now_ast_str(), device_id))
    conn.commit()
    conn.close()
    return get_dashboard(device_id)
import time
from collections import defaultdict
from google import genai
from google.genai import types

AI_RATE_LIMIT = defaultdict(list)

class AskAiIn(BaseModel):
    question: str
    device_id: Optional[str] = "DEMO_001"
    lang: Optional[str] = "es"

TARIFAVIVO_SALES_PROMPT = """
Eres el asistente oficial de TARIFAVIVO en República Dominicana. Responde de forma clara, breve y amable (máximo 3-4 oraciones) en el idioma del usuario (español o inglés).

Datos oficiales de TARIFAVIVO:
- Qué es: Monitor eléctrico en tiempo real con pantalla táctil de 4.3 pulgadas para la pared/sala + sensor en el panel eléctrico + app móvil (requiere Wi-Fi 2.4 GHz en el hogar).
- Cobertura nacional: Funciona en toda la República Dominicana, incluyendo las redes de Edenorte, Edesur, Edeeste y demás distribuidoras eléctricas del país.
- Cómo ayuda a ahorrar: Calcula el consumo en RD$ y kWh en vivo según los tramos tarifarios vigentes y avisa antes de cruzar el umbral de los 700 kWh mensuales donde se pierde el subsidio y sube el costo por kWh.
- Instalación: La instala un técnico electricista certificado en menos de 30 minutos usando sensores no invasivos (pinzas CT) sin cortar cables principales.
- Cotizaciones y compras: Para precios exactos, disponibilidad e instalación en su zona, invite al usuario a presionar el botón verde de WhatsApp justo debajo para hablar con ventas (+1 849-545-7219).

Reglas estrictas:
- Nunca inventes precios exactos en RD$ ni USD si no están en este texto; remite al botón de WhatsApp para cotizar.
- Nunca des instrucciones para manipular cables eléctricos vivos; recomienda siempre instalación por técnico autorizado.
"""

@app.post("/api/v1/ask-ai")
def ask_ai(payload: AskAiIn, request: Request):
    q = (payload.question or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="Pregunta vacía")
    q = q[:400]

    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    AI_RATE_LIMIT[client_ip] = [t for t in AI_RATE_LIMIT[client_ip] if now - t < 60]
    if len(AI_RATE_LIMIT[client_ip]) >= 8:
        raise HTTPException(status_code=429, detail="Demasiadas consultas, intenta en 1 minuto.")
    AI_RATE_LIMIT[client_ip].append(now)

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="Asistente IA no configurado aún.")

    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model="gemini-3.8-flash",
            contents=q,
            config=types.GenerateContentConfig(
                system_instruction=TARIFAVIVO_SALES_PROMPT,
                max_output_tokens=800,
                thinking_config=types.ThinkingConfig(thinking_level="low"),
            ),
        )
        return {"answer": (resp.text or "").strip()}
    except Exception:
        raise HTTPException(
            status_code=502,
            detail="El asistente IA está ocupado en este momento. Por favor contáctanos directo por WhatsApp abajo.",
        )
@app.post("/api/v1/telemetry")
def post_telemetry(payload: TelemetryIn):
    get_dashboard(payload.device_id)
    conn = get_db()
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (payload.device_id,)).fetchone()
    check_and_roll_cycles(conn, row)
    row = conn.execute("SELECT * FROM devices WHERE device_id = ?", (payload.device_id,)).fetchone()

    voltage = float(payload.voltage)
    grid_active = voltage >= 85.0
    cycle_kwh = float(row["cycle_kwh"] or 0.0)
    today_kwh = float(row["today_kwh"] or 0.0)

    if grid_active:
        if payload.total_kwh is not None:
            cycle_kwh = max(0.0, float(payload.total_kwh))
        else:
            delta = max(0.0, float(payload.delta_kwh))
            cycle_kwh += delta
            today_kwh += delta

    conn.execute("""
        UPDATE devices
        SET cycle_kwh = ?, today_kwh = ?, active_watts = ?, voltage = ?, updated_at = ?
        WHERE device_id = ?
    """, (round(cycle_kwh, 3), round(today_kwh, 3), round(float(payload.active_watts), 1), round(voltage, 1), now_ast_str(), payload.device_id))
    conn.commit()
    conn.close()
    return get_dashboard(payload.device_id)

@app.post("/api/v1/simulate/{device_id}")
def simulate_usage(device_id: str, delta_kwh: float = 15.0):
    return post_telemetry(TelemetryIn(device_id=device_id, delta_kwh=delta_kwh, active_watts=1850.0, voltage=120.5))

@app.post("/api/v1/demo/{device_id}")
def set_demo_state(device_id: str, cycle_kwh: float = 120.0, today_kwh: float = 12.0, voltage: float = 120.5, active_watts: float = 1450.0):
    get_dashboard(device_id)
    conn = get_db()
    conn.execute("""
        UPDATE devices
        SET cycle_kwh = ?, today_kwh = ?, voltage = ?, active_watts = ?, updated_at = ?
        WHERE device_id = ?
    """, (round(cycle_kwh, 2), round(today_kwh, 2), round(voltage, 1), round(active_watts, 1), now_ast_str(), device_id))
    conn.commit()
    conn.close()
    return get_dashboard(device_id)

@app.post("/api/v1/reset/{device_id}")
def manual_reset_cycle(device_id: str, pin: str = ""):
    if pin.strip() != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="PIN incorrecto")
    dash = get_dashboard(device_id)
    conn = get_db()
    if dash["cycle_kwh"] > 0.01:
        conn.execute("""
            INSERT INTO cycle_history (device_id, utility_code, period_label, total_kwh, total_rd, closed_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (device_id, dash["utility_code"], f"Cierre Manual ({datetime.now(AST_TZ).strftime('%Y-%m-%d')})", dash["cycle_kwh"], dash["cycle_rd"], now_ast_str()))
    conn.execute("""
        UPDATE devices
        SET cycle_kwh = 0.0, today_kwh = 0.0, active_watts = 420.0, voltage = 120.5, updated_at = ?
        WHERE device_id = ?
    """, (now_ast_str(), device_id))
    conn.commit()
    conn.close()
    return get_dashboard(device_id)
@app.get("/api/v1/status/{device_id}")
async def get_device_status_compat(device_id: str, pin: str = ""):
    data = get_dashboard(device_id, pin)
    if isinstance(data, dict):
        data["today_pesos"] = data.get("today_rd", data.get("today_pesos", 0.0))
        data["cycle_pesos"] = data.get("cycle_rd", data.get("cycle_pesos", 0.0))
        data["power_watts"] = data.get("active_watts", data.get("power_watts", 0.0))
        data["utility_display"] = data.get("utility_name", data.get("utility_display", "Edenorte Dominicana"))
        data["is_flat_rate"] = (data.get("utility_type") == "flat") or bool(data.get("is_flat_rate", False))
        data["inverter_mode"] = (data.get("grid_active") is False)
    return data

@app.get("/api/v1/history/{device_id}")
def get_device_history_compat(device_id: str):
    data = get_dashboard(device_id)
    raw_cycles = data.get("history", []) if isinstance(data, dict) else []
    default_util = data.get("utility_name", "Edenorte") if isinstance(data, dict) else "Edenorte"
    cycles = []
    for c in raw_cycles:
        if isinstance(c, dict):
            item = dict(c)
            item["utility"] = c.get("utility") or c.get("utility_name") or c.get("utility_code") or default_util
            item["total_pesos"] = c.get("total_pesos") or c.get("total_rd") or c.get("cycle_rd", 0.0)
            cycles.append(item)
    return {"device_id": device_id, "cycles": cycles}
import base64
from fastapi.responses import Response

_ICON_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAALQAAAC0CAYAAAA9zQYyAAAD+ElEQVR4nO3c7W0cNxiF0TeBCwhgIFWmifTgZtKSgdSQ/HCMfMnycoYckpfnVDCQnr0iB1j98NNvv/5REOLH2Q8APQmaKIImiqCJImiiCJoogiaKoIkiaKIImiiCJoqgiSJoogiaKIImiqCJImiiCJoogiaKoIkiaKIImiiCJoqgF/X546f6/PHT7MfYjqAX9DXkn3//ZfKT7EfQi7HK9wh6Udb5GkEvxDrfJ+hFiLkPQS9AzP0ImiiCnsw69yXoib4Vszcc1wl6Ess8hqAnEPM4giaKoB9mnccS9INeidmF8B5BP8QyP0PQDxDzcwRNFEEPZp2fJeiBWmN2IbxP0INY5jkETRRBD2Cd5xF0Z2KeS9AdiXk+QXdyN2ZvOPoQNFEE3YGjxjoEfZOY1yLoG8S8HkFf1DNmF8J+BE0UQV/gqLEuQTcS89oE3UDM6xM0UQT9olHr7A1HX4J+gaPGPgT9HWLei6DfIeb9CJoogv6GJ9bZhbA/Qb/BUWNfgv4PMe9N0EQR9D9Y5/0J+i9Px+xCOIagyzInOT5oMWc5PmiyHB20dc5zbNBiznRk0LNj9oZjnOOCnh0zY32Y/QAn2u1DtdNflKMWereQVrBTzFUHBS3mdrvFXHVI0GI+xxFB027Hda46IGjr3G7XmKvCgxZzu51jrgoOWsztdo+5KjRoMZ8rMmjaJaxzVWDQ1rldSsxVYUGLuV1SzFVBQYu5XVrMVSFBi5mvIoKmXeI6VwUEbZ3bpcZctXnQYm6XHHPVxkGLuV16zFUbBw1v2TJo69zuhHWu2jBoMbc7JeaqDb8ku9svZ/YHcLef113bLTS8R9ADWefnCTrUiTFXCTrSqTFXCTrOyTFXCXqY2efnUwk6yOnrXCXoGGL+QtABxPw3QQ/w5PlZzP8maKIIemPW+f8EvSkxv03QnT1xfhbztwl6M2J+n6CJIuiNWOfvE3RHI8/PYn6NoDcg5tcJenFibiNoogi6kxHnZ+vcTtCLEvM1gl6QmK8T9GLEfI+gO/D9wXUIeiHW+T5BL0LMfQh6AWLuR9CTibkvQd/kQrgWQU9knfsT9CRiHkPQE4h5HEHfcOX8LOaxBE0UQT/IOo8n6IeI+RmCvqjl/Czm5wiaKIIezDo/S9ADifl5gr7glfOzmOcQ9ABinkfQRBF0Z9Z5LkE3eu/8LOb5BN2JmNcg6A7EvA5BE0XQDd46P1vntQj6BjGvR9AXiXlNgr5AzOsS9Iv8/409CLqRdV6boF/wdZ3FvL4Psx9gB0Leh4UmiqCJImiiCJoogiaKoIkiaKIImiiCJoqgiSJoogiaKIImiqCJImiiCJoogiaKoIkiaKIImiiCJoqgifIn+C7pSASNnbEAAAAASUVORK5CYII="
)

@app.get("/icon.png")
def get_app_icon():
    return Response(content=_ICON_PNG, media_type="image/png")
