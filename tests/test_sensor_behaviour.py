"""Behaviour of the individual sensors, including bad and partial data."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.ksenia_lares import sensor as s


def _manager(data=None, cache=None):
    """A manager whose getSensor/get_cached_data answer from two dicts."""
    manager = MagicMock()
    manager.ip = "192.168.1.50"
    data, cache = data or {}, cache or {}
    manager.getSensor = AsyncMock(side_effect=lambda name: data.get(name, []))
    manager.getDom = AsyncMock(return_value=data.get("DOMUS", []))
    manager.getSystem = AsyncMock(return_value=data.get("SYSTEM", []))
    manager.get_cached_data = MagicMock(side_effect=lambda key: cache.get(key, []))
    return manager


def _ready(entity):
    entity.async_write_ha_state = MagicMock()
    return entity


def _listeners(manager):
    return {c.args[0]: c.args[1] for c in manager.register_listener.call_args_list}


# ---------------------------------------------------------------- setup


@pytest.mark.asyncio
async def test_setup_creates_what_each_record_offers():
    manager = _manager(
        {
            "DOMUS": [
                {"ID": "1", "DOMUS": {"TEM": "20", "HUM": "50", "LHT": "9"}},
                {"ID": "2", "DOMUS": "broken"},
            ],
            "ZONES": [{"ID": "1", "CAT": "AN"}, {"ID": "2", "CAT": "DOOR"}],
            "SYSTEM": [
                {"ID": "1", "ARM": {"S": "D"}, "TEMP": {"IN": "+20", "OUT": "+3"}},
                {"ID": "2", "ARM": {"S": "D"}, "TEMP": "NA"},
            ],
        }
    )
    entities: list = []

    await s._add_domus_sensors(manager, None, "mac", entities)
    await s._add_zone_sensors(manager, None, "mac", entities)
    await s._add_system_sensors(manager, None, "mac", entities)

    assert [type(e).__name__ for e in entities].count("KseniaDomusSensorEntity") == 4
    assert [type(e).__name__ for e in entities].count("KseniaZoneSensor") == 1
    assert [type(e).__name__ for e in entities].count("KseniaSystemTemperatureSensor") == 2


@pytest.mark.asyncio
async def test_analog_zone_follows_its_updates():
    manager = _manager()
    zone = _ready(s.KseniaZoneSensor(manager, {"ID": "1", "STA": "R", "DES": "Gas"}, None, "mac"))

    await zone.async_added_to_hass()
    await _listeners(manager)["zones"]([{"ID": "2"}, {"ID": "1", "STA": "A"}])

    assert zone.unique_id == "mac_zones_1"
    assert zone.native_value == "A"
    assert zone.extra_state_attributes["raw_data"]["DES"] == "Gas"


# ---------------------------------------------------------------- power lines


@pytest.mark.parametrize("value, expected", [("12.5", 12.5), ("NA", None), (None, None), (7, None)])
def test_power_reading(value, expected):
    assert s.KseniaPowerlineSensor._parse_power_float(value, "PCONS") == expected


@pytest.mark.asyncio
async def test_power_line_update():
    line = _ready(s.KseniaPowerlineSensor(_manager(), {"ID": "1", "PCONS": "5"}))

    await line._handle_realtime_update([{"ID": "2"}, {"ID": "1", "PCONS": "9", "PPROD": "1"}])

    assert line.native_value == 9.0
    assert line.extra_state_attributes["Production"] == 1.0


@pytest.mark.asyncio
@pytest.mark.parametrize("saved, total", [("1.5", 1.5), ("abc", 0.0), ("unavailable", 0.0)])
async def test_energy_total_is_restored(saved, total):
    energy = _ready(s.KseniaPowerlineEnergySensor(_manager(), {"ID": "1", "PCONS": "100"}))
    energy.async_get_last_state = AsyncMock(return_value=MagicMock(state=saved))

    await energy.async_added_to_hass()

    assert energy.native_value == total
    assert energy.unique_id == "192.168.1.50_powerlines_1_energy"
    assert energy.extra_state_attributes == {"last_power_w": 100.0}


@pytest.mark.asyncio
async def test_energy_ignores_other_lines_and_unreadable_values():
    energy = _ready(s.KseniaPowerlineEnergySensor(_manager(), {"ID": "1", "PCONS": "100"}))

    await energy._handle_realtime_update([{"ID": "2", "PCONS": "5"}])
    await energy._handle_realtime_update([{"ID": "1", "PCONS": "NA"}])

    assert energy.native_value == 0.0
    assert energy.extra_state_attributes == {"last_power_w": None}


# ---------------------------------------------------------------- partitions


@pytest.mark.asyncio
async def test_partition_states_and_delays():
    partition = _ready(s.KseniaPartitionSensor(_manager(), {"ID": "1", "ARM": "D"}))

    await partition._handle_realtime_update(
        [{"ID": "2"}, {"ID": "1", "ARM": "IT", "AST": "OK", "TIN": "10", "TOUT": "20"}]
    )
    assert partition.extra_state_attributes["entry_delay"] == "10"
    assert partition.extra_state_attributes["exit_delay"] == "20"

    await partition._handle_realtime_update([{"ID": "1", "ARM": "IA", "AST": "AL"}])
    assert partition.native_value == "ongoing_alarm"


def _failure(manager, arm="D"):
    entity = _ready(
        s.KseniaPartitionArmingFailureSensor(manager, {"ID": "1", "ARM": arm, "DES": "House"})
    )
    entity.hass = MagicMock()
    entity.entity_id = "sensor.failure"
    return entity


ZONES = [
    {"ID": "1", "CAT": "DOOR", "PRT": "1", "STA": "A", "DES": "Front"},
    {"ID": "2", "CAT": "IMOV", "PRT": "1", "STA": "A"},
    {"ID": "3", "CAT": "DOOR", "PRT": "2", "STA": "A"},
    {"ID": "4", "CAT": "WINDOW", "PRT": "1", "STA": "R"},
]


@pytest.mark.asyncio
async def test_only_open_doors_of_the_partition_are_listed():
    entity = _failure(_manager({"ZONES": ZONES}))

    assert await entity._snapshot_open_zones() == ["Front"]


@pytest.mark.asyncio
async def test_successful_arm_resolves_an_earlier_failure():
    manager = _manager({"ZONES": ZONES})
    entity = _failure(manager)
    await entity.async_added_to_hass()
    update = _listeners(manager)["partitions"]

    await update([{"ID": "9", "ARM": "D"}, {"ID": "1", "ARM": "OT"}])
    await update([{"ID": "1", "ARM": "IA"}])
    entity.async_write_ha_state.assert_not_called()

    entity._last_failure_dt, entity._resolved = "before", False
    assert entity.icon == "mdi:door-open"
    await update([{"ID": "1", "ARM": "OT"}])
    await update([{"ID": "1", "ARM": "IA"}])

    assert entity.extra_state_attributes["resolved"]
    assert entity.icon == "mdi:shield-check"
    assert entity.entity_category == "diagnostic"
    manager.set_pending_arming_snapshot.assert_called_with("1", ["Front"])


@pytest.mark.asyncio
async def test_log_entries_that_are_not_about_this_partition():
    manager = _manager()
    manager.pending_arming_partition_ids.return_value = ["2"]
    entity = _failure(manager)

    await entity._handle_logs_update(None)
    await entity._handle_logs_update(
        [
            {"ID": "x", "TYPE": "PARMF"},
            {"ID": "1", "TYPE": "OTHER"},
            {"ID": "1", "TYPE": "PARMF"},
            {"ID": "2", "TYPE": "PARMF", "PRT": "2"},
            {"ID": "3", "TYPE": "PARMF"},
        ]
    )

    assert entity.native_value is None


@pytest.mark.asyncio
async def test_immediate_refusal_needs_history_and_open_zones():
    manager = _manager({"ZONES": []})
    manager.pending_arming_partition_ids.return_value = []
    manager.pop_pending_arming_snapshot.return_value = None
    entity = _failure(manager)

    await entity._handle_logs_update([{"ID": "1", "TYPE": "PARMF"}])
    await entity._handle_logs_update([{"ID": "2", "TYPE": "PARMF"}])
    assert entity.native_value is None

    await entity._handle_logs_update([{"ID": "3", "TYPE": "PARMF", "PRT": "1"}])
    assert entity.unique_id == "192.168.1.50_partition_arming_failed_1"
    assert entity.native_value is not None
    assert entity.hass.bus.async_fire.call_args[0][1]["partition_name"] == "House"


def test_failure_before_the_entity_is_added_fires_nothing():
    entity = _failure(_manager())
    entity.hass = None

    entity._fire_failure_event([])


# ---------------------------------------------------------------- domus


def _domus(measurement, data):
    record = {"ID": "1", "DES": "Hall", "DOMUS": data}
    return _ready(s.KseniaDomusSensorEntity(_manager(), record, None, "mac", measurement))


@pytest.mark.parametrize("measurement", ["temperature", "humidity", "light"])
def test_unreadable_measurement_is_unknown(measurement):
    entity = _domus(measurement, {"TEM": "x", "HUM": "x", "LHT": "x"})

    assert entity.native_value is None
    assert entity.suggested_object_id == f"Hall {measurement}"
    assert entity.icon.startswith("mdi:")


@pytest.mark.asyncio
async def test_domus_update():
    entity = _domus("temperature", "broken")
    assert entity.native_value is None

    await entity._handle_realtime_update([{"ID": "2"}, {"ID": "1", "DOMUS": {"TEM": "+21.5"}}])
    assert entity.native_value == 21.5
    assert entity.unique_id == "mac_domus_1_temperature"

    await entity._handle_realtime_update([{"ID": "1", "DOMUS": "broken"}])
    assert entity.native_value is None
    assert entity.extra_state_attributes["humidity"] == "Unknown"


# ---------------------------------------------------------------- system


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", [{"S": ""}, {"S": None}, "broken", {"S": "??"}])
async def test_unknown_arm_code_is_shown_raw(arm):
    system = _ready(s.KseniaAlarmSystemStatusSensor(_manager(), {"ID": "2", "ARM": arm}))

    assert system.native_value in ("", "??")
    assert system.icon == "mdi:alarm-panel"


@pytest.mark.asyncio
async def test_system_status_updates():
    manager = _manager()
    system = _ready(s.KseniaAlarmSystemStatusSensor(manager, {"ID": "1", "ARM": {"S": "D"}}))
    await system.async_added_to_hass()
    update = _listeners(manager)["systems"]

    await update([{"ID": "2"}, {"ID": "1", "TEMP": {}}])
    system.async_write_ha_state.assert_not_called()

    await update([{"ID": "1", "ARM": {}}])
    assert system.native_value is None
    assert system.unique_id == "192.168.1.50_system_1"
    assert "raw_data" in system.extra_state_attributes


@pytest.mark.asyncio
async def test_system_temperature_updates():
    manager = _manager()
    record = {"ID": "2", "TEMP": {"OUT": "bad"}}
    temp = _ready(s.KseniaSystemTemperatureSensor(manager, record, None, "mac", "OUT"))
    assert temp.native_value is None
    assert temp.unique_id == "mac_system_temp_external_2"
    await temp.async_added_to_hass()
    update = _listeners(manager)["systems"]

    await update([{"ID": "1"}, {"ID": "2", "ARM": {}}])
    await update([{"ID": "2", "TEMP": "NA"}])
    temp.async_write_ha_state.assert_not_called()

    await update([{"ID": "2", "TEMP": {"OUT": "-3.5"}}])
    assert temp.native_value == -3.5
    assert temp.extra_state_attributes["raw_data"]["TEMP"] == {"OUT": "-3.5"}


# ---------------------------------------------------------------- aggregated


NAMED = {
    "ZONES": [{"ID": "1", "DES": "Door"}],
    "STATUS_PARTITIONS": [{"ID": "1", "DES": "House"}],
}
EVENT_SENSORS = [
    s.KseniaAlarmTriggerStatusSensor,
    s.KseniaAlarmTamperStatusSensor,
    s.KseniaLastAlarmEventSensor,
    s.KseniaLastTamperedZonesSensor,
]


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", EVENT_SENSORS)
async def test_names_are_loaded_from_the_panel(cls):
    entity = _ready(cls(_manager(NAMED), None, "mac"))

    await entity.async_added_to_hass()

    assert entity._zone_names == {"1": "Door"}


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", EVENT_SENSORS)
async def test_sensor_works_without_names(cls):
    manager = _manager()
    manager.getSensor.side_effect = RuntimeError("not ready")
    entity = _ready(cls(manager, None, "mac"))

    await entity.async_added_to_hass()

    assert "zones" in _listeners(manager)


@pytest.mark.asyncio
async def test_alarm_trigger_status_lifecycle():
    entity = _ready(s.KseniaAlarmTriggerStatusSensor(_manager(), None, "mac"))
    assert entity.icon == "mdi:shield-check"

    await entity._handle_partition_update([{"ID": "1", "AST": "AL"}])
    await entity._handle_zone_update([{"ID": "4", "A": "C"}])
    assert entity.icon == "mdi:alarm-light"
    assert entity.unique_id == "mac_alarm_trigger_status"
    assert entity.extra_state_attributes["alarmed_zones"] == ["Zone 4"]

    await entity._handle_partition_update([{"ID": "1", "AST": "AM"}])
    assert entity.icon == "mdi:alarm-light-outline"

    await entity._handle_partition_update([{"ID": "1", "AST": "OK"}])
    assert entity.extra_state_attributes["alarmed_zones"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tampers, state, icon",
    [
        ({"JAM_868": [1]}, "rf_jamming_detected", "mdi:signal-off"),
        ({"PANEL": [1]}, "panel_tampering", "mdi:shield-alert"),
        ({"BUS_PER": [1]}, "peripheral_tampering", "mdi:shield-alert"),
        ({"LOST_BUS": [1]}, "ok", "mdi:shield-check"),
    ],
)
async def test_tamper_sources(tampers, state, icon):
    entity = _ready(s.KseniaAlarmTamperStatusSensor(_manager(), None, "mac"))

    await entity._handle_tampers_update([tampers])
    assert (entity.native_value, entity.icon) == (state, icon)

    await entity._handle_tampers_update([])
    assert entity.native_value == "ok"
    assert not entity.extra_state_attributes["communication_lost"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tst, state, icon",
    [
        ("TAM", "ongoing_tampering", "mdi:shield-alert"),
        ("TM", "tampering_memory", "mdi:shield-alert-outline"),
    ],
)
async def test_partition_tamper(tst, state, icon):
    entity = _ready(s.KseniaAlarmTamperStatusSensor(_manager(), None, "mac"))

    await entity._handle_partition_update([{"ID": "1", "TST": tst}])

    assert (entity.native_value, entity.icon) == (state, icon)
    assert entity.unique_id == "mac_system_tampering"
    assert entity.entity_category == "diagnostic"


@pytest.mark.asyncio
async def test_event_log():
    manager = _manager()
    entity = _ready(s.KseniaEventLogSensor(manager, None, "mac"))
    await entity.async_added_to_hass()
    update = _listeners(manager)["event_logs"]

    await update([{"EV": "Armed", "TYPE": "ARM", "DATA": "1/1", "TIME": "10:00", "I1": "x"}, {}])
    assert entity.native_value == "Armed"
    assert entity.extra_state_attributes["log_1"] == "Armed | (ARM) | 1/1 10:00 | [I1=x]"
    assert entity.extra_state_attributes["log_2"] == ""
    assert (entity.unique_id, entity.icon) == ("mac_event_log", "mdi:file-document")
    assert entity.entity_category == "diagnostic"

    await update(None)
    assert entity.native_value is None
    assert entity.extra_state_attributes == {"count": 0}


@pytest.mark.asyncio
async def test_last_alarm_details():
    entity = _ready(s.KseniaLastAlarmEventSensor(_manager(), None, "mac"))
    assert entity.native_value == "no_alarm"
    assert entity.extra_state_attributes["partition_count"] == 0

    await entity._handle_zone_update([{"ID": "1", "A": "N"}])
    await entity._handle_zone_update([{"ID": "1", "A": "C"}])
    await entity._handle_zone_update([{"ID": "1", "A": "C"}])
    entity.async_write_ha_state.assert_called_once()

    await entity._handle_partition_update([{"ID": "1", "AST": "AL"}])
    await entity._handle_partition_update([{"ID": "1", "AST": "AL"}])
    assert entity.extra_state_attributes["triggered_partitions"] == ["Partition 1"]
    assert (entity.unique_id, entity.icon) == ("mac_last_alarm_event", "mdi:alert-circle")
    assert entity.entity_category == "diagnostic"

    entity._alarm_triggered_time, entity._alarm_reset_time = "nonsense", "nonsense"
    assert "alarm_duration_seconds" not in entity.extra_state_attributes


@pytest.mark.asyncio
async def test_second_partition_joining_an_alarm_is_recorded_once():
    entity = _ready(s.KseniaLastAlarmEventSensor(_manager(), None, "mac"))

    await entity._handle_partition_update([{"ID": "1", "AST": "AL"}])
    await entity._handle_partition_update([{"ID": "2", "AST": "AL"}])

    assert entity.extra_state_attributes["triggered_partitions"] == ["Partition 1", "Partition 2"]


@pytest.mark.asyncio
async def test_last_tampered_zones_details():
    entity = _ready(s.KseniaLastTamperedZonesSensor(_manager(), None, "mac"))

    await entity._handle_zone_update([{"ID": "3", "T": "C"}])
    await entity._handle_zone_update([{"ID": "3", "T": "C"}])

    entity.async_write_ha_state.assert_called_once()
    assert entity.extra_state_attributes == {"zone_count": 1, "zone_1": "Zone 3"}
    assert (entity.unique_id, entity.icon) == ("mac_last_tampered_zones", "mdi:shield-alert")
    assert entity.entity_category == "diagnostic"


# ---------------------------------------------------------------- connection


@pytest.mark.asyncio
async def test_connection_details_are_merged():
    cache = {
        "STATUS_CONNECTION": [
            {
                "INET": "ETH",
                "ETH": {"LINK": "OK", "WS": {"SEC": "TLS", "PORT": "443"}},
                "MOBILE": {"LINK": "4", "BOARD": {"MOD": "m", "IMEI": "i"}},
                "PSTN": {"LINK": "OK"},
                "CLOUD": {"STATE": "OPERATIVE"},
            }
        ]
    }
    entity = _ready(s.KseniaConnectionStatusSensor(_manager(cache=cache), None, "mac"))
    assert entity.extra_state_attributes == {}

    await entity.async_added_to_hass()
    assert (entity.native_value, entity.icon) == ("ethernet", "mdi:ethernet")
    attributes = entity.extra_state_attributes
    assert attributes["mobile_imei"] == "i"
    assert attributes["ws_port"] == "443"
    assert attributes["pstn_link"] == "OK"

    await entity._handle_connection_update([{"INET": "MOBILE"}])
    assert (entity.native_value, entity.icon) == ("mobile", "mdi:signal-cellular-3")

    await entity._handle_connection_update([{"INET": "NA"}])
    assert (entity.native_value, entity.icon) == ("cloud", "mdi:cloud")

    await entity._handle_connection_update([{"CLOUD": {"STATE": "OFF"}}])
    assert (entity.native_value, entity.icon) == ("offline", "mdi:network-off")

    await entity._handle_connection_update([])
    assert entity.native_value is None
    assert entity.unique_id == "mac_connection_status"
    assert entity.entity_category == "diagnostic"


@pytest.mark.asyncio
async def test_connection_with_only_the_basics():
    entity = _ready(s.KseniaConnectionStatusSensor(_manager(), None, "mac"))

    await entity.async_added_to_hass()
    await entity._handle_connection_update([{"MOBILE": {"LINK": "E"}}])

    assert entity.extra_state_attributes == {
        "mobile_link": "E",
        "mobile_signal": "NA",
        "mobile_carrier": "NA",
        "mobile_ip": "NA",
    }


# ---------------------------------------------------------------- power supply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "panel, state, icon",
    [
        ({"M": "13", "B": "13"}, "ok", "mdi:power-plug-battery"),
        ({"M": "13", "B": "9"}, "low_battery", "mdi:battery-alert"),
        ({"M": "9", "B": "13"}, "low_main_power", "mdi:power-plug-battery"),
        ({"M": "9", "B": "9"}, "critical", "mdi:power-plug-battery-outline"),
        ({"M": "13"}, "ok", "mdi:power-plug-battery"),
        ({"M": "9", "B": "NA"}, "critical", "mdi:power-plug-battery-outline"),
    ],
)
async def test_power_supply_health(panel, state, icon):
    cache = {"STATUS_PANEL": [{**panel, "I": {"P": "1"}, "IMAX": {"P": "2"}}]}
    entity = _ready(s.KseniaPowerSupplySensor(_manager(cache=cache), None, "mac"))

    await entity.async_added_to_hass()

    assert (entity.native_value, entity.icon) == (state, icon)
    assert entity.extra_state_attributes["current_main"] == "1A"
    assert entity.extra_state_attributes["max_current_main"] == "2A"
    assert entity.unique_id == "mac_power_supply"
    assert entity.entity_category == "diagnostic"


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [[], "nonsense", [{"B": "13"}], [{"M": "bad"}], [None]])
async def test_power_supply_keeps_its_state_on_bad_data(data):
    entity = _ready(s.KseniaPowerSupplySensor(_manager(), None, "mac"))
    assert entity.extra_state_attributes == {}

    await entity.async_added_to_hass()
    await entity._handle_panel_update(data)

    assert entity.native_value is None


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", [s.KseniaPowerSupplySensor, s.KseniaFaultMemorySensor])
async def test_registration_failure_is_contained(cls, caplog):
    manager = _manager()
    manager.register_listener.side_effect = RuntimeError("no")
    entity = _ready(cls(manager, None, "mac"))

    await entity.async_added_to_hass()

    assert not entity._listener_registered
    assert "Error during registration" in caplog.text


# ---------------------------------------------------------------- faults


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "count, state, icon",
    [
        (0, "ok", "mdi:check-circle"),
        (1, "minor_faults", "mdi:alert-circle-outline"),
        (4, "multiple_faults", "mdi:alert-circle"),
        (9, "critical_faults", "mdi:alert-octagon"),
    ],
)
async def test_fault_levels(count, state, icon):
    manager = _manager()
    entity = _ready(s.KseniaSystemFaultsSensor(manager, None, "mac"))
    await entity.async_added_to_hass()

    await _listeners(manager)["faults"]([{"ZONE": [1] * count}])

    assert (entity.native_value, entity.icon) == (state, icon)
    assert entity.extra_state_attributes["total_faults"] == count
    assert entity.unique_id == "mac_system_faults"
    assert entity.entity_category == "diagnostic"

    await entity._handle_faults_update([])
    assert entity.extra_state_attributes["fault_categories"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data", [[], None, "nonsense", [{"FAULT_MEM": "nonsense"}], [{"FAULT_MEM": []}], [None]]
)
async def test_fault_memory_without_usable_faults(data):
    entity = _ready(s.KseniaFaultMemorySensor(_manager(), None, "mac"))

    await entity._handle_system_update(data)

    assert entity.native_value == "no_faults"
    assert entity.icon == "mdi:check-circle-outline"
    assert entity.extra_state_attributes == {"fault_count": 0}


@pytest.mark.asyncio
async def test_fault_memory_lists_faults():
    cache = {"STATUS_SYSTEM": [{"FAULT_MEM": ["battery", "fuse"]}]}
    entity = _ready(s.KseniaFaultMemorySensor(_manager(cache=cache), None, "mac"))

    await entity.async_added_to_hass()

    assert entity.native_value == "battery"
    assert entity.extra_state_attributes["fault_2"] == "fuse"
    assert entity.unique_id == "mac_fault_memory"
    assert entity.entity_category == "diagnostic"
    assert entity.icon != "mdi:check-circle-outline"


# ---------------------------------------------------------------- unrelated updates


def _keyed_entities():
    manager = _manager()
    record = {"ID": "1", "ARM": {"S": "D"}}
    return [
        (s.KseniaZoneSensor(manager, record), "_handle_realtime_update"),
        (s.KseniaPowerlineSensor(manager, record), "_handle_realtime_update"),
        (s.KseniaPartitionSensor(manager, record), "_handle_realtime_update"),
        (s.KseniaPartitionArmingFailureSensor(manager, record), "_handle_partition_update"),
        (s.KseniaDomusSensorEntity(manager, record), "_handle_realtime_update"),
        (s.KseniaAlarmSystemStatusSensor(manager, record), "_handle_realtime_update"),
        (s.KseniaSystemTemperatureSensor(manager, record), "_handle_realtime_update"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("index", range(7))
async def test_update_for_another_record_is_ignored(index):
    entity, handler = _keyed_entities()[index]
    _ready(entity)

    await getattr(entity, handler)([{"ID": "99", "STA": "A"}])

    entity.async_write_ha_state.assert_not_called()


@pytest.mark.asyncio
async def test_system_with_only_an_outdoor_probe():
    manager = _manager({"SYSTEM": [{"ID": "1", "ARM": {"S": "D"}, "TEMP": {"OUT": "+3"}}]})
    entities: list = []

    await s._add_system_sensors(manager, None, "mac", entities)

    assert len(entities) == 2


@pytest.mark.asyncio
async def test_cancelled_exit_delay_is_not_a_success():
    manager = _manager({"ZONES": []})
    entity = _failure(manager, arm="OT")

    await entity._handle_partition_update([{"ID": "1", "ARM": "D"}])

    manager.pop_pending_arming_snapshot.assert_not_called()


@pytest.mark.asyncio
async def test_quiet_partitions_keep_the_zone_list_empty():
    entity = _ready(s.KseniaAlarmTriggerStatusSensor(_manager(), None, "mac"))

    await entity._handle_partition_update([{"ID": "1", "AST": "OK"}])

    assert entity.native_value == "not_triggered"


@pytest.mark.asyncio
async def test_second_zone_joins_the_same_alarm():
    entity = _ready(s.KseniaLastAlarmEventSensor(_manager(), None, "mac"))
    await entity._handle_zone_update([{"ID": "1", "A": "C"}])
    first = entity.extra_state_attributes["triggered_timestamp"]

    await entity._handle_zone_update([{"ID": "2", "A": "C"}])

    assert entity.native_value == "Zone 1, Zone 2"
    assert entity.extra_state_attributes["triggered_timestamp"] == first


@pytest.mark.asyncio
@pytest.mark.parametrize("cls", [s.KseniaPowerSupplySensor, s.KseniaFaultMemorySensor])
async def test_nothing_cached_yet(cls):
    manager = _manager()
    manager.has_cached_data = False
    entity = _ready(cls(manager, None, "mac"))

    await entity.async_added_to_hass()

    entity.async_write_ha_state.assert_not_called()


@pytest.mark.asyncio
async def test_power_attributes_without_readings():
    entity = _ready(s.KseniaPowerSupplySensor(_manager(), None, "mac"))

    await entity._handle_panel_update([{"B": "13"}])

    assert entity.extra_state_attributes == {}
