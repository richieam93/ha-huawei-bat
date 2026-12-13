"""No Modbus, no network clients, no calls to Huawei Solar private APIs."""
from datetime import timedelta
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.core import callback
from .const import DOMAIN, NAME
from .model import discover, number, serial, spread

# key: name, device class, unit, state class
METRICS = {
    "soc": ("SOC", SensorDeviceClass.BATTERY, "%", SensorStateClass.MEASUREMENT),
    "voltage": ("Pack voltage", SensorDeviceClass.VOLTAGE, "V", SensorStateClass.MEASUREMENT),
    "current": ("Pack current", SensorDeviceClass.CURRENT, "A", SensorStateClass.MEASUREMENT),
    "power": ("Pack power", SensorDeviceClass.POWER, "W", SensorStateClass.MEASUREMENT),
    "temperature_min": ("Minimum temperature", SensorDeviceClass.TEMPERATURE, "°C", SensorStateClass.MEASUREMENT),
    "temperature_max": ("Maximum temperature", SensorDeviceClass.TEMPERATURE, "°C", SensorStateClass.MEASUREMENT),
    "temperature_spread": ("Temperature spread", None, "°C", SensorStateClass.MEASUREMENT),
    "serial_number": ("Serial number", None, None, None),
    "firmware_version": ("Firmware", None, None, None),
    "working_status": ("Working status", None, None, None),
    "soh_calibration_status": ("SOH calibration status", None, None, None),
    "total_charge": ("Total charge", SensorDeviceClass.ENERGY, "kWh", None),
    "total_discharge": ("Total discharge", SensorDeviceClass.ENERGY, "kWh", None),
}
NUMERIC = {k for k,v in METRICS.items() if v[2] is not None}

class Monitor:
    def __init__(self, hass):
        self.hass = hass
        self.packs = {}

    @callback
    def refresh(self):
        registry = er.async_get(self.hass)
        self.packs = discover((e.entity_id, e.unique_id) for e in registry.entities.values()
                              if e.platform == "huawei_solar" and e.disabled_by is None)

    def read(self, slot, field):
        entity_id = self.packs.get(slot, {}).get(field)
        if not entity_id:
            return None, None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable") or state.attributes.get("restored"):
            return None, None
        return state.state, state.attributes.get("unit_of_measurement")

    def value(self, slot, field):
        if field == "serial_number":
            return serial(self.read(slot, field)[0])
        if field == "temperature_spread":
            return spread(self.value(slot, "temperature_min"), self.value(slot, "temperature_max"))
        value, unit = self.read(slot, field)
        if field not in NUMERIC:
            return value
        value = number(value)
        if value is None:
            return None
        expected = METRICS[field][2]
        # Never silently interpret unknown units. Normalize common HA unit conversions.
        if unit == expected:
            return value
        factors = {("kW", "W"): 1000, ("mV", "V"): .001, ("mA", "A"): .001, ("Wh", "kWh"): .001, ("MWh", "kWh"): 1000}
        if (unit, expected) in factors:
            return value * factors[(unit, expected)]
        if unit == "°F" and expected == "°C":
            return (value-32)*5/9
        return None

class PackSensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, monitor, slot, field):
        self.monitor, self.slot, self.field = monitor, slot, field
        inverter, tower, pack = slot
        self._attr_unique_id = f"{inverter}_tower_{tower}_pack_{pack}_{field}"
        self._attr_name, self._attr_device_class, self._attr_native_unit_of_measurement, self._attr_state_class = METRICS[field]
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{inverter}_{tower}_{pack}")}, name=f"LUNA {inverter} T{tower} P{pack}", manufacturer="Huawei", model="Battery pack monitor (slot)")
        self._attr_available = False

    @callback
    def refresh(self):
        value = self.monitor.value(self.slot, self.field)
        # A configured slot is not proof of a connected pack. Avoid stale metrics if identity is missing.
        if self.field != "serial_number" and self.monitor.value(self.slot, "serial_number") is None:
            value = None
        self._attr_native_value = value
        self._attr_available = value is not None

class OverviewSensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "overview")}, name=NAME)

    def __init__(self, monitor, field, name):
        self.monitor, self.field = monitor, field
        self._attr_unique_id = f"overview_{field}"
        self._attr_name = name
        self._attr_icon = "mdi:battery-multiple"

    @callback
    def refresh(self):
        slots = self.monitor.packs
        confirmed = {s: self.monitor.value(s, "serial_number") for s in slots}
        confirmed = {s: sn for s, sn in confirmed.items() if sn}
        if self.field == "slots":
            self._attr_native_value = len(slots)
        elif self.field == "confirmed":
            self._attr_native_value = len(set(confirmed.values())) if slots else None
        elif self.field == "unconfirmed":
            self._attr_native_value = len(slots)-len(confirmed) if slots else None
        else:
            self._attr_native_value = "data_available" if confirmed else ("no_pack_identity" if slots else "no_source_entities")
        self._attr_available = self._attr_native_value is not None

async def async_setup_entry(hass, entry, async_add_entities):
    monitor = Monitor(hass)
    entities = {}
    overview = [OverviewSensor(monitor, key, name) for key,name in (
        ("slots", "Registered pack slots"), ("confirmed", "Confirmed unique packs"),
        ("unconfirmed", "Unconfirmed slots"), ("source", "Source status"))]

    @callback
    def update(_now=None):
        monitor.refresh()
        new = []
        for slot, sources in monitor.packs.items():
            fields = set(sources)
            if {"temperature_min", "temperature_max"} <= fields:
                fields.add("temperature_spread")
            for field in sorted(fields):
                key = (slot, field)
                if key not in entities:
                    sensor = entities[key] = PackSensor(monitor, slot, field)
                    sensor.refresh()
                    new.append(sensor)
        for sensor in [*overview, *entities.values()]:
            sensor.refresh()
            if sensor.hass is not None and sensor.entity_id is not None:
                sensor.async_write_ha_state()
        if new:
            async_add_entities(new)

    monitor.refresh()
    for sensor in overview:
        sensor.refresh()
    async_add_entities(overview)
    update()
    entry.async_on_unload(async_track_time_interval(hass, update, timedelta(seconds=10)))
