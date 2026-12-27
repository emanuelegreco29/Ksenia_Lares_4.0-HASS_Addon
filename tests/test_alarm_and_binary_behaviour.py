"""Alarm panel and binary sensor behaviour."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.ksenia_lares import binary_sensor
from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
from custom_components.ksenia_lares.binary_sensor import (
    KseniaFirmwareUpdateBinarySensor,
    KseniaSirenBinarySensorEntity,
    KseniaZoneBinarySensorEntity,
)

SCENARIOS = {"DISARM": "1", "ARM": "2", "PARTIAL": "3", "NIGHT": "4"}


def _manager(cache=None):
    manager = MagicMock()
    manager.ip = "192.168.1.50"
    store = cache or {}
    manager.get_cached_data = MagicMock(side_effect=lambda key: store.get(key, []))
    manager.executeScenario_with_login = AsyncMock(return_value=False)
    manager.arm_with_bypass = AsyncMock(return_value=True)
    manager.bypass_zone = AsyncMock(return_value=True)
    return manager


def _panel(manager=None, scenarios=None, **kwargs):
    panel = KseniaAlarmControlPanel(
        manager or _manager(), SCENARIOS if scenarios is None else scenarios, base_id="mac", **kwargs
    )
    panel.async_write_ha_state = MagicMock()
    return panel


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["WRONG_PIN", "LOGIN_KO"])
@pytest.mark.parametrize(
    "method, key",
    [
        ("async_alarm_disarm", "wrong_pin"),
        ("async_alarm_arm_away", "wrong_pin"),
        ("async_alarm_arm_home", "wrong_pin_check"),
        ("async_alarm_arm_night", "wrong_pin_check"),
    ],
)
async def test_refused_pin_is_reported_as_such(method, key, reason):
    manager = _manager()
    manager.get_last_command_error_detail.return_value = reason

    with pytest.raises(HomeAssistantError) as error:
        await getattr(_panel(manager), method)("123456")

    assert error.value.translation_key == key


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, key",
    [("async_alarm_arm_home", "arm_home_failed"), ("async_alarm_arm_night", "arm_night_failed")],
)
async def test_other_refusals_name_the_failed_action(method, key):
    manager = _manager()
    manager.get_last_command_error_detail.return_value = "OTHER"

    with pytest.raises(HomeAssistantError) as error:
        await getattr(_panel(manager), method)("123456")

    assert error.value.translation_key == key


@pytest.mark.asyncio
async def test_unexpected_error_while_arming_is_wrapped():
    manager = _manager()
    manager.executeScenario_with_login.side_effect = RuntimeError("socket")

    with pytest.raises(HomeAssistantError) as error:
        await _panel(manager).async_alarm_arm_away("123456")

    assert error.value.translation_key == "arm_away_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["async_alarm_arm_home", "async_alarm_arm_custom_bypass"])
async def test_a_code_is_required(method):
    with pytest.raises(HomeAssistantError) as error:
        await getattr(_panel(), method)(None)

    assert error.value.translation_key == "pin_required_arm"


@pytest.mark.asyncio
async def test_custom_bypass_needs_to_be_enabled():
    with pytest.raises(HomeAssistantError) as error:
        await _panel().async_alarm_arm_custom_bypass("123456")

    assert error.value.translation_key == "bypass_arming_disabled"


@pytest.mark.asyncio
async def test_failed_bypass_arming_remembers_no_zone():
    manager = _manager()
    manager.arm_with_bypass.return_value = False
    manager.get_last_command_error_detail.return_value = "LOGIN_KO"
    panel = _panel(manager, allow_bypass_arming=True)

    with pytest.raises(HomeAssistantError) as error:
        await panel.async_alarm_arm_custom_bypass("123456")

    assert error.value.translation_key == "wrong_pin_check"
    assert panel.extra_state_attributes["auto_bypassed_zones"] == []


@pytest.mark.asyncio
async def test_zone_that_cannot_be_restored_stays_listed():
    manager = _manager()
    manager.bypass_zone.side_effect = [False, True]
    panel = _panel(manager)
    panel._bypassed_by_us = ["1", "2"]

    await panel._restore_zones()

    assert panel._bypassed_by_us == ["1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("saved, expected", [(None, []), (["7"], ["7"])])
async def test_bypassed_zones_survive_a_restart(saved, expected):
    panel = _panel(allow_bypass_arming=True)
    state = None if saved is None else MagicMock(attributes={"auto_bypassed_zones": saved})
    panel.async_get_last_state = AsyncMock(return_value=state)

    await panel.async_added_to_hass()

    assert panel._bypassed_by_us == expected


@pytest.mark.asyncio
async def test_empty_updates_change_nothing():
    panel = _panel()

    await panel._handle_system_status_update([])
    await panel._handle_partition_status_update([])

    assert panel.alarm_state is None
    panel.async_write_ha_state.assert_not_called()


def test_unreadable_arm_field_gives_no_code():
    panel = _panel()
    panel._system_status = {"ARM": "??"}

    assert panel._get_arm_state_code() == ""


def test_away_is_offered_only_with_its_scenario():
    assert _panel().supported_features & 2
    assert not _panel(scenarios={"DISARM": "1"}).supported_features & 2


def _zone(manager, **data):
    zone = {"ID": "1", "CAT": "WINDOW", "DES": "Bedroom", "STA": "R", **data}
    entity = KseniaZoneBinarySensorEntity(manager, zone, "window", base_id="mac")
    entity.async_write_ha_state = MagicMock()
    return entity


@pytest.mark.asyncio
async def test_zone_attributes_survive_a_realtime_update():
    manager = _manager()
    entity = _zone(manager, PRT="1", CMD="F", BYP_EN="T", AN="F", LBL="W1", VAS="F")
    await entity.async_added_to_hass()

    await entity._handle_realtime_update([{"ID": "9"}, {"ID": "1", "STA": "A", "VAS": "T"}])

    assert entity.unique_id == "mac_window_1"
    assert entity.is_on
    attributes = entity.extra_state_attributes
    assert attributes["Description"] == "Bedroom"
    assert attributes["Partition"] == "1"
    assert attributes["Command"] == "Fixed"
    assert attributes["Bypass Enabled"] == "Yes"
    assert attributes["Signal Type"] == "Digital"
    assert attributes["Label"] == "W1"
    assert attributes["Vasistas"] == "Yes"
    assert "Voltage Alarm Sensor" not in attributes


@pytest.mark.asyncio
async def test_zone_ignores_other_zones_and_empty_states():
    entity = _zone(_manager(), STA="A")

    await entity._handle_realtime_update([{"ID": "2", "STA": "R"}])
    await entity._handle_realtime_update([{"ID": "1", "T": "T"}])

    assert entity.is_on
    assert entity.extra_state_attributes["Tamper"] == "Yes"


@pytest.mark.asyncio
@pytest.mark.parametrize("cached", [[], [{"ID": "3", "STA": "ON", "MOD": "M"}]])
async def test_siren_reads_the_cache_and_keeps_its_name(cached):
    manager = _manager({"STATUS_OUTPUTS": cached})
    siren = KseniaSirenBinarySensorEntity(manager, {"ID": "3", "DES": "Horn"}, base_id="mac")
    siren.async_write_ha_state = MagicMock()

    await siren.async_added_to_hass()
    await siren._handle_realtime_update([{"ID": "8", "STA": "ON"}])

    assert siren.unique_id == "mac_siren_3"
    assert siren.is_on is bool(cached)
    assert siren.extra_state_attributes["Description"] == "Horn"


@pytest.mark.asyncio
async def test_firmware_sensor_follows_panel_and_devices():
    cache = {"STATUS_UPDATE": [{"AVAILABLE_VERS": {"KEYPAD": "2.0"}}], "BUS_HAS": []}
    manager = _manager(cache)
    sensor = KseniaFirmwareUpdateBinarySensor(manager, "1.0.0", base_id="mac")
    sensor.async_write_ha_state = MagicMock()

    await sensor.async_added_to_hass()

    assert sensor.unique_id == "mac_firmware_update"
    assert sensor.is_on is None
    await sensor._handle_update([{"AVAILABLE_VERS": {"PANEL": "1.1.0"}}])
    assert sensor.is_on


@pytest.mark.asyncio
async def test_siren_discovery_errors_are_contained():
    manager = _manager()
    manager.getSensor = AsyncMock(return_value=[])
    manager.getSwitches = AsyncMock(return_value=[])
    hass = MagicMock()
    hass.data = {"ksenia_lares": {"e": {"ws_manager": manager}}}
    add = MagicMock()
    await binary_sensor.async_setup_entry(hass, MagicMock(entry_id="e"), add)
    listeners = {c.args[0]: c.args[1] for c in manager.register_listener.call_args_list}

    await listeners["switches"]([None])

    add.assert_not_called()
