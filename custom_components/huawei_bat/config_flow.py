"""Set up monitor and explicitly enable selected integration-disabled sources."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv, entity_registry as er
from .const import DOMAIN, NAME
from .sources import registry_sources, slot_key
from .history import import_file
import sqlite3
import zipfile

FIELD_LABELS = {
    'serial_number': 'Seriennummer / Serial number', 'voltage': 'Spannung / Voltage',
    'current': 'Strom / Current', 'power': 'Leistung / Power', 'soc': 'SOC',
    'temperature_min': 'Temperatur min.', 'temperature_max': 'Temperatur max.',
    'firmware_version': 'Firmware', 'working_status': 'Betriebsstatus / Status',
    'soh_calibration_status': 'SOH calibration', 'total_charge': 'Ladeenergie / Charged energy',
    'total_discharge': 'Entladeenergie / Discharged energy',
}

class HuaweiBatteryConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason='already_configured')
        if user_input is not None:
            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=NAME, data={})
        return self.async_show_form(step_id='user')

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return SourceOptionsFlow()


class SourceOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        return self.async_show_menu(step_id='init', menu_options=['sources', 'import_history'])

    async def async_step_import_history(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                count, history = await self.hass.async_add_executor_job(import_file, self.hass.config.config_dir, user_input['filename'])
            except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile, RuntimeError, EOFError):
                errors['base'] = 'import_failed'
            else:
                if DOMAIN in self.hass.data:
                    self.hass.data[DOMAIN]['history'] = history
                return self.async_show_form(step_id='import_done', data_schema=vol.Schema({}), description_placeholders={'count': str(count), 'packs': str(len(history))})
        return self.async_show_form(step_id='import_history', data_schema=vol.Schema({vol.Required('filename'): str}), errors=errors)

    async def async_step_import_done(self, user_input=None):
        return self.async_create_entry(title='', data=dict(self.config_entry.options))

    async def async_step_sources(self, user_input=None):
        registry, entries, packs = registry_sources(self.hass)
        slots = {slot_key(s): f'{s[0]} – T{s[1]} P{s[2]}' for s in sorted(packs)}
        count = sum(entries[e].disabled_by == er.RegistryEntryDisabler.INTEGRATION
                    for fields in packs.values() for e in fields.values())
        if user_input is not None:
            self._selected_slots = set(user_input.get('slots', []))
            self._selected_fields = set(user_input.get('fields', []))
            return await self.async_step_confirm()
        return self.async_show_form(step_id='sources', data_schema=vol.Schema({
            vol.Optional('slots', default=[]): cv.multi_select(slots),
            vol.Optional('fields', default=['serial_number', 'voltage', 'current', 'power', 'temperature_min', 'temperature_max']): cv.multi_select(FIELD_LABELS),
        }), description_placeholders={'slots': str(len(slots)), 'count': str(count)})

    async def async_step_confirm(self, user_input=None):
        registry, entries, packs = registry_sources(self.hass)
        eligible = sorted({e for s, fields in packs.items() if slot_key(s) in self._selected_slots
                           for field, e in fields.items() if field in self._selected_fields
                           and entries[e].disabled_by == er.RegistryEntryDisabler.INTEGRATION})
        if user_input is not None:
            if user_input.get('confirm'):
                for entity_id in eligible:
                    # Recheck ownership and disabler. Never override a user-disabled entity.
                    item = registry.async_get(entity_id)
                    if item and item.platform == 'huawei_solar' and item.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
                        registry.async_update_entity(entity_id, disabled_by=None)
            return self.async_create_entry(title='', data=dict(self.config_entry.options))
        return self.async_show_form(step_id='confirm', data_schema=vol.Schema({vol.Required('confirm', default=False): bool}),
                                    description_placeholders={'count': str(len(eligible))})
