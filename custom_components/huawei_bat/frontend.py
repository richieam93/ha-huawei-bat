"""Register the bundled card without touching existing dashboard layouts."""
import logging
from pathlib import Path
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.helpers.event import async_call_later

_LOGGER = logging.getLogger(__name__)
PATH = '/huawei_bat_card/huawei-battery-monitor-card.js'
URL = PATH + '?v=0.3.0'

async def async_register_card(hass, entry):
    if not hass.data.get('huawei_bat_static_registered'):
        await hass.http.async_register_static_paths([StaticPathConfig(PATH, str(Path(__file__).parent / 'frontend' / 'huawei-battery-monitor-card.js'), False)])
        hass.data['huawei_bat_static_registered'] = True
    async def register(_now=None, attempts=0):
        lovelace = hass.data.get('lovelace')
        resources = getattr(lovelace, 'resources', None)
        if resources is None:
            add_extra_js_url(hass, URL)
            return
        if not getattr(resources, 'loaded', False):
            if attempts < 12:
                async def later(now):
                    await register(now, attempts + 1)
                entry.async_on_unload(async_call_later(hass, 5, later))
            else:
                add_extra_js_url(hass, URL)
            return
        try:
            if not hasattr(resources, 'async_create_item'):
                add_extra_js_url(hass, URL)
                return
            existing = next((r for r in resources.async_items() if r['url'].split('?')[0] == PATH), None)
            if existing is None:
                await resources.async_create_item({'res_type': 'module', 'url': URL})
            elif existing['url'] != URL:
                await resources.async_update_item(existing['id'], {'res_type': 'module', 'url': URL})
        except Exception:
            _LOGGER.warning('Lovelace resource registration unavailable; using frontend module', exc_info=True)
            add_extra_js_url(hass, URL)
    await register()
