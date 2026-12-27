"""Switches, zone bypass switches, covers and shared entity behaviour."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.ksenia_lares import switch
from custom_components.ksenia_lares.cover import KseniaRollEntity
from custom_components.ksenia_lares.helpers import partition_in_mask
from custom_components.ksenia_lares.switch import KseniaSwitchEntity, KseniaZoneBypassSwitch


def _manager(available=True):
    ws_manager = MagicMock()
    ws_manager.ip = "192.168.1.50"
    ws_manager.available = available
    ws_manager.turnOnOutput = AsyncMock()
    ws_manager.turnOffOutput = AsyncMock()
    ws_manager.bypass_zone = AsyncMock(return_value=True)
    return ws_manager


def _switch(ws_manager):
    entity = KseniaSwitchEntity(
        ws_manager, "4", "Gate", {"CAT": "GEN", "STA": "off"}, {"name": "panel"}, "mac"
    )
    entity.async_write_ha_state = MagicMock()
    return entity


def _bypass(ws_manager, byp="NO"):
    entity = KseniaZoneBypassSwitch(ws_manager, "5", "Door", {"BYP": byp}, base_id="mac")
    entity.async_write_ha_state = MagicMock()
    return entity


def _listeners(ws_manager):
    return {call.args[0]: call.args[1] for call in ws_manager.register_listener.call_args_list}


@pytest.mark.asyncio
async def test_switch_attributes_and_updates():
    ws_manager = _manager()
    entity = _switch(ws_manager)

    await entity.async_added_to_hass()
    await _listeners(ws_manager)["switches"]([{"ID": "4", "POS": "1"}])

    assert entity.entity_category is None
    assert entity.device_info == {"name": "panel"}
    assert entity.available and not entity.should_poll
    assert not entity.is_on
    assert entity.extra_state_attributes["raw_data"]["POS"] == "1"


@pytest.mark.asyncio
async def test_availability_change_refreshes_only_added_entities():
    ws_manager = _manager()
    entity = _switch(ws_manager)
    await entity.async_added_to_hass()
    refresh = _listeners(ws_manager)["availability"]

    await refresh(None)
    entity.async_write_ha_state.assert_not_called()

    entity.hass = MagicMock()
    await refresh(None)
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_bypass_switch_attributes_and_updates():
    ws_manager = _manager()
    entity = _bypass(ws_manager, byp="MAN_M")

    await entity.async_added_to_hass()
    update = _listeners(ws_manager)["zones"]

    assert entity.unique_id == "mac_zone_bypass_5"
    assert entity.entity_category == "config"
    assert entity.icon == "mdi:shield-off"
    assert entity.extra_state_attributes == {"raw_data": {"BYP": "MAN_M"}}

    await update([])
    await update([{"ID": "1", "BYP": "NO"}, {"ID": "5", "BYP": "NO"}])
    assert not entity.is_on
    assert entity.icon == "mdi:shield-check"


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [_switch, _bypass])
async def test_switches_do_nothing_while_disconnected(make):
    ws_manager = _manager(available=False)
    entity = make(ws_manager)

    await entity.async_turn_on()
    await entity.async_turn_off()

    ws_manager.turnOnOutput.assert_not_awaited()
    ws_manager.turnOffOutput.assert_not_awaited()
    ws_manager.bypass_zone.assert_not_awaited()


@pytest.mark.asyncio
async def test_refused_bypass_commands_leave_the_state_alone():
    ws_manager = _manager()
    ws_manager.bypass_zone.return_value = False
    off, on = _bypass(ws_manager), _bypass(ws_manager, byp="AUTO")

    await off.async_turn_on()
    await on.async_turn_off()

    assert not off.is_on
    assert on.is_on


@pytest.mark.asyncio
async def test_switch_discovery_without_news_adds_nothing():
    ws_manager = _manager()
    ws_manager.getSwitches = AsyncMock(return_value=[{"ID": "4", "STA": "off"}])
    ws_manager.getSensor = AsyncMock(return_value=[])
    hass = MagicMock()
    hass.data = {"ksenia_lares": {"e": {"ws_manager": ws_manager}}}
    add = MagicMock()

    await switch.async_setup_entry(hass, MagicMock(entry_id="e"), add)
    await _listeners(ws_manager)["switches"]([])

    assert add.call_count == 1


@pytest.mark.asyncio
async def test_cover_identity_position_and_subscription():
    ws_manager = _manager()
    entity = KseniaRollEntity(ws_manager, "2", "Blind", {"POS": 40}, base_id="mac")

    await entity.async_added_to_hass()

    assert entity.unique_id == "mac_cover_2"
    assert entity.current_cover_position == 40
    assert "covers" in _listeners(ws_manager)


@pytest.mark.parametrize("partition_id", [0, "x", None])
def test_impossible_partition_is_never_in_a_mask(partition_id):
    assert partition_in_mask("F", partition_id) is False
