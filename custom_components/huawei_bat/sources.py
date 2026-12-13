"""Only inspect the Home Assistant registry; never connect to a device."""
from homeassistant.helpers import entity_registry as er
from .model import discover


def registry_sources(hass):
    registry = er.async_get(hass)
    entries = {e.entity_id: e for e in registry.entities.values()
               if e.platform == 'huawei_solar' and e.entity_id.startswith('sensor.')}
    return registry, entries, discover((e.entity_id, e.unique_id) for e in entries.values())


def slot_key(slot):
    return f'{slot[0]}|{slot[1]}|{slot[2]}'
