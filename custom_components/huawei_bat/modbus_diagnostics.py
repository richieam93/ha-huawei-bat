"""Explicit one-shot diagnostic of the upstream client, never opens a connection.
No guessed register reads, no monkey-patching, no writes or automatic polls.
"""
import asyncio
import logging
import time
from importlib import import_module, metadata

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def runtime_devices(entries):
    """Only the observed upstream device_datas interface; fail closed on changes."""
    devices = []
    for entry in entries:
        if getattr(entry.state, 'value', None) != 'loaded':
            continue
        data = getattr(entry, 'runtime_data', None)
        if not isinstance(data, dict):
            continue
        for item in data.get('device_datas', []):
            dev = getattr(item, 'device', None)
            sn = getattr(dev, 'serial_number', None)
            if isinstance(sn, str) and callable(getattr(dev, 'batch_update', None)):
                devices.append((sn, dev))
    return devices


def cell_names(names):
    return sorted({v for k, v in vars(names).items() if not k.startswith('_')
                   and isinstance(v, str) and 'cell' in k.lower()
                   and ('volt' in k.lower() or 'voltage' in v.lower())})


def async_setup_diagnostics(hass):
    lock = asyncio.Lock()
    last_read = 0.0
    async def handle(call):
        nonlocal last_read
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if not user or not user.is_admin:
            raise HomeAssistantError('Administrator required for Modbus diagnostics')
        try:
            names = import_module('huawei_solar.register_names')
            libver = metadata.version('huawei-solar')
        except (ImportError, metadata.PackageNotFoundError):
            return {'status': 'huawei_library_unavailable'}
        devices = runtime_devices(hass.config_entries.async_entries('huawei_solar'))
        report = {'library_version':libver, 'devices':[{'inverter':sn,'model':str(getattr(dev,'model_name','unknown')), 'unit_id':getattr(dev,'unit_id',None)} for sn,dev in devices], 'cell_voltage_register_names':cell_names(names), 'status':'inventory_only', 'network_read':False}
        if not call.data.get('test_read', False):
            return report
        target = call.data.get('inverter')
        matches = [dev for sn, dev in devices if sn == target]
        if len(matches) != 1:
            report['status'] = 'select_exactly_one_detected_inverter'
            return report
        if lock.locked() or time.monotonic() - last_read < 60 and last_read:
            report['status'] = 'cooldown_60s'
            return report
        # Require a currently available source from the target before any additional read.
        from .sources import registry_sources
        _, entries, packs = registry_sources(hass)
        live = False
        for slot, fields in packs.items():
            if slot[0] != target:
                continue
            entity = fields.get('soc')
            if entity and entries[entity].disabled_by is None:
                state = hass.states.get(entity)
                if state is not None and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE) and not state.attributes.get('restored'):
                    live = True
                    break
        if not live:
            report['status'] = 'no_available_soc_retry_after_huawei_recovers'
            return report
        model_register = getattr(names, 'MODEL_NAME', None)
        if not isinstance(model_register, str):
            report['status'] = 'unsupported_library_api'
            return report
        async with lock:
            last_read = time.monotonic()
            report['network_read'] = True
            try:
                # Public high-level library API, reuses existing device/client and transport lock.
                result = await matches[0].batch_update([model_register])
                model = getattr(result.get(model_register), 'value', None)
                report['status'] = 'shared_read_ok' if isinstance(model, str) and model else 'unexpected_response'
                report['model_read'] = model if isinstance(model, str) else None
            except Exception as exc:
                report['status'] = 'shared_read_failed'
                report['error_type'] = type(exc).__name__
                _LOGGER.warning('Shared model read failed: %s', type(exc).__name__)
        return report

    import voluptuous as vol
    hass.services.async_register(DOMAIN, 'modbus_diagnostics', handle,
        schema=vol.Schema({vol.Optional('test_read',default=False):bool,vol.Optional('inverter'):str}),
        supports_response=SupportsResponse.ONLY)
