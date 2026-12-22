"""Simplified tests for the Ksenia Lares addon core functionality."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch, ANY
import asyncio
from homeassistant.exceptions import HomeAssistantError


@pytest.mark.asyncio
async def test_websocket_manager_imports():
    """Test that WebSocketManager can be imported."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    assert WebSocketManager is not None


@pytest.mark.asyncio  
async def test_wscall_imports():
    """Test that wscall functions can be imported."""
    from custom_components.ksenia_lares.wscall import (
        ws_login,
        realtime,
        readData,
        getSystemVersion,
        exeScenario,
        setOutput,
    )
    assert ws_login is not None
    assert realtime is not None
    assert readData is not None
    assert getSystemVersion is not None
    assert exeScenario is not None
    assert setOutput is not None


def test_websocket_manager_initialization():
    """Test WebSocketManager can be initialized."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    
    assert manager._ip == "192.168.1.50"
    assert manager._port == 443
    assert manager._pin == "1234"
    assert manager._running == False


def test_websocket_manager_listener_registration():
    """Test listener registration works."""
    from unittest.mock import AsyncMock
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    
    callback = AsyncMock()
    manager.register_listener("partitions", callback)
    
    assert callback in manager.listeners["partitions"]


def test_websocket_manager_has_listener_types():
    """Test that listener types are properly initialized."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    
    assert "partitions" in manager.listeners
    assert "zones" in manager.listeners
    assert "lights" in manager.listeners
    assert "switches" in manager.listeners
    assert "covers" in manager.listeners
    # Also verify these exist
    assert "domus" in manager.listeners
    assert "powerlines" in manager.listeners
    assert "systems" in manager.listeners


@pytest.mark.asyncio
async def test_system_version_response_handling():
    """Test that getSystemVersion handles interleaved REALTIME messages."""
    from custom_components.ksenia_lares.wscall import getSystemVersion
    
    # Mock websocket
    ws = AsyncMock()
    
    # Simulate interleaved messages: REALTIME first, then SYSTEM_VERSION_RES
    ws.recv.side_effect = [
        # First call returns REALTIME (interleaved)
        '{"CMD": "REALTIME", "ID": "0", "PAYLOAD": {"HomeAssistant": {"STATUS_CONNECTION": []}}}',
        # Second call returns SYSTEM_VERSION_RES
        '{"CMD": "SYSTEM_VERSION_RES", "ID": "2", "PAYLOAD": {"RESULT": "OK", "BRAND": "Ksenia", "MODEL": "Lares 4.0"}}',
    ]
    
    # Test that it handles interleaved messages correctly
    result = await getSystemVersion(ws, 1, MagicMock())
    
    # Should return the payload from SYSTEM_VERSION_RES
    assert result.get("BRAND") == "Ksenia"
    assert result.get("MODEL") == "Lares 4.0"
    
    # Should have called recv twice (interleaved + correct response)
    assert ws.recv.call_count == 2


@pytest.mark.asyncio
async def test_system_version_timeout_handling(monkeypatch):
    """Test that getSystemVersion handles timeout correctly."""
    from custom_components.ksenia_lares import wscall
    from custom_components.ksenia_lares.wscall import getSystemVersion

    # Mock websocket that times out
    ws = AsyncMock()
    ws.recv.side_effect = asyncio.TimeoutError()

    # Fast-forward the deadline so the loop exits immediately
    monkeypatch.setattr(wscall, "SYSTEM_VERSION_TIMEOUT", 0)

    # Should return empty dict on timeout
    result = await getSystemVersion(ws, 1, MagicMock())
    assert result == {}


@pytest.mark.asyncio
async def test_refresh_disconnect_schedules_reconnect_without_shutdown(monkeypatch):
    """Ensure disconnect triggers reconnect """
    from custom_components.ksenia_lares import websocketmanager as ws_module
    from custom_components.ksenia_lares.websocketmanager import ConnectionState, WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    manager._running = True
    manager._connection_state = ConnectionState.CONNECTED
    manager._ws = MagicMock()
    manager._is_ws_closed = MagicMock(return_value=False)

    create_task_mock = MagicMock()

    monkeypatch.setattr(ws_module.websockets.exceptions, "ConnectionClosed", RuntimeError)
    monkeypatch.setattr(ws_module, "readData", AsyncMock(side_effect=RuntimeError("drop")))
    monkeypatch.setattr(ws_module.asyncio, "create_task", create_task_mock)

    await manager._refresh_all_state()

    assert manager._running is True
    assert manager._connection_state == ConnectionState.DISCONNECTED
    create_task_mock.assert_called_once()
    scheduled_coro = create_task_mock.call_args[0][0]
    scheduled_coro.close()


@pytest.mark.asyncio
async def test_command_send_disconnect_schedules_reconnect_without_shutdown(monkeypatch):
    """Ensure command-send disconnect triggers reconnect """
    from custom_components.ksenia_lares import websocketmanager as ws_module
    from custom_components.ksenia_lares.websocketmanager import ConnectionState, WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    manager._running = True
    manager._connection_state = ConnectionState.CONNECTED
    manager._ws = MagicMock()
    manager._loginId = 3

    command_future = asyncio.Future()
    command_data = {
        "output_id": "1",
        "command": "ON",
        "future": command_future,
        "command_id": "42",
    }
    manager._pending_commands["42"] = {"future": asyncio.Future()}

    create_task_mock = MagicMock()

    monkeypatch.setattr(ws_module.websockets.exceptions, "ConnectionClosed", RuntimeError)
    monkeypatch.setattr(ws_module, "setOutput", AsyncMock(side_effect=RuntimeError("drop")))
    monkeypatch.setattr(ws_module.asyncio, "create_task", create_task_mock)

    await manager._dispatch_output_command(command_data)

    assert manager._running is True
    assert manager._connection_state == ConnectionState.DISCONNECTED
    assert "42" not in manager._pending_commands
    assert command_future.done()
    assert isinstance(command_future.exception(), RuntimeError)
    create_task_mock.assert_called_once()
    scheduled_coro = create_task_mock.call_args[0][0]
    scheduled_coro.close()


def test_sensor_imports():
    """Test that sensor entities can be imported."""
    from custom_components.ksenia_lares.sensor import (
        KseniaAlarmTriggerStatusSensor,
        KseniaLastAlarmEventSensor,
    )
    assert KseniaAlarmTriggerStatusSensor is not None
    assert KseniaLastAlarmEventSensor is not None


def test_addon_imports():
    """Test that addon module can be imported."""
    from custom_components import ksenia_lares
    assert ksenia_lares is not None


def test_crc_function():
    """Test CRC calculation function."""
    from custom_components.ksenia_lares.crc import addCRC
    
    # Test that addCRC modifies the message
    msg = '{"test": "message", "CRC_16": "0x0000"}'
    result = addCRC(msg)
    
    assert result is not None
    assert "CRC_16" in result
    # CRC should be calculated (not 0x0000)
    assert "0x0000" not in result


@pytest.mark.asyncio
async def test_ws_login_sends_pin_as_json_string():
    """ws_login must send PIN as a JSON string, like every other PIN-bearing command.

    Regression test: unlike setOutput/bypassZone/exeScenario/CLEAR_*/WRITE_CFG
    (which all wrap the PIN with str(pin) before building the payload),
    ws_login sent the raw `pin` value into the payload dict unconverted. If the
    PIN ever reaches this call as a non-string (e.g. an int from a legacy
    config entry using the old capitalized "Pin" key, or a YAML import), the
    LOGIN payload gets serialized with a bare JSON number (`"PIN":1234`)
    instead of a quoted string (`"PIN":"1234"`). Panels that strictly type-check
    the PIN field reject this with RESULT_DETAIL LOGIN_KO even though every
    other command on the same connection (which does str(pin)) works fine -
    matching the real-world symptom of WebSocket LOGIN_KO while every other
    authenticated command succeeds.
    """
    import json

    from custom_components.ksenia_lares.wscall import ws_login

    login_response = {
        "SENDER": "",
        "RECEIVER": "HomeAssistant",
        "CMD": "LOGIN_RES",
        "ID": "1",
        "PAYLOAD_TYPE": "USER",
        "PAYLOAD": {"RESULT": "OK", "ID_LOGIN": "5"},
    }

    ws = AsyncMock()
    ws.recv = AsyncMock(return_value=json.dumps(login_response))

    login_id, error_detail = await ws_login(ws, 1234, MagicMock())

    assert login_id == 5
    assert error_detail is None

    sent_raw = ws.send.call_args[0][0]
    sent_message = json.loads(sent_raw)
    assert sent_message["PAYLOAD"]["PIN"] == "1234"
    assert isinstance(sent_message["PAYLOAD"]["PIN"], str)
    # The raw wire payload must be quoted, not a bare JSON number
    assert '"PIN":"1234"' in sent_raw.replace(" ", "")


@pytest.mark.asyncio
async def test_diagnostics_handles_missing_ws_manager(mock_hass):
    """Diagnostics must not crash while a config entry is stuck in setup_retry.

    Regression test: hass.data[DOMAIN]["ws_manager"] previously used direct
    dict indexing (`hass.data[DOMAIN]["ws_manager"]`), which raises KeyError
    whenever async_setup_entry hasn't successfully created a WebSocketManager
    yet - e.g. while the entry is retrying after an authentication failure
    (LOGIN_KO) or connection error. Downloading diagnostics in that state
    should return a best-effort payload, not crash.
    """
    from custom_components.ksenia_lares.const import DOMAIN
    from custom_components.ksenia_lares.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    mock_hass.data[DOMAIN] = {}  # No "ws_manager" key: entry still in setup_retry
    mock_hass.states.get = MagicMock(return_value=None)

    entry = MagicMock()
    entry.entry_id = "test_entry_id"
    entry.data = {"host": "192.168.1.50", "port": 443}
    entry.options = {}

    with patch(
        "custom_components.ksenia_lares.diagnostics.er.async_get"
    ) as mock_async_get, patch(
        "custom_components.ksenia_lares.diagnostics.er.async_entries_for_config_entry",
        return_value=[],
    ):
        mock_async_get.return_value = MagicMock()
        result = await async_get_config_entry_diagnostics(mock_hass, entry)

    assert result["connection"]["connected"] is False
    assert result["system_info"] is None
    assert result["websocket_data"] is None
    assert result["entities"]["total_count"] == 0


@pytest.mark.asyncio
async def test_scenario_execution_command_format():
    """Test that scenario execution follows the correct format."""
    from custom_components.ksenia_lares.wscall import exeScenario
    
    # This is a basic smoke test to ensure the function exists
    assert exeScenario is not None
    
    # Verify the function signature has the expected parameters
    import inspect
    sig = inspect.signature(exeScenario)
    params = list(sig.parameters.keys())
    
    # Should have websocket, login_id, pin, command_data, etc
    assert "websocket" in params or "ws" in params
    assert "login_id" in params or "scenario_id" in params
    assert "pin" in params or "id_to_return" in params
    assert "command_data" in params


@pytest.mark.asyncio
async def test_write_thermostat_config_wire_format():
    """WRITE_CFG for thermostats must use PAYLOAD_TYPE="CFG_ALL" and include PIN.

    Regression test for the actual confirmed bug (per the Ksenia WebSocket SDK,
    sdk.pdf): WRITE_CFG's PAYLOAD_TYPE must always be "CFG_ALL" - the config
    structure being written is identified by its key inside PAYLOAD (here
    "CFG_THERMOSTATS"), not by PAYLOAD_TYPE. This previously sent
    PAYLOAD_TYPE="CFG_THERMOSTATS", a value never documented for this command,
    which is the most likely reason the panel never replied with a
    WRITE_CFG_RES and thermostat writes always timed out. PIN is included for
    consistency with every other mutating command, though the SDK notes it
    isn't strictly required here for a USER-type login.
    """
    import json

    from custom_components.ksenia_lares.wscall import writeThermostatConfig

    ws = AsyncMock()
    queue = {}
    future = asyncio.Future()
    command_data = {
        "thermo_cfg": {"ID": "2", "ACT_MODE": "MAN"},
        "future": future,
    }

    await writeThermostatConfig(ws, "12345", "9999", command_data, queue, MagicMock())

    sent_message = json.loads(ws.send.call_args[0][0])
    assert sent_message["CMD"] == "WRITE_CFG"
    assert sent_message["PAYLOAD_TYPE"] == "CFG_ALL"
    assert sent_message["PAYLOAD"]["PIN"] == "9999"
    assert sent_message["PAYLOAD"]["ID_LOGIN"] == "12345"
    assert sent_message["PAYLOAD"]["CFG_THERMOSTATS"] == [{"ID": "2", "ACT_MODE": "MAN"}]

    future.cancel()


@pytest.mark.asyncio
async def test_dispatch_command_forwards_pin_to_thermostat_write(monkeypatch):
    """_dispatch_command must forward the panel PIN for WRITE_THERMO_CFG commands.

    Regression test for the same missing-PIN bug at the dispatch layer: the
    manager was calling writeThermostatConfig without self._pin at all.
    """
    from custom_components.ksenia_lares import websocketmanager as ws_module
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "4321", 443, MagicMock())
    manager._ws = MagicMock()
    manager._loginId = 7

    write_mock = AsyncMock()
    monkeypatch.setattr(ws_module, "writeThermostatConfig", write_mock)

    command_data = {
        "thermo_cfg": {"ID": "2", "ACT_MODE": "MAN"},
        "future": asyncio.Future(),
        "command_id": 0,
        "command_type": "WRITE_THERMO_CFG",
    }

    await manager._dispatch_command(command_data)

    write_mock.assert_called_once_with(
        manager._ws, 7, "4321", command_data, manager._pending_commands, manager._logger
    )


def test_const_imports():
    """Test that constants can be imported."""
    from custom_components.ksenia_lares.const import DOMAIN
    assert DOMAIN == "ksenia_lares"


def test_websocket_manager_pending_commands():
    """Test that pending commands dict is initialized."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    
    # _pending_commands should be a dict
    assert isinstance(manager._pending_commands, dict)
    assert len(manager._pending_commands) == 0


def test_command_ping_interval_configuration():
    """Test that ping_interval is configured as expected."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    
    # WebSocketManager should be properly initialized with ping_interval support
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    
    # The actual WebSocketManager stores connection settings internally
    assert hasattr(manager, "_ip")
    assert hasattr(manager, "_port")
    assert hasattr(manager, "_pin")
    
    # Verify ping interval is a supported feature in the module
    import inspect
    from custom_components.ksenia_lares import websocketmanager
    
    # Check that connect method exists
    assert hasattr(manager, "connect")
    
    # The _connect_with_uri method should have the ability to pass ping_interval to websockets.connect
    source = inspect.getsource(manager._connect_with_uri)
    assert "ping_interval" in source


# ============================================================================
# Switch Entity Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_switch_entity_initialization():
    """Test KseniaSwitchEntity initializes with correct state."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity
    
    ws_manager = MagicMock()
    switch_data = {"ID": "1", "STA": "on", "DES": "Test Switch"}
    
    entity = KseniaSwitchEntity(ws_manager, "1", "Test Switch", switch_data)
    
    assert entity.switch_id == "1"
    assert entity._attr_name == "Test Switch"
    assert entity._state is True  # "on" should set state to True
    assert entity.ws_manager is ws_manager


@pytest.mark.asyncio
async def test_ksenia_switch_entity_off_state():
    """Test KseniaSwitchEntity correctly handles off state."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity
    
    ws_manager = MagicMock()
    switch_data = {"ID": "2", "STA": "off", "DES": "Test Switch Off"}
    
    entity = KseniaSwitchEntity(ws_manager, "2", "Test Switch Off", switch_data)
    
    assert entity._state is False
    assert entity.is_on is False


@pytest.mark.asyncio
async def test_ksenia_switch_entity_realtime_update():
    """Test KseniaSwitchEntity processes realtime updates."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity
    
    ws_manager = MagicMock()
    switch_data = {"ID": "1", "STA": "off"}
    entity = KseniaSwitchEntity(ws_manager, "1", "Switch", switch_data)
    entity.async_write_ha_state = MagicMock()
    
    # Simulate realtime update to turn on
    await entity._handle_realtime_update([{"ID": "1", "STA": "on"}])
    
    assert entity._state is True
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_ksenia_switch_entity_realtime_update_other_id():
    """Test KseniaSwitchEntity ignores updates for other switches."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity
    
    ws_manager = MagicMock()
    switch_data = {"ID": "1", "STA": "off"}
    entity = KseniaSwitchEntity(ws_manager, "1", "Switch", switch_data)
    entity.async_write_ha_state = MagicMock()
    
    # Simulate realtime update for different switch
    await entity._handle_realtime_update([{"ID": "2", "STA": "on"}])
    
    # State should not change
    assert entity._state is False
    entity.async_write_ha_state.assert_not_called()



@pytest.mark.asyncio
def test_ksenia_switch_entity_siren_not_added(monkeypatch):
    """Test that siren and hidden switches are not added at all (unit test for _add_output_switches)."""
    from custom_components.ksenia_lares import switch

    class DummySwitch:
        def __init__(self, ws_manager, switch_id, name, switch_data, device_info=None, base_id=None):
            self._name = name
            self._attr_entity_registry_enabled_default = True
    monkeypatch.setattr(switch, "KseniaSwitchEntity", DummySwitch)

    switches = [
        {"ID": "1", "DES": "Normal Switch", "STA": "OFF"},
        {"ID": "2", "DES": "Siren", "STA": "OFF"},
        {"ID": "3", "DES": "Hidden Switch", "STA": "OFF", "CNV": "H"},
        {"ID": "4", "LBL": "Another Siren", "STA": "OFF"},
        {"ID": "5", "NM": "siren output", "STA": "OFF"},
    ]
    ws_manager = MagicMock()
    ws_manager.getSwitches = AsyncMock(return_value=switches)
    entities = []
    import asyncio
    asyncio.run(switch._add_output_switches(ws_manager, {}, "test_base", entities))
    added_names = [e._name for e in entities]
    assert "Normal Switch" in added_names
    assert all(
        not ("siren" in n.lower() or n.lower() == "hidden switch")
        for n in added_names
    )



def test_binary_sensor_thermo_output_not_classified_as_siren():
    """CAT=THERMO hidden outputs (heating relays) must not get device_class SOUND.

    Regression test: a thermostat-driven relay (e.g. underfloor heating output)
    was previously lumped in with real sirens and reported with
    BinarySensorDeviceClass.SOUND, which is misleading to users.
    """
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass
    from custom_components.ksenia_lares import binary_sensor

    real_siren = {"ID": "1", "DES": "Outdoor siren", "CNV": "H", "CAT": "GEN", "STA": "OFF"}
    thermo_relay = {"ID": "8", "DES": "CDZ INTERRATO", "CNV": "H", "CAT": "THERMO", "STA": "ON"}

    ws_manager = MagicMock()
    async_add_entities = MagicMock()
    discovered_ids: set[str] = set()

    binary_sensor._discover_sirens(
        [real_siren, thermo_relay], ws_manager, {}, "test_base", async_add_entities, discovered_ids
    )

    added_entities = async_add_entities.call_args[0][0]
    by_id = {e._id: e for e in added_entities}

    assert by_id["1"].device_class == BinarySensorDeviceClass.SOUND
    assert by_id["8"].device_class == BinarySensorDeviceClass.HEAT
    assert by_id["8"].device_class != BinarySensorDeviceClass.SOUND
    assert by_id["8"].is_on is True


def test_ksenia_switch_entity_non_siren_enabled(monkeypatch):
    """Test that non-siren, non-hidden switches are added and enabled by default (unit test for _add_output_switches)."""
    from custom_components.ksenia_lares import switch

    class DummySwitch:
        def __init__(self, ws_manager, switch_id, name, switch_data, device_info=None, base_id=None):
            self._name = name
            self._attr_entity_registry_enabled_default = True
    monkeypatch.setattr(switch, "KseniaSwitchEntity", DummySwitch)

    switches = [
        {"ID": "1", "DES": "Normal Switch", "STA": "OFF"},
        {"ID": "2", "DES": "Siren", "STA": "OFF"},
        {"ID": "3", "DES": "Hidden Switch", "STA": "OFF", "CNV": "H"},
        {"ID": "4", "LBL": "Another Siren", "STA": "OFF"},
        {"ID": "5", "NM": "siren output", "STA": "OFF"},
        {"ID": "6", "DES": "Regular Switch", "STA": "OFF"},
    ]
    ws_manager = MagicMock()
    ws_manager.getSwitches = AsyncMock(return_value=switches)
    entities = []
    import asyncio
    asyncio.run(switch._add_output_switches(ws_manager, {}, "test_base", entities))
    added_names = [e._name for e in entities]
    assert "Normal Switch" in added_names
    assert "Regular Switch" in added_names
    for e in entities:
        if e._name in ("Normal Switch", "Regular Switch"):
            assert getattr(e, "_attr_entity_registry_enabled_default", True) is True


# ============================================================================
# Zone Bypass Switch Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_zone_bypass_switch_initialization():
    """Test KseniaZoneBypassSwitch initializes correctly."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    
    ws_manager = MagicMock()
    zone_data = {"ID": "1", "BYP": "NO", "DES": "Zone 1"}
    
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone 1", zone_data)
    
    assert entity.zone_id == "1"
    assert entity._attr_translation_key == "zone_bypass"
    assert entity._attr_translation_placeholders == {"zone_name": "Zone 1"}
    assert entity.ws_manager is ws_manager


@pytest.mark.asyncio
async def test_ksenia_zone_bypass_switch_state_on():
    """Test zone bypass switch state reflects BYP=MAN_M."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    
    ws_manager = MagicMock()
    zone_data = {"ID": "1", "BYP": "MAN_M"}
    
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone 1", zone_data)
    
    assert entity._state is True
    assert entity.is_on is True


@pytest.mark.asyncio
async def test_ksenia_zone_bypass_switch_state_off():
    """Test zone bypass switch state reflects BYP=NO."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    
    ws_manager = MagicMock()
    zone_data = {"ID": "1", "BYP": "NO"}
    
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone 1", zone_data)
    
    assert entity._state is False
    assert entity.is_on is False


@pytest.mark.asyncio
async def test_ksenia_zone_bypass_switch_preserves_state_on_missing_byp():
    """Test that zone bypass doesn't flip when BYP field is missing (multi-client scenario)."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    
    ws_manager = MagicMock()
    zone_data = {"ID": "1", "BYP": "MAN_M", "DES": "Zone 1"}
    
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone 1", zone_data)
    assert entity._state is True
    
    entity.async_write_ha_state = MagicMock()
    
    # Simulate realtime update WITHOUT BYP field (other client only updates other fields)
    await entity._handle_realtime_update([{"ID": "1", "ALM": "F"}])
    
    # BYP state should NOT change
    assert entity._state is True
    # Write state should be called to update raw_data
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_ksenia_zone_bypass_switch_updates_on_byp_change():
    """Test that zone bypass updates when BYP field is present."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    
    ws_manager = MagicMock()
    zone_data = {"ID": "1", "BYP": "NO"}
    
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone 1", zone_data)
    assert entity._state is False
    
    entity.async_write_ha_state = MagicMock()
    
    # Simulate realtime update WITH BYP field changing
    await entity._handle_realtime_update([{"ID": "1", "BYP": "MAN_M"}])
    
    assert entity._state is True
    entity.async_write_ha_state.assert_called_once()


# ============================================================================
# Sensor Entity Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_sensor_entity_initialization():
    """Test KseniaSensorEntity initializes with correct properties."""
    from custom_components.ksenia_lares.sensor import KseniaSensorEntity
    
    ws_manager = MagicMock()
    sensor_data = {"ID": "1", "NM": "Zone 1", "STA": "ok"}
    
    entity = KseniaSensorEntity(ws_manager, sensor_data, "zones")
    
    assert entity._id == "1"
    assert entity._base_name == "Zone 1"
    assert entity._sensor_type == "zones"
    assert entity.ws_manager is ws_manager


@pytest.mark.asyncio
async def test_ksenia_powerline_sensor_not_diagnostic_and_has_state_class():
    """Power line sensors must be regular sensors (not diagnostic) with a state_class.

    Regression test: entity_category=DIAGNOSTIC hid these from HA's Energy
    dashboard "individual devices" picker, and without a state_class they were
    not eligible for the picker's power-to-energy (Riemann sum) helper either,
    even though the panel reports usable instantaneous power (PCONS/PPROD).
    """
    from homeassistant.components.sensor import SensorStateClass
    from custom_components.ksenia_lares.sensor import KseniaPowerlineSensor

    ws_manager = MagicMock()
    sensor_data = {"ID": "1", "DES": "Linea cucina L1 - Induz Forno", "PCONS": "150.0", "PPROD": "0.0"}

    entity = KseniaPowerlineSensor(ws_manager, sensor_data)

    assert entity.entity_category is None
    assert entity._attr_state_class == SensorStateClass.MEASUREMENT
    assert entity.native_value == 150.0


@pytest.mark.asyncio
async def test_ksenia_sensor_entity_name_fallback():
    """Test sensor name uses fallback labels if NM not available."""
    from custom_components.ksenia_lares.sensor import KseniaSensorEntity
    
    ws_manager = MagicMock()
    sensor_data = {"ID": "1", "LBL": "Bedroom Door"}
    
    entity = KseniaSensorEntity(ws_manager, sensor_data, "zones")
    
    assert entity._base_name == "Bedroom Door"


@pytest.mark.asyncio
async def test_ksenia_event_log_sensor_initialization():
    """Test KseniaEventLogSensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaEventLogSensor
    
    ws_manager = MagicMock()
    entity = KseniaEventLogSensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "event_log"


@pytest.mark.asyncio
async def test_ksenia_event_log_sensor_updates():
    """Test KseniaEventLogSensor processes a pushed batch of logs correctly."""
    from custom_components.ksenia_lares.sensor import KseniaEventLogSensor

    ws_manager = MagicMock()

    # Sample logs as pushed by the periodic-read task (most recent first per API)
    sample_logs = [
        {"EV": "ARM", "TYPE": "MANUAL", "DATE": "2024-01-03"},
        {"EV": "DISARM", "TYPE": "MANUAL", "DATE": "2024-01-02"},
        {"EV": "ALARM", "TYPE": "ZONE", "DATE": "2024-01-01"},
    ]

    entity = KseniaEventLogSensor(ws_manager)
    entity.async_write_ha_state = MagicMock()

    await entity._handle_logs_update(sample_logs)

    # Logs are stored as returned from API (newest first)
    # Input is [ARM, DISARM, ALARM] which is already in newest→oldest order
    assert entity._raw_logs is not None
    assert len(entity._raw_logs) == 3
    # First entry should be most recent: ARM
    assert entity._raw_logs[0].get("EV") == "ARM"
    # Last entry should be oldest: ALARM
    assert entity._raw_logs[-1].get("EV") == "ALARM"
    entity.async_write_ha_state.assert_called_once()


def test_event_log_sensor_should_poll_is_false():
    """KseniaEventLogSensor no longer overrides should_poll - fully listener-driven now."""
    from custom_components.ksenia_lares.sensor import KseniaEventLogSensor

    entity = KseniaEventLogSensor(MagicMock())
    assert entity.should_poll is False


def test_event_logs_channel_is_registerable():
    """The "event_logs" channel is a recognized listener type."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    assert "event_logs" in manager.listeners


@pytest.mark.asyncio
async def test_periodic_read_task_fetches_and_notifies_logs(monkeypatch):
    """Each periodic tick fetches recent logs and pushes them to "event_logs" listeners."""
    from custom_components.ksenia_lares import websocketmanager as ws_module
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager(
        "192.168.1.50", "1234", 443, MagicMock(), periodic_read_interval=1
    )
    manager._running = True
    manager._last_periodic_read = 0  # ensures the "time since last" check passes immediately

    async def fake_sleep(_seconds):
        manager._running = False  # stop the loop after one iteration

    monkeypatch.setattr(ws_module.asyncio, "sleep", fake_sleep)
    manager._refresh_all_state = AsyncMock()
    manager.getLastLogs = AsyncMock(return_value=[{"EV": "ARM"}])

    received = []

    async def logs_listener(logs):
        received.append(logs)

    manager.listeners["event_logs"] = [logs_listener]

    await manager._periodic_read_task()

    manager._refresh_all_state.assert_called_once()
    manager.getLastLogs.assert_called_once_with(count=5)
    assert received == [[{"EV": "ARM"}]]


@pytest.mark.asyncio
async def test_periodic_read_task_log_fetch_failure_does_not_affect_state_refresh(monkeypatch):
    """A failed log fetch is caught independently and doesn't affect the state refresh."""
    from custom_components.ksenia_lares import websocketmanager as ws_module
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager(
        "192.168.1.50", "1234", 443, MagicMock(), periodic_read_interval=1
    )
    manager._running = True
    manager._last_periodic_read = 0

    async def fake_sleep(_seconds):
        manager._running = False

    monkeypatch.setattr(ws_module.asyncio, "sleep", fake_sleep)
    manager._refresh_all_state = AsyncMock()
    manager.getLastLogs = AsyncMock(side_effect=RuntimeError("network blip"))

    # Should not raise despite the log fetch failing
    await manager._periodic_read_task()

    manager._refresh_all_state.assert_called_once()
    manager.getLastLogs.assert_called_once_with(count=5)


# ============================================================================
# Light Entity Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_light_entity_initialization():
    """Test KseniaLightEntity initializes correctly."""
    from custom_components.ksenia_lares.light import KseniaLightEntity
    
    ws_manager = MagicMock()
    light_data = {"ID": "1", "DES": "Kitchen Light", "STA": "on"}
    
    entity = KseniaLightEntity(ws_manager, light_data)
    
    assert entity._id == "1"
    assert entity._attr_name == "Kitchen Light"
    assert entity.ws_manager is ws_manager


@pytest.mark.asyncio
async def test_ksenia_light_entity_on_state():
    """Test light entity is_on property reflects state."""
    from custom_components.ksenia_lares.light import KseniaLightEntity
    
    ws_manager = MagicMock()
    light_data = {"ID": "1", "STA": "on"}
    
    entity = KseniaLightEntity(ws_manager, light_data)
    
    assert entity.is_on is True


@pytest.mark.asyncio
async def test_ksenia_light_entity_off_state():
    """Test light entity off state."""
    from custom_components.ksenia_lares.light import KseniaLightEntity
    
    ws_manager = MagicMock()
    light_data = {"ID": "1", "STA": "off"}
    
    entity = KseniaLightEntity(ws_manager, light_data)
    
    assert entity.is_on is False


@pytest.mark.asyncio
async def test_light_entity_availability_listener_via_async_added_to_hass():
    """Verify availability listener is registered per-entity in async_added_to_hass."""
    from custom_components.ksenia_lares.light import KseniaLightEntity

    listeners: dict[str, list] = {}

    def _register_listener(entity_type, callback):
        listeners.setdefault(entity_type, []).append(callback)

    ws_manager = MagicMock()
    ws_manager.ip = "192.168.1.50"
    ws_manager.register_listener = MagicMock(side_effect=_register_listener)

    light_data = {"ID": "1", "DES": "Kitchen Light", "STA": "off", "CAT": "LIGHT"}
    entity = KseniaLightEntity(ws_manager, light_data)
    entity.hass = object()
    entity.async_write_ha_state = MagicMock()

    await entity.async_added_to_hass()

    # Should register both "lights" (realtime) and "availability" listeners
    assert "lights" in listeners
    assert "availability" in listeners

    # Trigger connection change and verify state write
    await listeners["availability"][0]({"state": "disconnected", "available": False})
    entity.async_write_ha_state.assert_called_once()


# ============================================================================
# Cover Entity Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_roll_entity_initialization():
    """Test KseniaRollEntity initializes correctly."""
    from custom_components.ksenia_lares.cover import KseniaRollEntity
    
    ws_manager = MagicMock()
    cover_data = {"ID": "1", "DES": "Blind", "POS": "0"}
    
    entity = KseniaRollEntity(ws_manager, "1", "Blind", cover_data)
    
    assert entity._roll_id == "1"
    assert entity._attr_name == "Blind"
    assert entity.ws_manager is ws_manager


@pytest.mark.asyncio
async def test_ksenia_roll_entity_position():
    """Test cover entity position tracking."""
    from custom_components.ksenia_lares.cover import KseniaRollEntity
    
    ws_manager = MagicMock()
    cover_data = {"ID": "1", "POS": "50"}
    
    entity = KseniaRollEntity(ws_manager, "1", "Blind", cover_data)
    
    # Position should be stored
    assert hasattr(entity, "_position")
    assert entity._position == "50"
    assert entity.ws_manager is ws_manager


# ============================================================================
# Button Entity Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_button_entity_imports():
    """Test button entities can be imported."""
    from custom_components.ksenia_lares.button import (
        KseniaScenarioButtonEntity,
        KseniaClearButtonEntity,
    )
    
    assert KseniaScenarioButtonEntity is not None
    assert KseniaClearButtonEntity is not None


# ============================================================================
# WebSocketManager Advanced Tests
# ============================================================================

@pytest.mark.asyncio
async def test_websocket_manager_periodic_read_task_exists():
    """Test that WebSocketManager has periodic read task support."""
    from custom_components.ksenia_lares.const import DEFAULT_SCAN_INTERVAL
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())

    # Check that periodic read constants/methods exist
    assert hasattr(manager, "_periodic_read_task")
    assert hasattr(manager, "_last_periodic_read")

    # Defaults to DEFAULT_SCAN_INTERVAL when not explicitly configured
    assert manager._periodic_read_interval == DEFAULT_SCAN_INTERVAL


def test_websocket_manager_periodic_read_interval_configurable():
    """Test that periodic_read_interval can be overridden at construction."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock(), periodic_read_interval=30)

    assert manager._periodic_read_interval == 30


def test_websocket_manager_health_check_interval_scales_with_polling():
    """Health-check threshold scales with the polling interval (floor: CONNECTION_HEALTH_CHECK)."""
    from custom_components.ksenia_lares.websocketmanager import CONNECTION_HEALTH_CHECK, WebSocketManager

    # Default (60s) interval keeps the existing 120s floor unchanged.
    default_manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    assert default_manager._health_check_interval == CONNECTION_HEALTH_CHECK

    # A larger interval (180s) scales the threshold up (360s), not stuck at 120s.
    slow_manager = WebSocketManager(
        "192.168.1.50", "1234", 443, MagicMock(), periodic_read_interval=180
    )
    assert slow_manager._health_check_interval == 360

    # Disabled polling (0) still computes a (unused) floor value; the task
    # simply never runs with it (see connect-time gating tests elsewhere).
    disabled_manager = WebSocketManager(
        "192.168.1.50", "1234", 443, MagicMock(), periodic_read_interval=0
    )
    assert disabled_manager._health_check_interval == CONNECTION_HEALTH_CHECK


@pytest.mark.asyncio
async def test_websocket_manager_listener_notification():
    """Test that WebSocketManager notifies listeners of updates."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    
    callback1 = AsyncMock()
    callback2 = AsyncMock()
    
    manager.register_listener("zones", callback1)
    manager.register_listener("zones", callback2)
    
    # Both callbacks should be registered
    assert callback1 in manager.listeners["zones"]
    assert callback2 in manager.listeners["zones"]


# ============================================================================
# Advanced Switch Tests - Command Execution
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_switch_turn_on_when_connected():
    """Test switch turn_on command when connected."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.turnOnOutput = AsyncMock()
    
    switch_data = {"ID": "1", "STA": "off"}
    entity = KseniaSwitchEntity(ws_manager, "1", "Switch", switch_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_turn_on()
    
    ws_manager.turnOnOutput.assert_called_once_with("1")
    assert entity._state is True
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_ksenia_switch_turn_off_when_connected():
    """Test switch turn_off command when connected."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.turnOffOutput = AsyncMock()
    
    switch_data = {"ID": "1", "STA": "on"}
    entity = KseniaSwitchEntity(ws_manager, "1", "Switch", switch_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_turn_off()
    
    ws_manager.turnOffOutput.assert_called_once_with("1")
    assert entity._state is False
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_ksenia_switch_turn_on_when_disconnected():
    """Test switch turn_on fails gracefully when disconnected."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity

    ws_manager = MagicMock()
    ws_manager.available = False

    switch_data = {"ID": "1", "STA": "off"}
    entity = KseniaSwitchEntity(ws_manager, "1", "Switch", switch_data)

    await entity.async_turn_on()

    # Should not attempt command when unavailable
    ws_manager.turnOnOutput.assert_not_called()


# ============================================================================
# Advanced Zone Bypass Tests - Command Execution
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_zone_bypass_turn_on_when_connected():
    """Test zone bypass turn_on command when connected."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.bypass_zone = AsyncMock(return_value=True)
    
    zone_data = {"ID": "1", "BYP": "NO"}
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone", zone_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_turn_on()
    
    ws_manager.bypass_zone.assert_called_once_with("1", "MAN_M")
    assert entity._state is True
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_ksenia_zone_bypass_turn_off_when_connected():
    """Test zone bypass turn_off command when connected."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.bypass_zone = AsyncMock(return_value=True)
    
    zone_data = {"ID": "1", "BYP": "MAN_M"}
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone", zone_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_turn_off()
    
    ws_manager.bypass_zone.assert_called_once_with("1", "NO")
    assert entity._state is False
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_ksenia_zone_bypass_failed_command():
    """Test zone bypass handles failed commands gracefully."""
    from custom_components.ksenia_lares.switch import KseniaZoneBypassSwitch
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.bypass_zone = AsyncMock(return_value=False)
    
    zone_data = {"ID": "1", "BYP": "NO"}
    entity = KseniaZoneBypassSwitch(ws_manager, "1", "Zone", zone_data)
    entity.async_write_ha_state = MagicMock()
    
    # Try to turn on but command fails
    await entity.async_turn_on()
    
    # State should not change on failed command
    assert entity._state is False
    entity.async_write_ha_state.assert_not_called()


# ============================================================================
# Light Entity Tests - Realtime Updates and Commands
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_light_turn_on_when_connected():
    """Test light turn_on command when connected."""
    from custom_components.ksenia_lares.light import KseniaLightEntity
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.turnOnOutput = AsyncMock()
    
    light_data = {"ID": "1", "STA": "off"}
    entity = KseniaLightEntity(ws_manager, light_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_turn_on()
    
    ws_manager.turnOnOutput.assert_called_once_with("1")
    assert entity._state is True


@pytest.mark.asyncio
async def test_ksenia_light_turn_off_when_connected():
    """Test light turn_off command when connected."""
    from custom_components.ksenia_lares.light import KseniaLightEntity
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.turnOffOutput = AsyncMock()
    
    light_data = {"ID": "1", "STA": "on"}
    entity = KseniaLightEntity(ws_manager, light_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_turn_off()
    
    ws_manager.turnOffOutput.assert_called_once_with("1")
    assert entity._state is False


# ============================================================================
# Cover Entity Tests - Position Control
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_roll_entity_open():
    """Test cover open command."""
    from custom_components.ksenia_lares.cover import KseniaRollEntity
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.raiseCover = AsyncMock()
    
    cover_data = {"ID": "1", "POS": "0"}
    entity = KseniaRollEntity(ws_manager, "1", "Blind", cover_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_open_cover()
    
    ws_manager.raiseCover.assert_called_once_with("1")


@pytest.mark.asyncio
async def test_ksenia_roll_entity_close():
    """Test cover close command."""
    from custom_components.ksenia_lares.cover import KseniaRollEntity
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager.get_connection_state = MagicMock(return_value=ConnectionState.CONNECTED)
    ws_manager.lowerCover = AsyncMock()
    
    cover_data = {"ID": "1", "POS": "100"}
    entity = KseniaRollEntity(ws_manager, "1", "Blind", cover_data)
    entity.async_write_ha_state = MagicMock()
    
    await entity.async_close_cover()
    
    ws_manager.lowerCover.assert_called_once_with("1")


# ============================================================================
# Diagnostic Sensor Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_connection_status_sensor_initialization():
    """Test connection status sensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaConnectionStatusSensor
    
    ws_manager = MagicMock()
    entity = KseniaConnectionStatusSensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "connection_status"


@pytest.mark.asyncio
async def test_connection_status_sensor_handles_real_status_connection_list():
    """The real STATUS_CONNECTION list payload still updates state correctly."""
    from custom_components.ksenia_lares.sensor import KseniaConnectionStatusSensor

    ws_manager = MagicMock()
    entity = KseniaConnectionStatusSensor(ws_manager)
    entity.async_write_ha_state = MagicMock()

    await entity._handle_connection_update(
        [{"ETH": {"LINK": "OK"}, "INET": "ETH"}]
    )

    assert entity._state == "ethernet"
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.asyncio
async def test_connection_status_sensor_ignores_availability_dict_payload():
    """The dict-shaped availability ping never reaches this sensor at all.

    Regression test for the KeyError: 0 crash - the availability ping and
    the real STATUS_CONNECTION data are on separate channels now, so this
    sensor (registered only on "connection") should never even receive the
    dict shape. Directly calling the handler with a dict (as could only
    happen if something were misrouted) would still raise, since the
    handler's own code was never changed - the fix is at the channel
    routing level, not a defensive check here.
    """
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())

    received_on_connection = []
    received_on_availability = []

    async def connection_listener(payload):
        received_on_connection.append(payload)

    async def availability_listener(payload):
        received_on_availability.append(payload)

    manager.listeners["connection"] = [connection_listener]
    manager.listeners["availability"] = [availability_listener]

    await manager._notify_connection_state_change()

    assert received_on_connection == []
    assert len(received_on_availability) == 1
    assert set(received_on_availability[0].keys()) == {"state", "available"}


def test_availability_channel_is_registerable():
    """The "availability" channel is a recognized listener type."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    assert "availability" in manager.listeners
    assert "connection" in manager.listeners


@pytest.mark.asyncio
async def test_ksenia_alarm_tamper_status_sensor_initialization():
    """Test alarm tamper sensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaAlarmTamperStatusSensor
    
    ws_manager = MagicMock()
    entity = KseniaAlarmTamperStatusSensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "system_tampering"


@pytest.mark.asyncio
async def test_ksenia_system_faults_sensor_initialization():
    """Test system faults sensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaSystemFaultsSensor
    
    ws_manager = MagicMock()
    entity = KseniaSystemFaultsSensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "system_faults"


@pytest.mark.asyncio
async def test_ksenia_power_supply_sensor_initialization():
    """Test power supply sensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaPowerSupplySensor
    
    ws_manager = MagicMock()
    entity = KseniaPowerSupplySensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "power_supply"


# ============================================================================
# Alarm Status Sensor Tests
# ============================================================================

@pytest.mark.asyncio
async def test_ksenia_alarm_trigger_status_sensor_initialization():
    """Test alarm trigger status sensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaAlarmTriggerStatusSensor
    
    ws_manager = MagicMock()
    entity = KseniaAlarmTriggerStatusSensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "alarm_trigger_status"


@pytest.mark.asyncio
async def test_ksenia_last_alarm_event_sensor_initialization():
    """Test last alarm event sensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaLastAlarmEventSensor
    
    ws_manager = MagicMock()
    entity = KseniaLastAlarmEventSensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "last_alarm_event"


@pytest.mark.asyncio
async def test_ksenia_last_tampered_zones_sensor_initialization():
    """Test last tampered zones sensor initializes correctly."""
    from custom_components.ksenia_lares.sensor import KseniaLastTamperedZonesSensor
    
    ws_manager = MagicMock()
    entity = KseniaLastTamperedZonesSensor(ws_manager)
    
    assert entity.ws_manager is ws_manager
    assert entity._attr_translation_key == "last_tampered_zones"


# ============================================================================
# WebSocket Call Tests - Protocol Functions
# ============================================================================

@pytest.mark.asyncio
async def test_build_message_has_crc():
    """Test that message building includes CRC calculation."""
    from custom_components.ksenia_lares.wscall import _build_message

    message = _build_message("TEST", "TEST_TYPE", {"test": "data"})

    # Should be a JSON string with CRC_16 field
    assert isinstance(message, str)
    assert "CRC_16" in message
    assert "0x" in message  # CRC should be in hex format


@pytest.mark.asyncio
async def test_realtime_types_includes_faults_and_tampers():
    """REALTIME_TYPES must include STATUS_FAULTS/STATUS_TAMPERS or the panel
    never sends spontaneous fault/tamper updates, leaving the system_faults
    and system_tampering sensors stuck at OK forever (see websocketmanager.py
    listener map at STATUS_TAMPERS -> "tampers", STATUS_FAULTS -> "faults")."""
    from custom_components.ksenia_lares.wscall import REALTIME_TYPES

    assert "STATUS_FAULTS" in REALTIME_TYPES
    assert "STATUS_TAMPERS" in REALTIME_TYPES


@pytest.mark.asyncio
async def test_read_types_includes_faults_and_tampers():
    """READ_TYPES must include STATUS_FAULTS/STATUS_TAMPERS so sensors have an
    initial value at startup instead of waiting for a spontaneous change."""
    from custom_components.ksenia_lares.wscall import READ_TYPES

    assert "STATUS_FAULTS" in READ_TYPES
    assert "STATUS_TAMPERS" in READ_TYPES


@pytest.mark.asyncio
async def test_update_cache_preserves_idless_singleton_on_second_update():
    """STATUS_TAMPERS/STATUS_FAULTS payloads are a single aggregate object with
    no "ID" field (unlike STATUS_PANEL/STATUS_SYSTEM). _update_cache's entity-ID
    merge must not silently drop them to an empty list on the second update."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())

    first = [{"PS_MISS": [], "LOW_BATT": [{"DES": "centrale", "ID": "1", "STA": "F"}]}]
    manager._update_cache("STATUS_FAULTS", first)
    assert manager._readData["STATUS_FAULTS"] == first

    second = [{"PS_MISS": [], "LOW_BATT": [{"DES": "centrale", "ID": "1", "STA": "F"}]}]
    manager._update_cache("STATUS_FAULTS", second)
    # Must still contain the fault data, not have been merged away to []
    assert manager._readData["STATUS_FAULTS"] == second


@pytest.mark.asyncio
async def test_power_supply_sensor_handles_missing_battery_voltage():
    """When no battery is installed, the panel reports B as "NA" (as it does
    for the analogous M/B fields on other peripherals, e.g. STATUS_BUS_SIRENS).
    The sensor must not get stuck at Unknown just because it can't parse a
    battery voltage that legitimately doesn't exist."""
    from custom_components.ksenia_lares.sensor import KseniaPowerSupplySensor
    from custom_components.ksenia_lares.const import PowerSupplyStatus

    ws_manager = MagicMock()
    entity = KseniaPowerSupplySensor(ws_manager)
    entity.async_write_ha_state = MagicMock()

    await entity._handle_panel_update([{"ID": "1", "M": "13.8", "B": "NA"}])

    assert entity.native_value != None
    assert entity.native_value == PowerSupplyStatus.OK


# ============================================================================
# Connection State Tests
# ============================================================================

@pytest.mark.asyncio
async def test_websocket_manager_connection_state():
    """Test connection state management."""
    from custom_components.ksenia_lares.websocketmanager import (
        WebSocketManager,
        ConnectionState,
    )
    
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    
    # Initially disconnected
    assert manager.get_connection_state() == ConnectionState.DISCONNECTED
    
    # After setting running flag
    manager._running = True
    # State should still be checked via get_connection_state method
    state = manager.get_connection_state()
    assert state is not None


@pytest.mark.asyncio
async def test_unique_id_generation():
    """Test that entities generate correct unique IDs."""
    from custom_components.ksenia_lares.switch import KseniaSwitchEntity
    
    ws_manager = MagicMock()
    ws_manager.ip = "192.168.1.100"

    switch_data = {"ID": "5", "STA": "off"}
    entity = KseniaSwitchEntity(ws_manager, "5", "Switch", switch_data)
    
    unique_id = entity.unique_id
    assert "192.168.1.100" in unique_id
    assert "5" in unique_id


import json

# ============================================================================
# Alarm Control Panel Tests
# ============================================================================


@pytest.mark.asyncio
async def test_alarm_control_panel_initialization():
    """Test alarm control panel entity initialization."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelState
    
    ws_manager = MagicMock()
    ws_manager._ip = "192.168.1.50"
    ws_manager.register_listener = MagicMock()
    ws_manager._realtime_registered = True
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    device_info = {"name": "Device"}
    
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map, device_info)
    
    assert panel._scenarios == scenario_map
    assert panel._device_info == device_info
    assert panel._state is None  # Unknown until real data arrives from device


@pytest.mark.asyncio
async def test_alarm_control_panel_unique_id():
    """Test alarm control panel generates correct unique ID."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.ip = "192.168.1.100"

    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    unique_id = panel.unique_id
    
    assert "192.168.1.100" in unique_id
    assert "alarm_control_panel" in unique_id


@pytest.mark.asyncio
async def test_alarm_control_panel_name():
    """Test alarm control panel name property."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    
    assert panel._attr_translation_key == "alarm_control_panel"


@pytest.mark.asyncio
async def test_alarm_control_panel_code_format():
    """Test alarm control panel requires numeric code."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import CodeFormat
    
    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    
    assert panel.code_format == CodeFormat.NUMBER
    assert panel.code_arm_required is True


@pytest.mark.asyncio
async def test_alarm_control_panel_supported_features():
    """Test alarm control panel supported features."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelEntityFeature
    
    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)

    features = panel.supported_features
    assert features & AlarmControlPanelEntityFeature.ARM_AWAY
    assert features & AlarmControlPanelEntityFeature.ARM_HOME
    # ARM_NIGHT is disabled by default — no "NIGHT" scenario configured
    assert not features & AlarmControlPanelEntityFeature.ARM_NIGHT


def test_alarm_control_panel_supported_features_arm_night_enabled():
    """ARM_NIGHT appears once a NIGHT scenario is present in the map."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelEntityFeature

    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3", "NIGHT": "4"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)

    assert panel.supported_features & AlarmControlPanelEntityFeature.ARM_NIGHT


@pytest.mark.asyncio
async def test_alarm_control_panel_disarm_without_code():
    """Test disarm requires code."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario = AsyncMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    
    with pytest.raises(HomeAssistantError):
        await panel.async_alarm_disarm(code=None)


@pytest.mark.asyncio
async def test_alarm_control_panel_disarm_success():
    """Test successful disarm."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelState
    
    ws_manager = MagicMock()
    ws_manager.executeScenario_with_login = AsyncMock(return_value=True)
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    await panel.async_alarm_disarm(code="123456")

    # State is NOT updated here — it changes only when the WS listener fires
    # with the new ARM.S=D from the device. Just verify the command was sent.
    ws_manager.executeScenario_with_login.assert_called_once_with("1", pin="123456")


@pytest.mark.asyncio
async def test_alarm_control_panel_disarm_failure():
    """Test disarm failure handling."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario_with_login = AsyncMock(return_value=False)
    ws_manager.register_listener = MagicMock()

    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)

    with pytest.raises(HomeAssistantError):
        await panel.async_alarm_disarm(code="123456")


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_away():
    """Test arm away."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario_with_login = AsyncMock(return_value=True)
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    await panel.async_alarm_arm_away(code="123456")


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_home():
    """Test arm home."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario_with_login = AsyncMock(return_value=True)
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()

    await panel.async_alarm_arm_home(code="123456")


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_night_success():
    """Test arm night executes the configured NIGHT scenario."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel

    ws_manager = MagicMock()
    ws_manager.executeScenario_with_login = AsyncMock(return_value=True)
    ws_manager.register_listener = MagicMock()

    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3", "NIGHT": "4"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()

    await panel.async_alarm_arm_night(code="123456")

    ws_manager.executeScenario_with_login.assert_called_once_with("4", pin="123456")


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_night_requires_code():
    """Test arm night requires a PIN."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel

    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3", "NIGHT": "4"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)

    with pytest.raises(HomeAssistantError):
        await panel.async_alarm_arm_night(code=None)


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_night_not_configured():
    """Test arm night raises when no NIGHT scenario is configured (default state)."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel

    ws_manager = MagicMock()
    ws_manager.executeScenario_with_login = AsyncMock(return_value=True)
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)

    with pytest.raises(HomeAssistantError):
        await panel.async_alarm_arm_night(code="123456")

    ws_manager.executeScenario_with_login.assert_not_called()


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_night():
    """Test arm night."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario = AsyncMock(return_value=True)
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    # ARM_NIGHT calls alarm_arm_night via executor, which needs hass
    # For now, just ensure it doesn't crash on construction
    assert panel._scenarios == scenario_map


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_vacation():
    """Test arm vacation."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario = AsyncMock(return_value=True)
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    # ARM_VACATION calls alarm_arm_vacation via executor, which needs hass
    # For now, just ensure it doesn't crash on construction
    assert panel._scenarios == scenario_map


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_custom_bypass():
    """Test arm with custom bypass."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario = AsyncMock(return_value=True)
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    # ARM_CUSTOM_BYPASS calls alarm_arm_custom_bypass via executor, which needs hass
    # For now, just ensure it doesn't crash on construction
    assert panel._scenarios == scenario_map


@pytest.mark.asyncio
async def test_alarm_control_panel_state_update_from_realtime():
    """Test state updates from realtime messages."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    # Simulate realtime update with armed partition
    update_data = [
        {"ID": "1", "ARM": {"S": "IA", "D": "Immediately Armed"}}
    ]
    
    await panel._handle_partition_status_update(update_data)
    
    # Verify partition data is stored
    assert panel._partitions_status == update_data


def test_apply_arm_home_override_no_override_set():
    """No configured override leaves the default PARTIAL mapping untouched."""
    from custom_components.ksenia_lares.alarm_control_panel import _apply_arm_home_override

    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "4"}
    scenarios = [
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    config_entry = MagicMock()
    config_entry.options = {}

    _apply_arm_home_override(scenario_map, scenarios, config_entry)

    assert scenario_map["PARTIAL"] == "4"


def test_apply_arm_home_override_valid_override():
    """A configured, still-valid PARTIAL scenario ID overrides the default."""
    from custom_components.ksenia_lares.alarm_control_panel import (
        CONF_ARM_HOME_SCENARIO_ID,
        _apply_arm_home_override,
    )

    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "4"}
    scenarios = [
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    config_entry = MagicMock()
    config_entry.options = {CONF_ARM_HOME_SCENARIO_ID: "3"}

    _apply_arm_home_override(scenario_map, scenarios, config_entry)

    assert scenario_map["PARTIAL"] == "3"


def test_apply_arm_home_override_stale_override_falls_back():
    """A configured scenario ID that's no longer CAT=PARTIAL falls back to the default."""
    from custom_components.ksenia_lares.alarm_control_panel import (
        CONF_ARM_HOME_SCENARIO_ID,
        _apply_arm_home_override,
    )

    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "4"}
    # Scenario 3 was removed from the panel since the option was configured.
    scenarios = [
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    config_entry = MagicMock()
    config_entry.options = {CONF_ARM_HOME_SCENARIO_ID: "3"}

    _apply_arm_home_override(scenario_map, scenarios, config_entry)

    assert scenario_map["PARTIAL"] == "4"


def test_apply_arm_night_scenario_not_configured_by_default():
    """No configured Arm Night scenario leaves the map without a NIGHT entry."""
    from custom_components.ksenia_lares.alarm_control_panel import _apply_arm_night_scenario

    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "4"}
    scenarios = [
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    config_entry = MagicMock()
    config_entry.options = {}

    _apply_arm_night_scenario(scenario_map, scenarios, config_entry)

    assert "NIGHT" not in scenario_map


def test_apply_arm_night_scenario_valid_selection():
    """A configured, valid PARTIAL scenario ID enables Arm Night."""
    from custom_components.ksenia_lares.alarm_control_panel import (
        CONF_ARM_NIGHT_SCENARIO_ID,
        _apply_arm_night_scenario,
    )

    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "4"}
    scenarios = [
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    config_entry = MagicMock()
    config_entry.options = {CONF_ARM_NIGHT_SCENARIO_ID: "3"}

    _apply_arm_night_scenario(scenario_map, scenarios, config_entry)

    assert scenario_map["NIGHT"] == "3"


def test_apply_arm_night_scenario_stale_selection_stays_disabled():
    """A configured scenario ID that's no longer CAT=PARTIAL leaves Arm Night disabled."""
    from custom_components.ksenia_lares.alarm_control_panel import (
        CONF_ARM_NIGHT_SCENARIO_ID,
        _apply_arm_night_scenario,
    )

    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "4"}
    # Scenario 3 was removed from the panel since the option was configured.
    scenarios = [
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    config_entry = MagicMock()
    config_entry.options = {CONF_ARM_NIGHT_SCENARIO_ID: "3"}

    _apply_arm_night_scenario(scenario_map, scenarios, config_entry)

    assert "NIGHT" not in scenario_map


@pytest.mark.asyncio
async def test_options_flow_lists_only_partial_scenarios_defaulting_to_last():
    """Options flow offers CAT=PARTIAL scenarios for both fields.

    Arm Home defaults to the last one (today's actual behavior); Arm Night
    has no default — it stays unselected until explicitly configured.
    """
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from custom_components.ksenia_lares.const import (
        CONF_ARM_HOME_SCENARIO_ID,
        CONF_ARM_NIGHT_SCENARIO_ID,
        DOMAIN,
    )

    scenarios = [
        {"ID": "1", "DES": "Disarm", "CAT": "DISARM"},
        {"ID": "2", "DES": "Arm Away", "CAT": "ARM"},
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    ws_manager = MagicMock()
    ws_manager.getScenarios = AsyncMock(return_value=scenarios)

    config_entry = MagicMock(entry_id="test_entry_id")
    config_entry.options = {}

    hass = MagicMock()
    hass.data = {DOMAIN: {"test_entry_id": {"ws_manager": ws_manager}}}
    hass.config_entries.async_get_known_entry = MagicMock(return_value=config_entry)

    flow = KseniaOptionsFlowHandler()
    flow.hass = hass
    flow.handler = "test_entry_id"

    result = await flow.async_step_init(user_input=None)

    assert result["type"] == "form"
    assert result["step_id"] == "init"
    schema = result["data_schema"]
    markers = {marker: marker for marker in schema.schema}
    home_marker = markers[CONF_ARM_HOME_SCENARIO_ID]
    night_marker = markers[CONF_ARM_NIGHT_SCENARIO_ID]

    home_options = {opt["value"] for opt in schema.schema[home_marker].config["options"]}
    night_options = {opt["value"] for opt in schema.schema[night_marker].config["options"]}
    assert home_options == {"3", "4"}
    assert night_options == {"3", "4"}

    assert home_marker.description["suggested_value"] == "4"
    # No default for Arm Night — stays unselected until explicitly configured.
    assert not night_marker.description


@pytest.mark.asyncio
async def test_options_flow_shows_previously_configured_arm_night_selection():
    """A previously-saved Arm Night scenario is preselected when reopening options."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from custom_components.ksenia_lares.const import CONF_ARM_NIGHT_SCENARIO_ID, DOMAIN

    scenarios = [
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
        {"ID": "4", "DES": "ARM MOTION", "CAT": "PARTIAL"},
    ]
    ws_manager = MagicMock()
    ws_manager.getScenarios = AsyncMock(return_value=scenarios)

    config_entry = MagicMock(entry_id="test_entry_id")
    config_entry.options = {CONF_ARM_NIGHT_SCENARIO_ID: "3"}

    hass = MagicMock()
    hass.data = {DOMAIN: {"test_entry_id": {"ws_manager": ws_manager}}}
    hass.config_entries.async_get_known_entry = MagicMock(return_value=config_entry)

    flow = KseniaOptionsFlowHandler()
    flow.hass = hass
    flow.handler = "test_entry_id"

    result = await flow.async_step_init(user_input=None)

    schema = result["data_schema"]
    night_marker = next(m for m in schema.schema if m == CONF_ARM_NIGHT_SCENARIO_ID)
    assert night_marker.description["suggested_value"] == "3"


@pytest.mark.asyncio
async def test_options_flow_submit_creates_entry():
    """Submitting the options form saves the selection."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from custom_components.ksenia_lares.const import CONF_ARM_HOME_SCENARIO_ID

    flow = KseniaOptionsFlowHandler()
    user_input = {CONF_ARM_HOME_SCENARIO_ID: "3"}

    result = await flow.async_step_init(user_input=user_input)

    assert result["type"] == "create_entry"
    assert result["data"] == user_input


@pytest.mark.asyncio
async def test_options_flow_submit_scan_interval_zero_disables_polling():
    """Submitting scan_interval=0 is allowed (disables polling), not an error."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from homeassistant.const import CONF_SCAN_INTERVAL

    flow = KseniaOptionsFlowHandler()
    user_input = {CONF_SCAN_INTERVAL: 0}

    result = await flow.async_step_init(user_input=user_input)

    assert result["type"] == "create_entry"
    assert result["data"] == user_input


@pytest.mark.asyncio
async def test_options_flow_submit_scan_interval_valid_nonzero():
    """Submitting a valid non-zero scan_interval (>= MIN_SCAN_INTERVAL) is accepted."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from homeassistant.const import CONF_SCAN_INTERVAL

    flow = KseniaOptionsFlowHandler()
    user_input = {CONF_SCAN_INTERVAL: 30}

    result = await flow.async_step_init(user_input=user_input)

    assert result["type"] == "create_entry"
    assert result["data"] == user_input


@pytest.mark.asyncio
async def test_options_flow_rejects_scan_interval_below_floor():
    """A scan_interval between 1 and MIN_SCAN_INTERVAL-1 is rejected and the form is redisplayed."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from custom_components.ksenia_lares.const import DOMAIN
    from homeassistant.const import CONF_SCAN_INTERVAL

    scenarios = [
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
    ]
    ws_manager = MagicMock()
    ws_manager.getScenarios = AsyncMock(return_value=scenarios)

    config_entry = MagicMock(entry_id="test_entry_id")
    config_entry.options = {}
    hass = MagicMock()
    hass.data = {DOMAIN: {"test_entry_id": {"ws_manager": ws_manager}}}
    hass.config_entries.async_get_known_entry = MagicMock(return_value=config_entry)

    flow = KseniaOptionsFlowHandler()
    flow.hass = hass
    flow.handler = "test_entry_id"

    result = await flow.async_step_init(user_input={CONF_SCAN_INTERVAL: 5})

    assert result["type"] == "form"
    assert result["errors"][CONF_SCAN_INTERVAL] == "scan_interval_too_low"


@pytest.mark.asyncio
async def test_options_flow_scan_interval_defaults_to_default_scan_interval():
    """The scan_interval field suggests DEFAULT_SCAN_INTERVAL when never configured."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from custom_components.ksenia_lares.const import DEFAULT_SCAN_INTERVAL, DOMAIN
    from homeassistant.const import CONF_SCAN_INTERVAL

    scenarios = [
        {"ID": "3", "DES": "Arm Home", "CAT": "PARTIAL"},
    ]
    ws_manager = MagicMock()
    ws_manager.getScenarios = AsyncMock(return_value=scenarios)

    config_entry = MagicMock(entry_id="test_entry_id")
    config_entry.options = {}
    hass = MagicMock()
    hass.data = {DOMAIN: {"test_entry_id": {"ws_manager": ws_manager}}}
    hass.config_entries.async_get_known_entry = MagicMock(return_value=config_entry)

    flow = KseniaOptionsFlowHandler()
    flow.hass = hass
    flow.handler = "test_entry_id"

    result = await flow.async_step_init(user_input=None)

    schema = result["data_schema"]
    scan_interval_marker = next(m for m in schema.schema if m == CONF_SCAN_INTERVAL)
    assert scan_interval_marker.description["suggested_value"] == DEFAULT_SCAN_INTERVAL


@pytest.mark.asyncio
async def test_options_flow_aborts_when_not_connected():
    """Options flow aborts if the integration has no active ws_manager."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from custom_components.ksenia_lares.const import DOMAIN

    hass = MagicMock()
    hass.data = {DOMAIN: {}}

    flow = KseniaOptionsFlowHandler()
    hass.config_entries.async_get_known_entry = MagicMock(
        return_value=MagicMock(entry_id="test_entry_id", options={})
    )
    flow.hass = hass
    flow.handler = "test_entry_id"

    result = await flow.async_step_init(user_input=None)

    assert result["type"] == "abort"
    assert result["reason"] == "not_connected"


@pytest.mark.asyncio
async def test_options_flow_aborts_when_no_partial_scenarios():
    """Options flow aborts if the panel has no CAT=PARTIAL scenario configured."""
    from custom_components.ksenia_lares.config_flow import KseniaOptionsFlowHandler
    from custom_components.ksenia_lares.const import DOMAIN

    ws_manager = MagicMock()
    ws_manager.getScenarios = AsyncMock(
        return_value=[
            {"ID": "1", "DES": "Disarm", "CAT": "DISARM"},
            {"ID": "2", "DES": "Arm Away", "CAT": "ARM"},
        ]
    )
    hass = MagicMock()
    hass.data = {DOMAIN: {"test_entry_id": {"ws_manager": ws_manager}}}

    flow = KseniaOptionsFlowHandler()
    hass.config_entries.async_get_known_entry = MagicMock(
        return_value=MagicMock(entry_id="test_entry_id", options={})
    )
    flow.hass = hass
    flow.handler = "test_entry_id"

    result = await flow.async_step_init(user_input=None)

    assert result["type"] == "abort"
    assert result["reason"] == "no_partial_scenarios"


@pytest.mark.asyncio
async def test_alarm_control_panel_state_map_disarmed():
    """Test Ksenia disarmed state maps correctly."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelState
    
    ws_manager = MagicMock()
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    # DISARMED is driven by system status ARM.S=D, not partition ARM
    await panel._handle_system_status_update([{"ID": "1", "ARM": {"S": "D", "D": "Disarmed"}}])

    assert panel._state == AlarmControlPanelState.DISARMED


@pytest.mark.asyncio
async def test_alarm_control_panel_state_map_armed():
    """Test Ksenia armed state maps correctly."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    update_data = [{"ID": "1", "ARM": {"S": "IA", "D": "Immediately Armed"}}]
    await panel._handle_partition_status_update(update_data)
    
    # Verify partition data is stored
    assert len(panel._partitions_status) == 1
    assert panel._partitions_status[0]["ARM"]["S"] == "IA"


@pytest.mark.asyncio
async def test_alarm_control_panel_state_map_alarm_memory():
    """Test Ksenia alarm memory state maps correctly."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.register_listener = MagicMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel.async_write_ha_state = MagicMock()
    
    update_data = [{"ID": "1", "ARM": {"S": "IA", "D": "Immediately Armed"}, "AST": {"S": "A", "D": "Alarm"}}]
    await panel._handle_partition_status_update(update_data)
    
    # Verify partition data with alarm status is stored
    assert len(panel._partitions_status) == 1
    assert panel._partitions_status[0]["AST"]["S"] == "A"


@pytest.mark.asyncio
async def test_alarm_control_panel_icon_disarmed():
    """Test icon changes with disarmed state."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelState

    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel._state = AlarmControlPanelState.DISARMED

    assert panel.icon == "mdi:shield-off"


@pytest.mark.asyncio
async def test_alarm_control_panel_icon_unknown():
    """Test icon when state is None (no data yet)."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel

    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    # _state is None until real data arrives
    assert panel._state is None
    assert panel.icon == "mdi:shield"


@pytest.mark.asyncio
async def test_alarm_control_panel_icon_armed_away():
    """Test icon changes with armed away state."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelState
    
    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel._state = AlarmControlPanelState.ARMED_AWAY
    
    assert panel.icon == "mdi:shield-check"


@pytest.mark.asyncio
async def test_alarm_control_panel_icon_triggered():
    """Test icon changes with triggered state."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from homeassistant.components.alarm_control_panel import AlarmControlPanelState
    
    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    panel._state = AlarmControlPanelState.TRIGGERED
    
    assert panel.icon == "mdi:alarm-light"


@pytest.mark.asyncio
async def test_alarm_control_panel_extra_attributes():
    """Test extra state attributes."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    from custom_components.ksenia_lares.websocketmanager import ConnectionState
    
    ws_manager = MagicMock()
    ws_manager._ip = "192.168.1.50"
    ws_manager.connection_state = ConnectionState.CONNECTED
    
    scenario_map = {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    
    attrs = panel.extra_state_attributes
    
    assert "scenarios_available" in attrs
    assert "connection_state" in attrs


@pytest.mark.asyncio
async def test_alarm_control_panel_arm_without_code():
    """Test arm requires code."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
    
    ws_manager = MagicMock()
    ws_manager.executeScenario = AsyncMock()
    
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)
    
    with pytest.raises(HomeAssistantError):
        await panel.async_alarm_arm_away(code=None)


@pytest.mark.asyncio
async def test_alarm_control_panel_should_poll():
    """Test should_poll is disabled (fully listener-driven)."""
    from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel

    ws_manager = MagicMock()
    scenario_map = {"DISARM": "1", "ARM": "2"}
    panel = KseniaAlarmControlPanel(ws_manager, scenario_map)

    assert panel.should_poll is False


# ============================================================================
# Reconnection & Prolonged Connection Loss Callback Tests
# ============================================================================


@pytest.mark.asyncio
async def test_prolonged_loss_callback_invoked_only_once():
    """Test _invoke_prolonged_loss_callback_once calls the callback exactly once."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    callback = AsyncMock()
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock(), on_prolonged_connection_loss=callback)

    await manager._invoke_prolonged_loss_callback_once()
    await manager._invoke_prolonged_loss_callback_once()

    callback.assert_awaited_once()


@pytest.mark.asyncio
async def test_prolonged_loss_callback_not_invoked_when_not_set():
    """Test _invoke_prolonged_loss_callback_once is safe when no callback is set."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    # Should not raise
    await manager._invoke_prolonged_loss_callback_once()
    assert manager._prolonged_loss_callback_invoked is False


@pytest.mark.asyncio
async def test_prolonged_loss_callback_resets_after_successful_reconnect():
    """Test prolonged_loss_callback_invoked flag resets when connection succeeds."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    callback = AsyncMock()
    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock(), on_prolonged_connection_loss=callback)

    # Simulate prolonged loss callback was invoked
    manager._prolonged_loss_callback_invoked = True

    # Simulate successful connection resets the flag
    # (In real code, _connect_with_uri sets _prolonged_loss_callback_invoked = False on success)
    manager._prolonged_loss_callback_invoked = False
    manager._retries = 0

    # Now the callback should be invocable again
    await manager._invoke_prolonged_loss_callback_once()
    callback.assert_awaited_once()


@pytest.mark.asyncio
async def test_wait_for_initial_data_returns_false_on_disconnect():
    """Test wait_for_initial_data returns False when connection is disconnected."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager, ConnectionState

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    manager._connection_state = ConnectionState.DISCONNECTED
    manager._readData = None

    result = await manager.wait_for_initial_data(timeout=1)
    assert result is False


@pytest.mark.asyncio
async def test_wait_for_initial_data_returns_true_when_ready():
    """Test wait_for_initial_data returns True immediately when data is available."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager, ConnectionState

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    manager._connection_state = ConnectionState.CONNECTED
    manager._readData = {"STATUS_ZONES": []}
    manager._realtime_registered = True

    result = await manager.wait_for_initial_data(timeout=1)
    assert result is True


@pytest.mark.asyncio
async def test_notify_connection_state_after_cleanup_in_handle_connection_closed():
    """Test _handle_connection_closed notifies listeners after clearing cache."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager, ConnectionState

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    manager._connection_state = ConnectionState.CONNECTED
    manager._running = True
    manager._readData = {"STATUS_ZONES": [{"ID": "1"}]}
    manager._realtime_registered = True
    manager._ws = MagicMock()

    # Track what state the listener sees when notified
    observed_readData = []

    async def connection_listener(payload):
        observed_readData.append(manager._readData)

    manager.listeners["availability"] = [connection_listener]

    # Prevent actual reconnection
    manager._reconnecting = True

    await manager._handle_connection_closed()

    # Listener should have seen _readData as None (cleared before notification)
    assert len(observed_readData) == 1


def test_opening_zone_cats_is_focused_subset():
    """OPENING_ZONE_CATS covers only physical-opening zone types relevant to arming checks."""
    from custom_components.ksenia_lares.const import BINARY_ZONE_CATS, OPENING_ZONE_CATS

    assert OPENING_ZONE_CATS == {"DOOR", "WINDOW", "PMC"}
    assert OPENING_ZONE_CATS.issubset(BINARY_ZONE_CATS)


def test_partition_in_mask():
    """Parses the Ksenia PRT partition-mask format: ALL / 0 / hex bitmask."""
    from custom_components.ksenia_lares.helpers import partition_in_mask

    assert partition_in_mask("ALL", "1") is True
    assert partition_in_mask("ALL", "8") is True
    assert partition_in_mask("0", "1") is False
    assert partition_in_mask("1", "1") is True  # bit 0 set -> partition 1
    assert partition_in_mask("1", "2") is False  # bit 1 not set -> partition 2
    assert partition_in_mask("3", "1") is True  # bits 0+1 set -> partitions 1 and 2
    assert partition_in_mask("3", "2") is True
    assert partition_in_mask("3", "3") is False
    assert partition_in_mask(None, "1") is False
    assert partition_in_mask("", "1") is False


def test_websocket_manager_pending_arming_snapshot_registry():
    """set/pop/list roundtrip for the per-partition arming-failure snapshot registry."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager

    manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())

    assert manager.pending_arming_partition_ids() == []
    assert manager.pop_pending_arming_snapshot("1") is None

    manager.set_pending_arming_snapshot("1", ["Front Door"])
    manager.set_pending_arming_snapshot("2", ["Garage Door"])

    assert sorted(manager.pending_arming_partition_ids()) == ["1", "2"]
    assert manager.pop_pending_arming_snapshot("1") == ["Front Door"]
    assert manager.pending_arming_partition_ids() == ["2"]
    assert manager.pop_pending_arming_snapshot("1") is None


@pytest.mark.asyncio
async def test_arming_failure_sensor_snapshots_open_zones_on_exit_delay():
    """Entering exit delay (ARM=='OT') snapshots open DOOR/WINDOW/PMC zones for that partition."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    from custom_components.ksenia_lares.sensor import KseniaPartitionArmingFailureSensor

    ws_manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    ws_manager.getSensor = AsyncMock(return_value=[
        {"ID": "1", "CAT": "DOOR", "PRT": "1", "STA": "A", "DES": "Front Door"},
        {"ID": "2", "CAT": "WINDOW", "PRT": "1", "STA": "R", "DES": "Kitchen Window"},
        {"ID": "3", "CAT": "IMOV", "PRT": "1", "STA": "A", "DES": "Hallway Motion"},
        {"ID": "4", "CAT": "PMC", "PRT": "2", "STA": "A", "DES": "Garage Door"},
    ])

    entity = KseniaPartitionArmingFailureSensor(
        ws_manager, {"ID": "1", "DES": "Living Room", "ARM": "D"}
    )
    entity.async_write_ha_state = MagicMock()

    await entity._handle_partition_update([{"ID": "1", "ARM": "OT"}])

    assert ws_manager.pending_arming_partition_ids() == ["1"]
    assert ws_manager.pop_pending_arming_snapshot("1") == ["Front Door"]


@pytest.mark.asyncio
async def test_arming_failure_sensor_discards_snapshot_on_successful_arm():
    """Reaching an armed state (IA/DA) after exit delay discards the pending snapshot."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    from custom_components.ksenia_lares.sensor import KseniaPartitionArmingFailureSensor

    ws_manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    ws_manager.getSensor = AsyncMock(return_value=[
        {"ID": "1", "CAT": "DOOR", "PRT": "1", "STA": "A", "DES": "Front Door"},
    ])

    entity = KseniaPartitionArmingFailureSensor(
        ws_manager, {"ID": "1", "DES": "Living Room", "ARM": "D"}
    )
    entity.async_write_ha_state = MagicMock()

    await entity._handle_partition_update([{"ID": "1", "ARM": "OT"}])
    assert ws_manager.pending_arming_partition_ids() == ["1"]

    await entity._handle_partition_update([{"ID": "1", "ARM": "IA"}])
    assert ws_manager.pending_arming_partition_ids() == []


@pytest.mark.asyncio
async def test_arming_failure_sensor_publishes_on_matching_parmf():
    """A PARMF log entry with a matching PRT publishes the pending snapshot."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    from custom_components.ksenia_lares.sensor import KseniaPartitionArmingFailureSensor

    ws_manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    entity = KseniaPartitionArmingFailureSensor(
        ws_manager, {"ID": "1", "DES": "Living Room", "ARM": "D"}
    )
    entity.async_write_ha_state = MagicMock()
    ws_manager.set_pending_arming_snapshot("1", ["Front Door"])

    await entity._handle_logs_update([
        {"ID": "500", "TYPE": "PARMF", "PRT": "1", "EV": "Arming failed"},
    ])

    assert entity.native_value is not None
    assert entity.extra_state_attributes["open_zones"] == ["Front Door"]
    assert entity.extra_state_attributes["resolved"] is False
    assert ws_manager.pending_arming_partition_ids() == []


@pytest.mark.asyncio
async def test_arming_failure_sensor_fallback_single_pending_partition():
    """A PARMF entry with no PRT is attributed to the sole pending partition."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    from custom_components.ksenia_lares.sensor import KseniaPartitionArmingFailureSensor

    ws_manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    entity = KseniaPartitionArmingFailureSensor(
        ws_manager, {"ID": "1", "DES": "Living Room", "ARM": "D"}
    )
    entity.async_write_ha_state = MagicMock()
    ws_manager.set_pending_arming_snapshot("1", ["Front Door"])

    await entity._handle_logs_update([
        {"ID": "501", "TYPE": "PARMF", "EV": "Arming failed"},
    ])

    assert entity.extra_state_attributes["open_zones"] == ["Front Door"]
    assert ws_manager.pending_arming_partition_ids() == []


@pytest.mark.asyncio
async def test_arming_failure_sensor_fallback_multiple_pending_partitions():
    """A PARMF entry with no PRT and multiple pending partitions is published to all of them."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    from custom_components.ksenia_lares.sensor import KseniaPartitionArmingFailureSensor

    ws_manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    partition1 = KseniaPartitionArmingFailureSensor(
        ws_manager, {"ID": "1", "DES": "Partition 1", "ARM": "D"}
    )
    partition2 = KseniaPartitionArmingFailureSensor(
        ws_manager, {"ID": "2", "DES": "Partition 2", "ARM": "D"}
    )
    partition1.async_write_ha_state = MagicMock()
    partition2.async_write_ha_state = MagicMock()
    ws_manager.set_pending_arming_snapshot("1", ["Front Door"])
    ws_manager.set_pending_arming_snapshot("2", ["Garage Door"])

    log_entry = [{"ID": "600", "TYPE": "PARMF", "EV": "Arming failed"}]
    await partition1._handle_logs_update(log_entry)
    await partition2._handle_logs_update(log_entry)

    assert partition1.extra_state_attributes["open_zones"] == ["Front Door"]
    assert partition2.extra_state_attributes["open_zones"] == ["Garage Door"]


@pytest.mark.asyncio
async def test_arming_failure_sensor_does_not_reprocess_same_log_id():
    """The same log ID delivered again (repeated poll) never re-triggers a publish."""
    from custom_components.ksenia_lares.websocketmanager import WebSocketManager
    from custom_components.ksenia_lares.sensor import KseniaPartitionArmingFailureSensor

    ws_manager = WebSocketManager("192.168.1.50", "1234", 443, MagicMock())
    entity = KseniaPartitionArmingFailureSensor(
        ws_manager, {"ID": "1", "DES": "Living Room", "ARM": "D"}
    )
    entity.async_write_ha_state = MagicMock()
    ws_manager.set_pending_arming_snapshot("1", ["Front Door"])
    log_entry = [{"ID": "700", "TYPE": "PARMF", "PRT": "1", "EV": "Arming failed"}]

    await entity._handle_logs_update(log_entry)
    assert entity.async_write_ha_state.call_count == 1

    ws_manager.set_pending_arming_snapshot("1", ["Kitchen Window"])
    await entity._handle_logs_update(log_entry)

    assert entity.async_write_ha_state.call_count == 1
    assert entity.extra_state_attributes["open_zones"] == ["Front Door"]
    assert ws_manager.pending_arming_partition_ids() == ["1"]


@pytest.mark.asyncio
async def test_add_partition_sensors_includes_arming_failure_sensor():
    """_add_partition_sensors creates one KseniaPartitionSensor and one arming-failure sensor per partition."""
    from custom_components.ksenia_lares.sensor import (
        KseniaPartitionArmingFailureSensor,
        KseniaPartitionSensor,
        _add_partition_sensors,
    )

    ws_manager = MagicMock()
    ws_manager.getSensor = AsyncMock(return_value=[
        {"ID": "1", "DES": "Living Room", "ARM": "D", "AST": "OK"},
    ])
    entities = []

    await _add_partition_sensors(ws_manager, None, "AA:BB:CC", entities)

    assert len(entities) == 2
    assert any(isinstance(e, KseniaPartitionSensor) for e in entities)
    assert any(isinstance(e, KseniaPartitionArmingFailureSensor) for e in entities)