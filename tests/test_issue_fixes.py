"""Regression tests for reported issues."""

import asyncio
import json
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.ksenia_lares import wscall
from custom_components.ksenia_lares.const import BINARY_ZONE_CATS, DOMAIN
from custom_components.ksenia_lares.websocketmanager import WebSocketManager

_LOG = logging.getLogger("test")


def _manager(**kwargs):
    return WebSocketManager("192.168.1.2", "123456", 443, _LOG, **kwargs)


def _hass_with(manager, entry_id="abc"):
    hass = MagicMock()
    hass.data = {DOMAIN: {entry_id: {"ws_manager": manager}}}
    return hass


# --- #105 / #108: initial state must not be lost ------------------------------


async def test_realtime_registration_snapshot_is_cached():
    mgr = _manager()
    mgr._readData = {"TEMPERATURES": [{"ID": "1", "ID_TH": "1"}]}
    mgr._pending_realtime["7"] = {
        "future": asyncio.get_running_loop().create_future(),
        "message": {"CMD": "REALTIME", "PAYLOAD_TYPE": "REGISTER"},
    }

    await mgr.handle_message(
        {
            "CMD": "REALTIME_RES",
            "ID": "7",
            "PAYLOAD_TYPE": "REGISTER_ACK",
            "PAYLOAD": {
                "STATUS_TEMPERATURES": [{"ID": "1", "TEMP": "19.4"}],
                "STATUS_PANEL": [{"ID": "1", "M": "13.8"}],
            },
        }
    )

    assert mgr.get_cached_data("STATUS_TEMPERATURES")[0]["TEMP"] == "19.4"
    assert mgr.get_cached_data("STATUS_PANEL")[0]["M"] == "13.8"
    assert mgr._realtime_registered


async def test_partial_update_keeps_nested_thermostat_fields():
    mgr = _manager()
    mgr._readData = {}
    await mgr._handle_data_update(
        {"STATUS_TEMPERATURES": [{"ID": "1", "THERM": {"ACT_MODEL": "MAN", "OUT_STATUS": "OFF"}}]}
    )
    await mgr._handle_data_update(
        {"STATUS_TEMPERATURES": [{"ID": "1", "THERM": {"OUT_STATUS": "ON"}}]}
    )

    therm = mgr.get_cached_data("STATUS_TEMPERATURES")[0]["THERM"]
    assert therm == {"ACT_MODEL": "MAN", "OUT_STATUS": "ON"}


async def _answer_reads(mgr_pending, sent, fail_types=()):
    """Fake panel: resolve every READ with empty lists for the requested types."""

    async def send(raw):
        msg = json.loads(raw)
        types = msg["PAYLOAD"]["TYPES"]
        sent.append(types)
        future = mgr_pending[msg["ID"]]["future"]
        if set(types) & set(fail_types):
            future.set_exception(TimeoutError())
        else:
            future.set_result({"PAYLOAD": {t: [] for t in types}})

    return send


async def test_read_is_split_in_small_requests_and_merged():
    pending, sent = {}, []
    ws = MagicMock()
    ws.send = await _answer_reads(pending, sent)

    data = await wscall.readData(ws, 1, _LOG, pending_reads=pending)

    assert all(len(types) <= 15 for types in sent)
    assert set(wscall.READ_TYPES) <= set(data)


async def test_read_survives_failure_of_optional_types():
    pending, sent = {}, []
    ws = MagicMock()
    ws.send = await _answer_reads(pending, sent, fail_types=("STATUS_UPDATE",))

    data = await wscall.readData(ws, 1, _LOG, pending_reads=pending)

    assert "ZONES" in data and "STATUS_TEMPERATURES" in data


# --- Options flow and diagnostics with per-entry data --------------------------


async def test_diagnostics_finds_manager_of_the_entry(monkeypatch):
    from custom_components.ksenia_lares import diagnostics

    mgr = _manager()
    mgr.getSystemVersion = AsyncMock(return_value={"MODEL": "x", "MAC": "AA-BB-CC-DD-EE-FF"})
    mgr._readData = {"OUTPUTS": [{"ID": "1", "CAT": "ROLL"}]}
    monkeypatch.setattr(diagnostics, "_collect_entity_diagnostics", lambda h, e: {})
    entry = MagicMock(entry_id="abc", data={"host": "1.2.3.4", "pin": "999999"}, options={})

    result = await diagnostics.async_get_config_entry_diagnostics(_hass_with(mgr), entry)

    assert result["websocket_data"]["panel_data"]["OUTPUTS"] == [{"ID": "1", "CAT": "ROLL"}]
    dumped = json.dumps(result)
    assert "999999" not in dumped and "AA-BB-CC-DD-EE-FF" not in dumped


async def test_options_flow_finds_manager_of_the_entry():
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler

    mgr = MagicMock()
    mgr.getScenarios = AsyncMock(return_value=[{"ID": "3", "CAT": "PARTIAL", "DES": "Home"}])

    class Flow(KseniaOptionsFlowHandler):
        config_entry = MagicMock(entry_id="abc", options={})

    flow = Flow()
    flow.hass = _hass_with(mgr)

    result = await flow.async_step_init()

    assert result["type"] == "form"


# --- #93: supervisor login -----------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"), [({}, "USER"), ({"login_type": "supervisor"}, "IP_SUPERV")]
)
async def test_login_payload_type(kwargs, expected):
    ws = AsyncMock()
    ws.recv.return_value = json.dumps(
        {"CMD": "LOGIN_RES", "PAYLOAD": {"RESULT": "OK", "ID_LOGIN": "4"}}
    )

    await wscall.ws_login(ws, "4DC65C", _LOG, **kwargs)

    assert json.loads(ws.send.call_args[0][0])["PAYLOAD_TYPE"] == expected


def test_manager_stores_login_type():
    assert _manager()._login_type == "user"
    assert _manager(login_type="supervisor")._login_type == "supervisor"


# --- #114: flood and roller shutter cord zones ---------------------------------


def test_flood_and_cord_zones_are_binary_sensors():
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass

    from custom_components.ksenia_lares.binary_sensor import KseniaZoneBinarySensorEntity

    assert {"FLOOD", "PER"} <= BINARY_ZONE_CATS
    mgr = MagicMock()
    flood = KseniaZoneBinarySensorEntity(mgr, {"ID": "44", "STA": "A"}, "flood", base_id="m")
    cord = KseniaZoneBinarySensorEntity(mgr, {"ID": "22", "STA": "R"}, "per", base_id="m")
    assert flood.device_class == BinarySensorDeviceClass.MOISTURE and flood.is_on
    assert cord.device_class == BinarySensorDeviceClass.MOVING and not cord.is_on


# --- #100: failed arming without an exit delay ----------------------------------


def _failure_sensor(open_state="A"):
    from custom_components.ksenia_lares.sensor import KseniaPartitionArmingFailureSensor

    mgr = _manager()
    mgr.getSensor = AsyncMock(
        return_value=[{"ID": "1", "DES": "Window", "CAT": "WINDOW", "PRT": "1", "STA": open_state}]
    )
    sensor = KseniaPartitionArmingFailureSensor(mgr, {"ID": "1", "DES": "P1"}, base_id="m")
    sensor.hass = MagicMock()
    sensor.async_write_ha_state = MagicMock()
    return sensor


@pytest.mark.parametrize("extra", [{"PRT": "1"}, {}])
async def test_immediate_arming_failure_is_recorded_and_fires_event(extra):
    sensor = _failure_sensor()
    await sensor._handle_logs_update([{"ID": "10", "TYPE": "CODEOK"}])

    await sensor._handle_logs_update([{"ID": "11", "TYPE": "PARMF", **extra}])

    assert sensor.native_value is not None
    assert sensor.extra_state_attributes["open_zones"] == ["Window"]
    event, data = sensor.hass.bus.async_fire.call_args[0]
    assert event == "ksenia_lares_arming_failed" and data["open_zones"] == ["Window"]


async def test_old_failures_in_the_log_are_ignored_at_startup():
    sensor = _failure_sensor()
    await sensor._handle_logs_update([{"ID": "11", "TYPE": "PARMF", "PRT": "1"}])
    assert sensor.native_value is None


# --- #112: arm custom bypass ----------------------------------------------------

_ZONES = [
    {"ID": "1", "CAT": "WINDOW", "PRT": "1", "STA": "A", "BYP": "NO", "BYP_EN": "T"},
    {"ID": "2", "CAT": "DOOR", "PRT": "1", "STA": "R", "BYP": "NO", "BYP_EN": "T"},
    {"ID": "3", "CAT": "IMOV", "PRT": "1", "STA": "A", "BYP": "NO", "BYP_EN": "T"},
    {"ID": "4", "CAT": "PMC", "PRT": "1", "STA": "A", "BYP": "MAN_M", "BYP_EN": "T"},
    {"ID": "5", "CAT": "PMC", "PRT": "1", "STA": "A", "BYP": "NO", "BYP_EN": "F"},
]


def _panel(enabled=True):
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel

    mgr = MagicMock()
    mgr.get_cached_data = lambda key: _ZONES if key in ("ZONES", "STATUS_ZONES") else []
    mgr.getSensor = AsyncMock(return_value=_ZONES)
    mgr.arm_with_bypass = AsyncMock(return_value=True)
    mgr.bypass_zone = AsyncMock(return_value=True)
    panel = KseniaAlarmControlPanel(mgr, {"ARM": "2"}, base_id="m", allow_bypass_arming=enabled)
    panel.async_write_ha_state = MagicMock()
    return panel


def test_custom_bypass_is_opt_in():
    from homeassistant.components.alarm_control_panel.const import (
        AlarmControlPanelEntityFeature as Feature,
    )

    assert not _panel(False).supported_features & Feature.ARM_CUSTOM_BYPASS
    assert _panel(True).supported_features & Feature.ARM_CUSTOM_BYPASS


async def test_custom_bypass_bypasses_only_open_bypassable_openings():
    panel = _panel()

    await panel.async_alarm_arm_custom_bypass("123456")

    panel.ws_manager.arm_with_bypass.assert_awaited_once_with("2", "123456", ["1"])


async def test_bypassed_zones_are_restored_only_after_a_real_disarm():
    panel = _panel()
    await panel.async_alarm_arm_custom_bypass("123456")

    # Still disarmed while the arming sequence is starting: nothing to restore
    await panel._handle_system_status_update([{"ARM": {"S": "D"}}])
    panel.ws_manager.bypass_zone.assert_not_awaited()

    await panel._handle_system_status_update([{"ARM": {"S": "T"}}])
    await panel._handle_system_status_update([{"ARM": {"S": "D"}}])
    await panel._restore_task
    panel.ws_manager.bypass_zone.assert_awaited_once_with("1", "NO")


async def test_arm_with_bypass_uses_user_pin_and_rolls_back_on_failure(monkeypatch):
    from custom_components.ksenia_lares import websocketmanager as wm

    mgr = _manager()
    sent = []
    ws = AsyncMock()

    async def send(raw):
        sent.append(json.loads(raw))

    async def recv():
        last = sent[-1]
        ok = "OK" if last["PAYLOAD_TYPE"] != "CMD_EXE_SCENARIO" else "FAIL"
        cmd = "LOGIN_RES" if last["CMD"] == "LOGIN" else f"{last['CMD']}_RES"
        return json.dumps({"CMD": cmd, "PAYLOAD": {"RESULT": ok, "ID_LOGIN": "9"}})

    ws.send.side_effect = send
    ws.recv.side_effect = recv
    monkeypatch.setattr(wm, "ws_connect", AsyncMock(return_value=ws))

    assert await mgr.arm_with_bypass("2", "654321", ["1"]) is False

    byp = [m["PAYLOAD"] for m in sent if m["PAYLOAD_TYPE"] == "CMD_BYP_ZONE"]
    assert [p["ZONE"]["BYP"] for p in byp] == ["MAN_M", "NO"]
    assert {p["PIN"] for p in byp} == {"654321"}


# --- #113: firmware updates ------------------------------------------------------


@pytest.mark.parametrize(("available", "expected"), [("1.129.0", True), ("1.128.9", False)])
async def test_firmware_update_sensor(available, expected):
    from custom_components.ksenia_lares.binary_sensor import KseniaFirmwareUpdateBinarySensor

    mgr = MagicMock()
    sensor = KseniaFirmwareUpdateBinarySensor(mgr, "1.128.9", base_id="m")
    sensor.async_write_ha_state = MagicMock()

    await sensor._handle_update([{"ID": "1", "AVAILABLE_VERS": {"PANEL": available}}])

    assert sensor.is_on is expected


async def test_firmware_update_sensor_flags_bus_peripherals():
    from custom_components.ksenia_lares.binary_sensor import KseniaFirmwareUpdateBinarySensor

    mgr = MagicMock()
    mgr.get_cached_data = lambda key: (
        [{"ID": "1", "DES": "Keypad", "UA": "T", "FW": "1.0"}] if key == "BUS_UIS" else []
    )
    sensor = KseniaFirmwareUpdateBinarySensor(mgr, "1.128.9", base_id="m")
    sensor._check_peripherals()

    assert sensor.is_on
    assert sensor.extra_state_attributes["devices_with_update"] == ["Keypad"]


async def test_open_zones_attribute_follows_zone_updates():
    panel = _panel()
    panel.async_get_last_state = AsyncMock(return_value=None)
    await panel.async_added_to_hass()
    listeners = {c.args[0]: c.args[1] for c in panel.ws_manager.register_listener.call_args_list}
    panel.async_write_ha_state.reset_mock()

    await listeners["zones"]([{"ID": "1", "STA": "A"}])

    panel.async_write_ha_state.assert_called_once()
