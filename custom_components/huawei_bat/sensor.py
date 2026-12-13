"""No Modbus, no network clients, no calls to Huawei Solar private APIs."""
from datetime import timedelta
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass, SensorStateClass
from .sources import registry_sources, slot_key
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.core import callback
from .const import DOMAIN, NAME
from .model import number, serial, spread

# key: name, device class, unit, state class
METRICS = {
    "source_status": ("Datenquellenstatus", None, None, None),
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
        self.sources = {}

    @callback
    def refresh(self):
        _, self.sources, self.packs = registry_sources(self.hass)

    def read(self, slot, field):
        entity_id = self.packs.get(slot, {}).get(field)
        if not entity_id or self.sources[entity_id].disabled_by is not None:
            return None, None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable") or state.attributes.get("restored"):
            return None, None
        return state.state, state.attributes.get("unit_of_measurement")

    def source_status(self, slot, field):
        entity_id = self.packs.get(slot, {}).get(field)
        if not entity_id:
            return "missing"
        if self.sources[entity_id].disabled_by is not None:
            return "disabled"
        return "available" if self.value(slot, field) is not None else "unavailable"

    def slot_status(self, slot):
        fields = self.packs.get(slot, {})
        statuses = [self.source_status(slot, f) for f in fields]
        if not fields:
            return "no_sources"
        if "available" not in statuses:
            return "sources_disabled" if all(s == "disabled" for s in statuses) else "no_data"
        if self.value(slot, "serial_number") is None:
            return "identity_unconfirmed"
        return "partial" if any(s != "available" for s in statuses) else "available"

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
        _, self._attr_device_class, self._attr_native_unit_of_measurement, self._attr_state_class = METRICS[field]
        self._attr_translation_key = field
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{inverter}_{tower}_{pack}")}, name=f"LUNA {inverter} T{tower} P{pack}", manufacturer="Huawei", model="Battery pack monitor (slot)")
        self._attr_available = False

    @callback
    def refresh(self):
        fields = self.monitor.packs.get(self.slot, {})
        value = self.monitor.slot_status(self.slot) if self.field == "source_status" else self.monitor.value(self.slot, self.field)
        attrs = {"huawei_bat_slot": slot_key(self.slot), "huawei_bat_metric": self.field,
                 "inverter": self.slot[0], "tower": self.slot[1], "pack": self.slot[2],
                 "identity_confirmed": self.monitor.value(self.slot, "serial_number") is not None}
        if self.field == "source_status":
            attrs["sources"] = {f: self.monitor.source_status(self.slot, f) for f in sorted(fields)}
            attrs["registered_sources"] = len(fields)
            attrs["enabled_sources"] = sum(self.monitor.sources[e].disabled_by is None for e in fields.values())
            attrs["available_sources"] = sum(x == "available" for x in attrs["sources"].values())
        else:
            attrs["source_entity"] = fields.get(self.field)
            attrs["source_status"] = ("derived" if self.field == "temperature_spread" else self.monitor.source_status(self.slot, self.field))
        self._attr_extra_state_attributes = attrs
        self._attr_native_value = value
        self._attr_available = value is not None

class OverviewSensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_device_info = DeviceInfo(identifiers={(DOMAIN, "overview")}, name=NAME)

    def __init__(self, monitor, field, name):
        self.monitor, self.field = monitor, field
        self._attr_unique_id = f"overview_{field}"
        self._attr_translation_key = "overview_" + field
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
        elif self.field == "disabled_sources":
            self._attr_native_value = sum(self.monitor.sources[e].disabled_by is not None for fields in slots.values() for e in fields.values())
        elif self.field == "available_sources":
            self._attr_native_value = sum(self.monitor.source_status(s,f) == "available" for s, fields in slots.items() for f in fields)
        elif self.field == "unconfirmed":
            self._attr_native_value = len(slots)-len(confirmed) if slots else None
        else:
            self._attr_native_value = "data_available" if confirmed else ("no_pack_identity" if slots else "no_source_entities")
        self._attr_available = self._attr_native_value is not None

class HistoricalSensor(SensorEntity):
    """Imported diagnostic snapshot, identified by serial, not slot."""
    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "historical_delta"
    _attr_native_unit_of_measurement = "mV"
    _attr_icon = "mdi:chart-timeline-variant"

    def __init__(self, sn):
        self.sn = sn
        self._attr_unique_id = f"historical_{sn}_delta"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"historical_{sn}")}, name=f"LUNA Archiv {sn}", manufacturer="Huawei", model="Historical log (experimental)")

    @callback
    def refresh(self, record):
        cells = record.get("cells_mv")
        self._attr_native_value = max(cells) - min(cells) if cells else None
        self._attr_available = bool(record)
        self._attr_extra_state_attributes = {**record, "huawei_bat_metric": "historical_delta", "serial_number": self.sn, "historical": True}


async def async_setup_entry(hass, entry, async_add_entities):
    monitor = Monitor(hass)
    entities = {}
    historical = {}
    overview = [OverviewSensor(monitor, key, name) for key,name in (
        ("slots", "Registered pack slots"), ("confirmed", "Confirmed unique packs"),
        ("unconfirmed", "Unconfirmed slots"), ("source", "Source status"),
        ("disabled_sources", "Disabled sources"), ("available_sources", "Available sources"))]

    @callback
    def update(_now=None):
        monitor.refresh()
        new = []
        for slot, sources in monitor.packs.items():
            fields = set(sources) | {"source_status"}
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
        archive = hass.data.get(DOMAIN, {}).get("history", {})
        for sn, record in archive.items():
            if sn not in historical:
                historical[sn] = HistoricalSensor(sn)
                historical[sn].refresh(record)
                new.append(historical[sn])
            else:
                entity = historical[sn]
                entity.refresh(record)
                if entity.hass is not None and entity.entity_id is not None:
                    entity.async_write_ha_state()
        if new:
            async_add_entities(new)

    monitor.refresh()
    for sensor in overview:
        sensor.refresh()
    async_add_entities(overview)
    update()
    entry.async_on_unload(async_track_time_interval(hass, update, timedelta(seconds=10)))
