"""Binary sensor entities for Ksenia Lares integration.

Provides binary sensors for zone-based contact/motion sensors and sirens.
Each sensor type maps to an appropriate HA device class for proper UI display.
"""

import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory

from .const import BINARY_ZONE_CATS, DOMAIN, ZONE_ALARM_ACTIVE, ZONE_TAMPER_ACTIVE
from .helpers import KseniaEntity, build_unique_id, get_entity_name, is_hidden_or_siren

_LOGGER = logging.getLogger(__name__)


# Map sensor_type to HA device class
_DEVICE_CLASS_MAP = {
    "door": BinarySensorDeviceClass.DOOR,
    "window": BinarySensorDeviceClass.WINDOW,
    "imov": BinarySensorDeviceClass.MOTION,
    "emov": BinarySensorDeviceClass.MOTION,
    "pmc": BinarySensorDeviceClass.OPENING,
    "smoke": BinarySensorDeviceClass.SMOKE,
    "seism": BinarySensorDeviceClass.VIBRATION,
    "siren": BinarySensorDeviceClass.SOUND,
    "thermo_output": BinarySensorDeviceClass.HEAT,
    "flood": BinarySensorDeviceClass.MOISTURE,
    "per": BinarySensorDeviceClass.OPENING,
}


def _hidden_output_sensor_type(switch: dict) -> str:
    """Classify a hidden (CNV=H) output for binary_sensor purposes.

    Hidden outputs are not directly controllable (see is_hidden_or_siren), but
    they aren't all sirens: CAT=THERMO outputs are heating/cooling actuators
    driven by a thermostat (e.g. an underfloor heating relay), and reporting
    them as BinarySensorDeviceClass.SOUND is misleading. Everything else
    hidden keeps the historical siren assumption.
    """
    if (switch.get("CAT") or "").upper() == "THERMO":
        return "thermo_output"
    return "siren"


def _discover_sirens(
    switches, ws_manager, device_info, base_id, async_add_entities, discovered_ids
):
    """Create binary sensor entities for hidden (siren/thermo output) switches.

    Returns the list of new entities added.
    """
    new_entities = []
    for switch in switches:
        sensor_type = _hidden_output_sensor_type(switch)
        unique_id = f"{sensor_type}_{switch.get('ID')}"
        if unique_id in discovered_ids:
            continue
        name = get_entity_name(switch, switch.get("ID"), "")
        if is_hidden_or_siren(switch, name):
            new_entities.append(
                KseniaSirenBinarySensorEntity(
                    ws_manager, switch, device_info, base_id, sensor_type=sensor_type
                )
            )
            discovered_ids.add(unique_id)

    if new_entities:
        _LOGGER.info("Discovered %d hidden output binary sensor(s)", len(new_entities))
        async_add_entities(new_entities, update_before_add=True)
    return new_entities


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up Ksenia Lares binary sensors.

    Creates binary sensor entities for zone-based contacts (door, window, pmc),
    motion sensors (imov, emov), and sirens.
    """
    try:
        ws_manager = hass.data[DOMAIN][config_entry.entry_id]["ws_manager"]
        device_info = hass.data[DOMAIN][config_entry.entry_id].get("device_info")
        base_id = hass.data[DOMAIN][config_entry.entry_id].get("mac") or ws_manager.ip
        entities = []

        # Add zone-based binary sensors
        zones = await ws_manager.getSensor("ZONES")
        _LOGGER.debug("Found %d zones, filtering for binary sensor types", len(zones))
        for zone in zones:
            cat = zone.get("CAT", "").upper()
            if cat in BINARY_ZONE_CATS:
                entities.append(
                    KseniaZoneBinarySensorEntity(
                        ws_manager, zone, cat.lower(), device_info, base_id
                    )
                )

        if entities:
            async_add_entities(entities, update_before_add=True)

        # Discover sirens from switches (initial + late-arriving via listener)
        discovered_ids: set[str] = set()
        switches = await ws_manager.getSwitches()
        if switches:
            _discover_sirens(
                switches, ws_manager, device_info, base_id, async_add_entities, discovered_ids
            )

        async def _on_switches_update(data_list):
            try:
                _discover_sirens(
                    data_list, ws_manager, device_info, base_id, async_add_entities, discovered_ids
                )
            except Exception as e:
                _LOGGER.debug("Error during siren binary sensor discovery: %s", e)

        ws_manager.register_listener("switches", _on_switches_update)

        updates = ws_manager.get_cached_data("STATUS_UPDATE")
        if (isinstance(updates, list) and updates) or any(
            "UA" in device for device in _peripherals(ws_manager)
        ):
            firmware = (device_info or {}).get("sw_version")
            async_add_entities(
                [KseniaFirmwareUpdateBinarySensor(ws_manager, firmware, device_info, base_id)]
            )

        total = len(entities) + len(discovered_ids)
        _LOGGER.info(
            "Binary sensor setup complete: %d zone + %d siren = %d total",
            len(entities),
            len(discovered_ids),
            total,
        )

    except Exception as e:
        _LOGGER.error("Error setting up binary sensors: %s", e, exc_info=True)


def _peripherals(ws_manager) -> list:
    """Bus devices (keypads, readers, sensors) that can report a firmware update."""
    return [
        device
        for key in ("BUS_UIS", "BUS_HAS")
        for device in list(ws_manager.get_cached_data(key) or [])
    ]


def _version_tuple(version) -> tuple | None:
    try:
        return tuple(int(part) for part in str(version).split("."))
    except ValueError:
        return None


def _apply_zone_header_flags(data: dict, attributes: dict) -> None:
    """Populate attributes with common zone header fields."""
    if "DES" in data:
        attributes["Description"] = data["DES"]
    if "PRT" in data:
        attributes["Partition"] = data["PRT"]
    if "CMD" in data:
        attributes["Command"] = "Fixed" if data["CMD"] == "F" else data["CMD"]
    if "BYP_EN" in data:
        attributes["Bypass Enabled"] = "Yes" if data["BYP_EN"] == "T" else "No"
    if "AN" in data:
        attributes["Signal Type"] = "Analog" if data["AN"] == "T" else "Digital"


def _apply_zone_fault_flags(data: dict, attributes: dict) -> None:
    """Populate attributes with zone fault/tamper/alarm flags."""
    if "BYP" in data:
        attributes["Bypass"] = "Active" if data["BYP"].upper() != "NO" else "Inactive"
    if "T" in data:
        attributes["Tamper"] = "Yes" if data["T"] in ZONE_TAMPER_ACTIVE else "No"
    if "A" in data:
        attributes["Alarm"] = "On" if data["A"] in ZONE_ALARM_ACTIVE else "Off"
    if "FM" in data:
        attributes["Fault Memory"] = "Yes" if data["FM"] == "T" else "No"
    if "OHM" in data:
        attributes["Resistance"] = data["OHM"] if data["OHM"] != "NA" else "N/A"
    if "VAS" in data:
        attributes["Voltage Alarm Sensor"] = "Active" if data["VAS"] == "T" else "Inactive"
    if "LBL" in data and data["LBL"]:
        attributes["Label"] = data["LBL"]


def _build_zone_attributes(data: dict) -> dict:
    """Build the full extra_state_attributes dict for a zone binary sensor."""
    attributes: dict = {}
    _apply_zone_header_flags(data, attributes)
    _apply_zone_fault_flags(data, attributes)
    # Window-specific: VAS means Vasistas, not Voltage Alarm Sensor
    if data.get("CAT", "").upper() == "WINDOW" and "VAS" in data:
        attributes.pop("Voltage Alarm Sensor", None)
        attributes["Vasistas"] = "Yes" if data["VAS"] == "T" else "No"
    return attributes


def _build_output_attributes(data: dict) -> dict:
    """Build the extra_state_attributes dict for a hidden output."""
    attributes = {
        "ID": data.get("ID"),
        "Description": get_entity_name(data, data.get("ID", ""), f"Output {data.get('ID')}"),
        "Category": data.get("CAT"),
    }
    if "MOD" in data:
        attributes["Mode"] = data["MOD"]
    return attributes


def _parse_is_on(sensor_type: str, data: dict) -> bool | None:
    """Parse the is_on state from sensor data.

    Returns True (on/open/detected), False (off/closed/clear), or None (unknown).
    """
    sta = data.get("STA")
    if sta is None:
        return None
    if sensor_type in ("siren", "thermo_output"):
        return sta.upper() == "ON"
    # All zone types: "A" = active (on/open/detected), "R" = rest (off/closed/clear)
    return sta == "A"


# --- Zone Binary Sensor ---
class KseniaZoneBinarySensorEntity(KseniaEntity, BinarySensorEntity):
    """Binary sensor entity for Ksenia Lares zone contacts and motion sensors."""

    _attr_has_entity_name = True

    def __init__(self, ws_manager, sensor_data, sensor_type, device_info=None, base_id=None):
        self.ws_manager = ws_manager
        self._id = sensor_data["ID"]
        self._sensor_type = sensor_type
        self._base_id = base_id or ws_manager.ip
        self._device_info = device_info
        self._raw_data = dict(sensor_data)
        self._attr_device_class = _DEVICE_CLASS_MAP.get(sensor_type)
        self._is_on = _parse_is_on(sensor_type, sensor_data)
        self._extra_attributes = _build_zone_attributes(sensor_data)
        self._attr_name = get_entity_name(sensor_data, self._id)

    @property
    def unique_id(self):
        """Return unique ID for zone binary sensor."""
        return build_unique_id(self._base_id, self._sensor_type, self._id)

    @property
    def is_on(self) -> bool | None:
        return self._is_on

    @property
    def extra_state_attributes(self):
        return {**self._extra_attributes, "raw_data": self._raw_data}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.ws_manager.register_listener("zones", self._handle_realtime_update)

    async def _handle_realtime_update(self, data_list):
        for data in data_list:
            if str(data.get("ID")) != str(self._id):
                continue
            _LOGGER.debug("[zone_binary] Entity %s update: %s", self._id, data)
            new_state = _parse_is_on(self._sensor_type, data)
            if new_state is not None:
                self._is_on = new_state
            # Updates carry only the state: keep what the configuration said
            self._raw_data.update(data)
            self._extra_attributes = _build_zone_attributes(self._raw_data)
            self.async_write_ha_state()
            break


# --- Siren / hidden-output Binary Sensor ---
class KseniaSirenBinarySensorEntity(KseniaEntity, BinarySensorEntity):
    """Binary sensor entity for Ksenia Lares hidden outputs (sirens, thermostat-driven relays)."""

    _attr_has_entity_name = True

    def __init__(
        self, ws_manager, sensor_data, device_info=None, base_id=None, sensor_type="siren"
    ):
        self.ws_manager = ws_manager
        self._id = sensor_data["ID"]
        self._sensor_type = sensor_type
        self._base_id = base_id or ws_manager.ip
        self._device_info = device_info
        self._raw_data = dict(sensor_data)
        self._attr_device_class = _DEVICE_CLASS_MAP.get(sensor_type)
        # Off until the panel reports a state
        self._is_on = bool(_parse_is_on(sensor_type, sensor_data))
        self._extra_attributes = _build_output_attributes(sensor_data)
        self._attr_name = self._extra_attributes["Description"]

    @property
    def unique_id(self):
        """Return unique ID for this hidden-output binary sensor."""
        return build_unique_id(self._base_id, self._sensor_type, self._id)

    @property
    def is_on(self) -> bool | None:
        return self._is_on

    @property
    def extra_state_attributes(self):
        return {**self._extra_attributes, "raw_data": self._raw_data}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.ws_manager.register_listener("switches", self._handle_realtime_update)
        cached = self.ws_manager.get_cached_data("STATUS_OUTPUTS")
        if cached:
            await self._handle_realtime_update(cached)

    async def _handle_realtime_update(self, data_list):
        for data in data_list:
            if str(data.get("ID")) != str(self._id):
                continue
            _LOGGER.debug("[%s] Entity %s update: %s", self._sensor_type, self._id, data)
            new_state = _parse_is_on(self._sensor_type, data)
            if new_state is not None:
                self._is_on = new_state
            self._raw_data.update(data)
            self._extra_attributes = _build_output_attributes(self._raw_data)
            self.async_write_ha_state()
            break


# --- Firmware updates ---
class KseniaFirmwareUpdateBinarySensor(KseniaEntity, BinarySensorEntity):
    """On when the panel or one of its bus devices has a firmware update."""

    _attr_has_entity_name = True
    _attr_translation_key = "firmware_update"
    _attr_device_class = BinarySensorDeviceClass.UPDATE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ws_manager, installed_version, device_info=None, base_id=None):
        self.ws_manager = ws_manager
        self._installed = installed_version
        self._available_version = None
        self._devices: list = []
        self._base_id = base_id or ws_manager.ip
        self._device_info = device_info

    @property
    def unique_id(self):
        return build_unique_id(self._base_id, "firmware_update")

    @property
    def is_on(self) -> bool | None:
        installed = _version_tuple(self._installed)
        available = _version_tuple(self._available_version)
        newer = None if installed is None or available is None else available > installed
        if self._devices:
            return True
        return newer

    @property
    def extra_state_attributes(self):
        return {
            "installed_version": self._installed,
            "available_version": self._available_version,
            "devices_with_update": self._devices,
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.ws_manager.register_listener("updates", self._handle_update)
        self._check_peripherals()
        await self._handle_update(self.ws_manager.get_cached_data("STATUS_UPDATE"))

    def _check_peripherals(self) -> None:
        self._devices = [
            get_entity_name(device, device.get("ID"))
            for device in _peripherals(self.ws_manager)
            if device.get("UA") == "T"
        ]

    async def _handle_update(self, data_list):
        for data in data_list or []:
            versions = data.get("AVAILABLE_VERS") or {}
            if "PANEL" in versions:
                self._available_version = versions["PANEL"]
        self._check_peripherals()
        self.async_write_ha_state()
