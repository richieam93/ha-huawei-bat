"""Read-only companion to Huawei Solar."""
import logging
from homeassistant.const import Platform
from .const import DOMAIN
from .history import load_history
from .frontend import async_register_card
from .modbus_diagnostics import async_setup_diagnostics
from .cell_probe import async_setup_cell_probe

PLATFORMS = [Platform.SENSOR]
_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass, entry):
    try:
        history = await hass.async_add_executor_job(load_history, hass.config.config_dir)
    except Exception as exc:
        _LOGGER.warning('Historical database could not be loaded: %s', type(exc).__name__)
        history = {}
    hass.data[DOMAIN] = {'history': history}
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_setup_diagnostics(hass)
    async_setup_cell_probe(hass)
    try:
        await async_register_card(hass, entry)
    except Exception:
        _LOGGER.exception("Card registration failed; battery monitoring remains active")
    return True

async def async_unload_entry(hass, entry):
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.services.async_remove(DOMAIN, "modbus_diagnostics")
        hass.services.async_remove(DOMAIN, "cell_probe")
        hass.data.pop(DOMAIN, None)
    return ok
