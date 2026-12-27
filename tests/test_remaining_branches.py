"""Less travelled paths: late arrivals, repeated events and odd replies."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.ksenia_lares import binary_sensor, config_flow, light
from custom_components.ksenia_lares.light import KseniaLightEntity
from custom_components.ksenia_lares.websocketmanager import WebSocketManager

MODULE = "custom_components.ksenia_lares.websocketmanager"


def _manager():
    return WebSocketManager("192.168.1.50", "1234", 443, MagicMock())


def _light():
    ws_manager = MagicMock()
    ws_manager.available = True
    entity = KseniaLightEntity(ws_manager, {"ID": "3", "STA": "off"}, base_id="mac")
    entity.async_write_ha_state = MagicMock()
    return entity


@pytest.mark.asyncio
async def test_firmware_sensor_is_added_when_the_panel_reports_updates():
    ws_manager = MagicMock()
    ws_manager.getSensor = AsyncMock(return_value=[])
    ws_manager.getSwitches = AsyncMock(return_value=[])
    ws_manager.get_cached_data.side_effect = lambda key: (
        [{"ID": "1"}] if key == "STATUS_UPDATE" else []
    )
    hass, entry = MagicMock(), MagicMock()
    hass.data = {"ksenia_lares": {"e": {"ws_manager": ws_manager}}}
    entry.entry_id = "e"
    entry.data = {"Platforms to setup": ["binary_sensor"]}
    add = MagicMock()

    await binary_sensor.async_setup_entry(hass, entry, add)

    added = [type(e).__name__ for call in add.call_args_list for e in call.args[0]]
    assert "KseniaFirmwareUpdateBinarySensor" in added


@pytest.mark.asyncio
async def test_siren_update_without_a_state_keeps_the_previous_one():
    entity = binary_sensor.KseniaSirenBinarySensorEntity.__new__(
        binary_sensor.KseniaSirenBinarySensorEntity
    )
    entity._id, entity._sensor_type, entity._is_on = "1", "siren", True
    entity._raw_data = {"ID": "1"}
    entity.async_write_ha_state = MagicMock()

    await entity._handle_realtime_update([{"ID": "1"}])

    assert entity._is_on is True


@pytest.mark.asyncio
async def test_update_after_an_old_command_wins():
    entity = _light()
    entity._pending_command = ("on", 0)

    await entity._handle_realtime_update([{"ID": "3", "STA": "ON"}])

    assert entity._state is True
    assert entity._pending_command is None


@pytest.mark.asyncio
async def test_flash_cancelled_by_a_newer_one(monkeypatch):
    monkeypatch.setattr(light, "FLASH_DURATIONS", {"short": 60})
    entity = _light()
    entity.ws_manager.turnOnOutput = AsyncMock()
    entity.ws_manager.turnOffOutput = AsyncMock()

    first = asyncio.create_task(entity._start_flash("short"))
    await asyncio.sleep(0.01)
    second = asyncio.create_task(entity._start_flash("short"))
    await asyncio.sleep(0.01)

    assert first.done()
    assert not second.done()
    await entity._cancel_flash()
    await second


@pytest.mark.asyncio
async def test_reconfigure_first_shows_the_stored_settings():
    flow = config_flow.KseniaConfigFlow()
    entry = MagicMock()
    entry.data = {"host": "192.168.1.50", "pin": "1234"}
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_entry.return_value = entry
    flow.context = {"entry_id": "1"}

    result = await flow.async_step_reconfigure()

    assert result["type"] == "form"


@pytest.mark.asyncio
async def test_bypass_arming_that_succeeds_keeps_the_zones_out():
    manager = _manager()
    manager._open_temp_connection = AsyncMock()
    manager._cleanup_temp_connection = AsyncMock()
    manager._bypass_zone_on = AsyncMock(return_value=True)
    manager._run_scenario_on = AsyncMock(return_value=True)

    with patch(f"{MODULE}.ws_login", AsyncMock(return_value=(5, None))):
        assert await manager.arm_with_bypass("1", "9999", ["7"])

    manager._bypass_zone_on.assert_awaited_once()


def test_stale_request_without_a_future_is_dropped():
    manager = _manager()
    manager._pending_reads = {"1": {"created_at": -1000.0}}

    manager._purge_all_stale_requests()
    manager._set_cache_timestamp("other")

    assert manager._pending_reads == {}
    assert manager._readData_timestamp == 0


@pytest.mark.asyncio
async def test_clear_reply_without_the_request_id():
    manager = _manager()
    future = asyncio.get_running_loop().create_future()
    manager._pending_commands = {
        "1": {"future": future, "message": {"PAYLOAD_TYPE": "X"}, "created_at": 1e18}
    }

    await manager.handle_message(
        {"CMD": "CMD_USR_RES", "ID": "9", "PAYLOAD_TYPE": "X", "PAYLOAD": {"RESULT": "OK"}}
    )

    assert future.result() is True


@pytest.mark.asyncio
async def test_system_version_reply_without_the_request_id():
    manager = _manager()
    future = asyncio.get_running_loop().create_future()
    manager._pending_version_requests = {"1": {"future": future}}

    manager._handle_system_version_response({"ID": "9"})
    manager._handle_system_version_response({"ID": "9"})

    assert future.done()


@pytest.mark.asyncio
async def test_system_version_when_waiting_for_data_fails():
    manager = _manager()
    manager.wait_for_initial_data = AsyncMock(side_effect=RuntimeError("x"))

    assert await manager.getSystemVersion() == {}


@pytest.mark.asyncio
async def test_update_with_no_command_in_flight():
    entity = _light()

    await entity._handle_realtime_update([{"ID": "3", "STA": "ON"}])

    assert entity._state is True


@pytest.mark.asyncio
async def test_flash_cancelled_before_it_starts():
    entity = _light()
    entity.ws_manager.turnOnOutput = AsyncMock()

    running = asyncio.create_task(entity._start_flash("short"))
    await asyncio.sleep(0)
    entity._flash_task.cancel()
    await running

    entity.ws_manager.turnOnOutput.assert_not_awaited()
    assert entity._flash_task is None


@pytest.mark.asyncio
async def test_finished_flash_leaves_a_newer_one_alone(monkeypatch):
    monkeypatch.setattr(light, "FLASH_DURATIONS", {"short": 0.01})
    entity = _light()
    entity.ws_manager.turnOnOutput = AsyncMock()
    entity.ws_manager.turnOffOutput = AsyncMock()
    newer = MagicMock()

    running = asyncio.create_task(entity._start_flash("short"))
    await asyncio.sleep(0)
    entity._flash_task = newer
    await running

    assert entity._flash_task is newer
