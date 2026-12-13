"""Read-only companion to Huawei Solar."""
import logging
from homeassistant.const import Platform
from .const import DOMAIN
from .history import load_history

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
    return True

async def async_unload_entry(hass, entry):
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data.pop(DOMAIN, None)
    return ok
