"""Light behaviour: attributes, commands and flashing."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.ksenia_lares import light
from custom_components.ksenia_lares.light import KseniaLightEntity


def _light(mod="", sta="off", pos=None, available=True):
    ws_manager = MagicMock()
    ws_manager.ip = "192.168.1.50"
    ws_manager.available = available
    ws_manager.turnOnOutput = AsyncMock()
    ws_manager.turnOffOutput = AsyncMock()
    data = {"ID": "3", "DES": "Kitchen", "STA": sta, "MOD": mod}
    if pos is not None:
        data["POS"] = pos
    entity = KseniaLightEntity(ws_manager, data, base_id="mac")
    entity.async_write_ha_state = MagicMock()
    return entity


@pytest.fixture
def quick_flash(monkeypatch):
    """Make flashes last almost nothing."""
    monkeypatch.setattr(light, "FLASH_DURATIONS", {"short": 0.01, "long": 60})


def test_dimmable_light_reports_brightness():
    entity = _light(mod="AN", sta="on", pos="100")

    assert entity.unique_id == "mac_light_3"
    assert entity.color_mode == "brightness"
    assert entity.supported_color_modes == {"brightness"}
    assert entity.brightness == 255
    assert entity.extra_state_attributes["raw_data"]["POS"] == "100"


def test_plain_light_has_no_brightness():
    entity = _light()

    assert entity.color_mode == "onoff"
    assert entity.supported_color_modes == {"onoff"}
    assert entity.brightness is None


def test_unreadable_level_gives_no_brightness():
    assert _light(mod="AN", pos="??").brightness is None


@pytest.mark.asyncio
async def test_turn_on_with_brightness_sends_the_level():
    entity = _light(mod="AN")

    await entity.async_turn_on(brightness=128)

    entity.ws_manager.turnOnOutput.assert_awaited_once_with("3", brightness=50)
    assert entity.is_on
    assert entity.extra_state_attributes["raw_data"]["POS"] == "50"


@pytest.mark.asyncio
async def test_update_without_state_keeps_the_light_as_it_is():
    entity = _light(sta="on")

    await entity._handle_realtime_update([{"ID": "9", "STA": "off"}, {"ID": "3", "POS": "7"}])

    assert entity.is_on
    assert entity.extra_state_attributes["raw_data"]["POS"] == "7"


@pytest.mark.asyncio
async def test_update_right_after_a_command_is_ignored_then_accepted():
    entity = _light()
    await entity.async_turn_on()

    await entity._handle_realtime_update([{"ID": "3", "STA": "off"}])
    assert entity.is_on

    entity._pending_command = ("on", 0)
    await entity._handle_realtime_update([{"ID": "3", "STA": "off"}])
    assert not entity.is_on


@pytest.mark.asyncio
async def test_flash_restores_a_light_that_was_off(quick_flash):
    entity = _light()

    await entity.async_turn_on(flash="short")

    entity.ws_manager.turnOnOutput.assert_awaited_once_with("3")
    entity.ws_manager.turnOffOutput.assert_awaited_once_with("3")
    assert not entity.is_on
    assert entity._flash_task is None


@pytest.mark.asyncio
async def test_flash_restores_the_previous_level(quick_flash):
    entity = _light(mod="AN", sta="on", pos="30")

    await entity.async_turn_on(flash="short")

    levels = [call.kwargs["brightness"] for call in entity.ws_manager.turnOnOutput.await_args_list]
    assert levels == [100, 30]
    assert entity.is_on
    entity.ws_manager.turnOffOutput.assert_not_awaited()


@pytest.mark.asyncio
async def test_flash_on_a_dimmer_that_was_off_keeps_the_remembered_level(quick_flash):
    entity = _light(mod="AN", pos="30")

    await entity.async_turn_on(flash="short")

    assert not entity.is_on
    assert entity.extra_state_attributes["raw_data"]["POS"] == "30"


@pytest.mark.asyncio
async def test_flash_with_an_unreadable_level_turns_the_light_back_on(quick_flash):
    entity = _light(mod="AN", sta="on", pos="??")

    await entity.async_turn_on(flash="short")

    assert entity.ws_manager.turnOnOutput.await_args_list[-1].kwargs == {}
    assert entity.is_on


@pytest.mark.asyncio
async def test_unknown_flash_mode_sends_nothing():
    entity = _light()

    await entity.async_turn_on(flash="disco")

    entity.ws_manager.turnOnOutput.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["async_turn_off", "async_will_remove_from_hass"])
async def test_a_running_flash_is_stopped(quick_flash, stop):
    entity = _light()
    flashing = asyncio.create_task(entity.async_turn_on(flash="long"))
    await asyncio.sleep(0.01)

    await asyncio.wait_for(getattr(entity, stop)(), 1)
    await asyncio.wait_for(flashing, 1)

    assert not entity.is_on
    assert entity._flash_task is None
    entity.ws_manager.turnOffOutput.assert_awaited()


@pytest.mark.asyncio
async def test_finished_flash_task_is_forgotten():
    entity = _light()
    entity._flash_task = asyncio.create_task(asyncio.sleep(0))
    await entity._flash_task

    await entity._cancel_flash()

    assert entity._flash_task is None


@pytest.mark.asyncio
async def test_commands_do_nothing_while_disconnected():
    entity = _light(available=False)

    await entity.async_turn_on()
    await entity.async_turn_off()

    entity.ws_manager.turnOnOutput.assert_not_awaited()
    entity.ws_manager.turnOffOutput.assert_not_awaited()


@pytest.mark.asyncio
async def test_setup_failure_is_logged_not_raised(caplog):
    hass = MagicMock()
    hass.data = {}

    await light.async_setup_entry(hass, MagicMock(), MagicMock())

    assert "Error setting up lights" in caplog.text


@pytest.mark.asyncio
async def test_discovery_without_news_or_with_errors_adds_nothing():
    ws_manager = MagicMock()
    ws_manager.getLights = AsyncMock(return_value=[{"ID": "1"}])
    hass = MagicMock()
    hass.data = {"ksenia_lares": {"e": {"ws_manager": ws_manager}}}
    add = MagicMock()
    await light.async_setup_entry(hass, MagicMock(entry_id="e"), add)
    discover = ws_manager.register_listener.call_args[0][1]

    await discover([])
    ws_manager.getLights.side_effect = RuntimeError("gone")
    await discover([])

    assert add.call_count == 1
