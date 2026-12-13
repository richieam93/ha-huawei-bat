"""Experimental, administrator-triggered FC03 probe on the existing client.

No confirmed cell map exists. Responses are candidates only, never sensor data.
"""
import asyncio
from datetime import datetime, timezone
import math
import time

FIRST_ADDRESS = 38464
LAST_ADDRESS = 38559
WORDS = 16
COOLDOWN = 120
LOCK_WAIT_SECONDS = 20


def valid_address(address):
    return type(address) is int and FIRST_ADDRESS <= address <= LAST_ADDRESS - WORDS + 1


def assess_words(words, pack_voltages):
    """A plausible contiguous U16/mV pattern is NOT proof of cell identity."""
    if len(words) != WORDS or any(type(v) is not int or not 0 <= v <= 65535 for v in words):
        return {"status": "unexpected_response"}
    report = {"raw_registers": words, "status": "no_plausible_cell_pattern", "verified": False}
    if all(1500 <= value <= 4500 for value in words):
        total = sum(words) / 1000
        report.update(status="unverified_cell_candidate", candidate_values_mv=words,
                      candidate_sum_v=total, candidate_delta_mv=max(words)-min(words),
                      nearby_pack_voltages=[p for p in pack_voltages if abs(p["voltage_v"]-total) <= 1.0])
    return report


def unit_id(dev):
    return getattr(getattr(dev, "client", None), "unit_id", None)


def supports_raw_read(dev):
    client = getattr(dev, "client", None)
    return (isinstance(getattr(dev, "update_lock", None), asyncio.Lock)
            and type(unit_id(dev)) is int
            and asyncio.iscoroutinefunction(getattr(client, "read_holding_registers", None)))


async def probe_once(dev, address, pack_voltages, refresh_pack_voltages=None):
    report = {"start_address": address, "quantity": WORDS, "network_read": False, "verified": False}
    if not valid_address(address):
        return {**report, "status": "address_outside_experimental_range"}
    if not supports_raw_read(dev):
        return {**report, "status": "unsupported_shared_client_api"}
    if not pack_voltages or getattr(dev.client, "connected", None) is not True:
        return {**report, "status": "no_healthy_shared_connection"}
    # Wait for the upstream batch to finish; do not cancel the batch or
    # bypass its lock. Only the lock acquisition has this timeout.
    update_lock = dev.update_lock
    client = dev.client
    started = time.monotonic()
    try:
        async with asyncio.timeout(LOCK_WAIT_SECONDS):
            await update_lock.acquire()
    except TimeoutError:
        return {**report, "status": "upstream_lock_timeout",
                "lock_wait_seconds": round(time.monotonic() - started, 3)}
    try:
        report["lock_wait_seconds"] = round(time.monotonic() - started, 3)
        if refresh_pack_voltages is not None:
            pack_voltages = refresh_pack_voltages()
        if (getattr(dev, "update_lock", None) is not update_lock
                or getattr(dev, "client", None) is not client
                or not pack_voltages or getattr(client, "connected", None) is not True):
            return {**report, "status": "no_healthy_shared_connection"}
        report["network_read"] = True
        report["requested_at"] = datetime.now(timezone.utc).isoformat()
        try:
            # Same existing client, same unit id, same upstream update lock.
            # tmodbus manages its own shared transport serialization and cooldown.
            # No client creation, connect, login, write or direct transport calls.
            response = await client.read_holding_registers(start_address=address, quantity=WORDS)
            raw = getattr(response, "registers", response)
            words = list(raw)
        except Exception as exc:
            report.update(status="read_failed", error_type=type(exc).__name__)
            for attr in ("error_code", "modbus_exception_code"):
                code = getattr(exc, attr, None)
                if isinstance(code, int):
                    report["modbus_exception_code"] = int(code)
                    break
            return report
        report["received_at"] = datetime.now(timezone.utc).isoformat()
        return {**report, **assess_words(words, pack_voltages)}
    finally:
        update_lock.release()


def current_pack_voltages(hass, inverter):
    from .sources import registry_sources
    _, entries, packs = registry_sources(hass)
    now = datetime.now(timezone.utc)
    found = []
    for slot, fields in packs.items():
        if slot[0] != inverter:
            continue
        entity = fields.get("voltage")
        if not entity or entries[entity].disabled_by is not None:
            continue
        state = hass.states.get(entity)
        if state is None or state.attributes.get("restored") or state.attributes.get("unit_of_measurement") != "V":
            continue
        updated = getattr(state, "last_reported", None) or state.last_updated
        if not 0 <= (now - updated).total_seconds() <= 300:
            continue
        try:
            value = float(state.state)
        except (ValueError, TypeError):
            continue
        if math.isfinite(value) and 24 <= value <= 72:
            found.append({"tower":slot[1], "pack":slot[2], "voltage_v":value,
                          "reported_at":updated.isoformat()})
    return found


def async_setup_cell_probe(hass):
    import voluptuous as vol
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import HomeAssistantError
    from .const import DOMAIN
    from .modbus_diagnostics import runtime_devices

    lock = asyncio.Lock()
    last_read = None

    async def handle(call):
        nonlocal last_read
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if not user or not user.is_admin:
            raise HomeAssistantError("Administrator required for cell probe")
        devices = [(sn, dev) for sn, dev in runtime_devices(hass.config_entries.async_entries("huawei_solar"))
                   if str(getattr(dev, "model_name", "")).startswith("SUN2000")]
        report = {"status": "inventory_only", "verified": False, "network_read": False,
                  "candidate_range": [FIRST_ADDRESS, LAST_ADDRESS],
                  "devices": [{"inverter": sn, "unit_id": unit_id(dev),
                               "model": str(dev.model_name), "api_supported": supports_raw_read(dev),
                               "connected": getattr(getattr(dev, "client", None), "connected", None) is True,
                               "pack_voltages": current_pack_voltages(hass, sn)} for sn,dev in devices]}
        if not call.data.get("test_read", False):
            return report
        # Require a selected inverter; no implicit choice or mass scan.
        target = call.data.get("inverter")
        matches = [(sn,dev) for sn,dev in devices if sn == target]
        if len(matches) != 1:
            return {**report, "status": "select_exactly_one_inverter"}
        if lock.locked() or (last_read is not None and time.monotonic()-last_read < COOLDOWN):
            return {**report, "status":"cooldown_120s"}
        async with lock:
            sn,dev = matches[0]
            result = await probe_once(dev, call.data.get("start_address", FIRST_ADDRESS),
                                      current_pack_voltages(hass, sn),
                                      refresh_pack_voltages=lambda: current_pack_voltages(hass, sn))
            if result["network_read"]:
                last_read = time.monotonic()
            return {**report, "selected_inverter": sn, **result}

    hass.services.async_register(DOMAIN, "cell_probe", handle,
        schema=vol.Schema({vol.Optional("test_read",default=False):bool,
                           vol.Optional("inverter"):str,
                           vol.Optional("start_address",default=FIRST_ADDRESS):vol.All(int,vol.Range(min=FIRST_ADDRESS,max=LAST_ADDRESS-WORDS+1))}),
        supports_response=SupportsResponse.ONLY)
