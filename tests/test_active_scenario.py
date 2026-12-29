"""Sensor naming the scenario that armed the system (discussion #129)."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

from custom_components.ksenia_lares.sensor import (
    KseniaActiveScenarioSensor,
    _add_active_scenario_sensor,
)

SCENARIOS = [
    {"ID": "1", "DES": "Disinserimento", "CAT": "DISARM"},
    {"ID": "2", "DES": "Totale temporizzato", "CAT": "ARM"},
    {"ID": "3", "DES": "Totale notte", "CAT": "ARM"},
    {"ID": "4", "DES": "Modo Notte", "CAT": "PARTIAL"},
    {"ID": "5", "DES": "Luci sirena", "CAT": "GEN"},
]


def _log(log_id, event, user="Andrea", keypad="Tastiera Ingresso"):
    return {
        "ID": str(log_id),
        "TYPE": "SCENARIO",
        "EV": event,
        "I1": user,
        "I2": keypad,
        "DATA": "03/03/2026",
        "TIME": "07:33:10",
    }


def _sensor(arm="D", logs=()):
    manager = MagicMock()
    manager.get_cached_data = MagicMock(
        side_effect=lambda key: {
            "SCENARIOS": SCENARIOS,
            "STATUS_SYSTEM": [{"ID": "1", "ARM": {"D": "", "S": arm}}],
        }.get(key, [])
    )
    manager.getLastLogs = AsyncMock(return_value=list(logs))
    sensor = KseniaActiveScenarioSensor(manager, base_id="m")
    sensor.hass = MagicMock()
    sensor.async_write_ha_state = MagicMock()
    return sensor


def _system(state):
    return [{"ID": "1", "ARM": {"D": "Totale", "S": state}}]


async def _settle(sensor):
    while sensor._fetch_task and not sensor._fetch_task.done():
        await sensor._fetch_task


async def test_shows_the_scenario_that_armed_the_system():
    sensor = _sensor()
    await sensor._handle_logs_update([_log(10, "Totale notte")])
    assert sensor.native_value is None  # not armed yet

    await sensor._handle_system_update(_system("T"))

    assert sensor.native_value == "Totale notte"
    assert sensor.extra_state_attributes == {
        "scenario_id": "3",
        "category": "ARM",
        "executed_by": "Andrea",
        "source": "Tastiera Ingresso",
        "executed_at": "03/03/2026 07:33:10",
    }
    await _settle(sensor)


async def test_tells_two_total_scenarios_apart():
    sensor = _sensor(arm="T")
    await sensor._handle_logs_update([_log(10, "Totale temporizzato")])
    assert sensor.native_value == "Totale temporizzato"

    # newest first, as the panel sends them
    await sensor._handle_logs_update([_log(12, "Totale notte"), _log(10, "Totale temporizzato")])
    assert sensor.native_value == "Totale notte"


async def test_ignores_other_events_and_non_arming_scenarios():
    sensor = _sensor(arm="T")
    await sensor._handle_logs_update(
        [
            _log(13, "Inserimento partizione"),
            _log(12, "Luci sirena"),
            {"ID": "bad", "EV": "Totale notte"},
            _log(11, "Totale notte"),
        ]
    )
    assert sensor.native_value == "Totale notte"


async def test_disarming_clears_the_scenario_and_an_old_entry_does_not_bring_it_back():
    sensor = _sensor(arm="T", logs=[_log(10, "Totale notte")])
    await sensor._handle_logs_update([_log(10, "Totale notte")])

    await sensor._handle_system_update(_system("D"))
    await _settle(sensor)
    await sensor._handle_system_update(_system("T"))  # armed without a scenario
    await _settle(sensor)

    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {}


async def test_a_newer_disarm_scenario_wins():
    sensor = _sensor(arm="T")
    await sensor._handle_logs_update([_log(11, "Disinserimento"), _log(10, "Totale notte")])
    assert sensor.native_value is None


async def test_scenario_logged_before_the_system_reports_armed_is_kept():
    sensor = _sensor()
    await sensor._handle_logs_update([_log(10, "Modo Notte")])
    await sensor._handle_system_update(_system("D"))  # still disarmed, not a transition
    await sensor._handle_system_update(_system("P_OUT"))
    assert sensor.native_value == "Modo Notte"
    await _settle(sensor)


async def test_arm_changes_fetch_the_log_without_blocking_the_listener():
    sensor = _sensor(logs=[_log(10, "Totale notte")])

    await sensor._handle_system_update(_system("T_OUT"))
    assert not sensor.ws_manager.getLastLogs.await_count  # runs apart
    await _settle(sensor)

    assert sensor.native_value == "Totale notte"
    sensor.ws_manager.getLastLogs.assert_awaited_once_with(count=45)


async def test_partition_changes_fetch_the_log_only_when_the_arming_changes():
    sensor = _sensor(arm="T", logs=[_log(10, "Totale notte")])
    await sensor._handle_partition_update([{"ID": "1", "ARM": "DA"}])
    await _settle(sensor)
    await sensor._handle_partition_update([{"ID": "1", "ARM": "DA", "AST": "OK"}, {"ID": "2"}])
    await _settle(sensor)
    assert sensor.ws_manager.getLastLogs.await_count == 1

    await sensor._handle_partition_update([{"ID": "1", "ARM": "IA"}])
    await _settle(sensor)
    assert sensor.ws_manager.getLastLogs.await_count == 2


async def test_a_change_during_a_fetch_triggers_another_one():
    sensor = _sensor()
    release = asyncio.Event()

    async def slow(count):
        await release.wait()
        return []

    sensor.ws_manager.getLastLogs = AsyncMock(side_effect=slow)
    await sensor._handle_system_update(_system("T_OUT"))
    await asyncio.sleep(0)
    await sensor._handle_system_update(_system("T"))
    release.set()
    await _settle(sensor)

    assert sensor.ws_manager.getLastLogs.await_count == 2


async def test_added_to_hass_reads_the_current_state_and_removal_cancels_the_fetch():
    sensor = _sensor(arm="T", logs=[_log(10, "Totale notte")])
    await sensor.async_added_to_hass()
    await _settle(sensor)
    assert sensor.native_value == "Totale notte"
    registered = {c.args[0] for c in sensor.ws_manager.register_listener.call_args_list}
    assert {"systems", "partitions", "event_logs"} <= registered


    async def hang(count):
        await asyncio.sleep(60)

    sensor.ws_manager.getLastLogs = AsyncMock(side_effect=hang)
    await sensor._handle_system_update(_system("D"))
    await asyncio.sleep(0)
    await sensor.async_will_remove_from_hass()
    await asyncio.sleep(0)
    assert sensor._fetch_task.cancelled()


async def test_created_only_when_the_panel_has_arming_scenarios():
    manager = MagicMock()
    manager.getScenarios = AsyncMock(return_value=SCENARIOS)
    entities: list = []
    await _add_active_scenario_sensor(manager, None, "m", entities)
    assert [e.unique_id for e in entities] == ["m_active_scenario"]

    manager.getScenarios = AsyncMock(return_value=[SCENARIOS[0], SCENARIOS[4]])
    entities = []
    await _add_active_scenario_sensor(manager, None, "m", entities)
    assert entities == []


async def test_updates_without_arm_data_and_removal_before_any_fetch_are_harmless():
    sensor = _sensor(arm="T")

    await sensor._handle_system_update([{"ID": "1", "TEMP": {"IN": "20.0"}}])
    await sensor.async_will_remove_from_hass()

    assert sensor._fetch_task is None
    sensor.async_write_ha_state.assert_not_called()
