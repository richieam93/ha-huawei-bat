"""Pure functions. Unique-ID convention verified against v0.8 entity export."""
import math
import re

PACK = re.compile(r"^(.+)_storage_unit_(\d+)_battery_pack_(\d+)_(.+)$")
FIELDS = {
    "serial_number": "serial_number", "firmware_version": "firmware_version",
    "working_status": "working_status", "state_of_capacity": "soc",
    "voltage": "voltage", "current": "current", "charge_discharge_power": "power",
    "minimum_temperature": "temperature_min", "maximum_temperature": "temperature_max",
    "soh_calibration_status": "soh_calibration_status", "total_charge": "total_charge",
    "total_discharge": "total_discharge",
}

def discover(entries):
    """Map inverter/tower/slot to existing registered sensor IDs (not names)."""
    packs = {}
    for entity_id, unique_id in entries:
        if not entity_id.startswith("sensor.") or not isinstance(unique_id, str):
            continue
        match = PACK.fullmatch(unique_id)
        if not match:
            continue
        inverter, tower, pack, suffix = match.groups()
        if suffix in FIELDS:
            packs.setdefault((inverter, int(tower), int(pack)), {})[FIELDS[suffix]] = entity_id
    return packs

def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None

def serial(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9-]{5,64}", value) or value.lower() in {"unknown", "unavailable", "none", "null"} or set(value) <= {"0", "-"}:
        return None
    return value

def spread(low, high):
    low, high = number(low), number(high)
    if low is None or high is None or high < low:
        return None
    return round(high-low, 2)
