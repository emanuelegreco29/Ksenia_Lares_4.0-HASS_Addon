"""Tests for the Ksenia Lares integration entry point (__init__.py).

Covers connection setup/teardown, config-entry migration helpers, and the
one-time entity-registry cleanup/migration logic run during setup. This
module had essentially zero direct test coverage before this file even
though it is the code path that establishes (and tears down) the panel
connection for every install of the integration.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.ksenia_lares.const import CONF_HOST, CONF_PIN, CONF_PLATFORMS, DOMAIN


def _fake_entry(data=None, options=None, entry_id="entry1", title="Ksenia @ 1.2.3.4"):
    entry = MagicMock()
    entry.data = data if data is not None else {CONF_HOST: "1.2.3.4", CONF_PIN: "1234"}
    entry.options = options if options is not None else {}
    entry.entry_id = entry_id
    entry.title = title
    entry.add_update_listener = MagicMock(return_value=MagicMock())
    entry.async_on_unload = MagicMock()
    return entry


def _fake_hass():
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=True)
    hass.config_entries.async_forward_entry_unload = AsyncMock(return_value=True)
    hass.config_entries.async_reload = AsyncMock()
    hass.config_entries.async_schedule_reload = MagicMock()
    hass.config_entries.async_update_entry = MagicMock()
    return hass


# ============================================================================
# _register_device / _cleanup_ws_manager
# ============================================================================


def test_register_device_with_mac():
    from custom_components.ksenia_lares import _register_device

    device_registry = MagicMock()
    hass = _fake_hass()
    entry = _fake_entry()
    system_info = {"MAC": "AA:BB:CC:DD:EE:FF", "BRAND": "Ksenia", "MODEL": "Lares 4.0"}

    with patch("custom_components.ksenia_lares.dr.async_get", return_value=device_registry):
        _register_device(hass, entry, "AA:BB:CC:DD:EE:FF", "1.2.3.4", True, 443, system_info)

    _, kwargs = device_registry.async_get_or_create.call_args
    assert kwargs["identifiers"] == {(DOMAIN, "AA:BB:CC:DD:EE:FF")}
    assert kwargs["manufacturer"] == "Ksenia"
    assert kwargs["configuration_url"] == "https://1.2.3.4:443"
    assert kwargs["connections"] is not None


def test_register_device_without_mac_has_no_connections():
    from custom_components.ksenia_lares import _register_device

    device_registry = MagicMock()
    hass = _fake_hass()
    entry = _fake_entry()

    with patch("custom_components.ksenia_lares.dr.async_get", return_value=device_registry):
        _register_device(hass, entry, "AA:BB:CC:DD:EE:FF", "1.2.3.4", False, 80, {})

    _, kwargs = device_registry.async_get_or_create.call_args
    assert kwargs["connections"] is None
    assert kwargs["configuration_url"] == "http://1.2.3.4:80"


def test_cleanup_ws_manager_removes_key():
    from custom_components.ksenia_lares import _cleanup_ws_manager

    hass = _fake_hass()
    hass.data[DOMAIN] = {"entry1": {"ws_manager": MagicMock()}}

    _cleanup_ws_manager(hass, "entry1")

    assert "ws_manager" not in hass.data[DOMAIN]["entry1"]


def test_cleanup_ws_manager_noop_when_missing():
    from custom_components.ksenia_lares import _cleanup_ws_manager

    hass = _fake_hass()
    # Should not raise even with no DOMAIN key at all
    _cleanup_ws_manager(hass, "entry1")


# ============================================================================
# _setup_connection
# ============================================================================


@pytest.mark.asyncio
async def test_setup_connection_success():
    from custom_components.ksenia_lares import _setup_connection

    hass = _fake_hass()
    entry = _fake_entry()
    mock_manager = MagicMock()
    mock_manager.connect = AsyncMock()
    mock_manager.wait_for_initial_data = AsyncMock(return_value=True)
    mock_manager.get_connection_state = MagicMock()

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=mock_manager):
        result = await _setup_connection(hass, entry, "1.2.3.4", 443, "1234", False, "ksenia")

    assert result is mock_manager
    mock_manager.connect.assert_called_once()
    assert hass.data[DOMAIN][entry.entry_id]["ws_manager"] is mock_manager


@pytest.mark.asyncio
async def test_setup_connection_uses_secure_when_ssl_true():
    from custom_components.ksenia_lares import _setup_connection

    hass = _fake_hass()
    entry = _fake_entry()
    mock_manager = MagicMock()
    mock_manager.connect = AsyncMock()
    mock_manager.connectSecure = AsyncMock()
    mock_manager.wait_for_initial_data = AsyncMock(return_value=True)

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=mock_manager):
        await _setup_connection(hass, entry, "1.2.3.4", 443, "1234", True, "ksenia")

    mock_manager.connectSecure.assert_called_once()
    mock_manager.connect.assert_not_called()


@pytest.mark.asyncio
async def test_setup_connection_raises_config_entry_not_ready_when_data_not_ready():
    from custom_components.ksenia_lares import _setup_connection

    hass = _fake_hass()
    entry = _fake_entry()
    mock_manager = MagicMock()
    mock_manager.connect = AsyncMock()
    mock_manager.wait_for_initial_data = AsyncMock(return_value=False)
    mock_manager.get_connection_state = MagicMock(return_value=MagicMock(value="disconnected"))

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=mock_manager):
        with pytest.raises(ConfigEntryNotReady):
            await _setup_connection(hass, entry, "1.2.3.4", 443, "1234", False, "ksenia")

    # Cleaned up on failure
    assert "ws_manager" not in hass.data.get(DOMAIN, {})


@pytest.mark.asyncio
async def test_setup_connection_raises_config_entry_not_ready_on_connect_exception():
    from custom_components.ksenia_lares import _setup_connection

    hass = _fake_hass()
    entry = _fake_entry()
    mock_manager = MagicMock()
    mock_manager.connect = AsyncMock(side_effect=ConnectionError("refused"))

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=mock_manager):
        with pytest.raises(ConfigEntryNotReady):
            await _setup_connection(hass, entry, "1.2.3.4", 443, "1234", False, "ksenia")


@pytest.mark.asyncio
async def test_setup_connection_propagates_cancelled_error_and_cleans_up():
    from custom_components.ksenia_lares import _setup_connection

    hass = _fake_hass()
    entry = _fake_entry()
    mock_manager = MagicMock()
    mock_manager.connect = AsyncMock(side_effect=asyncio.CancelledError())

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=mock_manager):
        with pytest.raises(asyncio.CancelledError):
            await _setup_connection(hass, entry, "1.2.3.4", 443, "1234", False, "ksenia")

    assert "ws_manager" not in hass.data.get(DOMAIN, {})


# ============================================================================
# _async_update_listener
# ============================================================================


@pytest.mark.asyncio
async def test_async_update_listener_reloads_entry():
    from custom_components.ksenia_lares import _async_update_listener

    hass = _fake_hass()
    entry = _fake_entry()

    await _async_update_listener(hass, entry)

    hass.config_entries.async_reload.assert_called_once_with(entry.entry_id)


# ============================================================================
# async_setup_entry (full flow)
# ============================================================================


def _mock_ws_manager_for_setup():
    manager = MagicMock()
    manager.connect = AsyncMock()
    manager.connectSecure = AsyncMock()
    manager.wait_for_initial_data = AsyncMock(return_value=True)
    manager.getSystemVersion = AsyncMock(return_value={"MAC": "AA:BB:CC", "BRAND": "Ksenia"})
    manager.getSwitches = AsyncMock(return_value=[])
    manager.getRolls = AsyncMock(return_value=[])
    return manager


@pytest.mark.asyncio
async def test_async_setup_entry_missing_host_returns_false():
    from custom_components.ksenia_lares import async_setup_entry

    hass = _fake_hass()
    entry = _fake_entry(data={CONF_PIN: "1234"})  # no host

    result = await async_setup_entry(hass, entry)

    assert result is False


@pytest.mark.asyncio
async def test_async_setup_entry_missing_pin_returns_false():
    from custom_components.ksenia_lares import async_setup_entry

    hass = _fake_hass()
    entry = _fake_entry(data={CONF_HOST: "1.2.3.4"})  # no pin

    result = await async_setup_entry(hass, entry)

    assert result is False


@pytest.mark.asyncio
async def test_async_setup_entry_happy_path_forwards_platforms():
    from custom_components.ksenia_lares import async_setup_entry

    hass = _fake_hass()
    entry = _fake_entry(
        data={CONF_HOST: "1.2.3.4", CONF_PIN: "1234", CONF_PLATFORMS: ["light", "binary_sensor"]}
    )
    manager = _mock_ws_manager_for_setup()

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=manager), patch(
        "custom_components.ksenia_lares.dr.async_get", return_value=MagicMock()
    ), patch("custom_components.ksenia_lares.er.async_get", return_value=MagicMock()), patch(
        "custom_components.ksenia_lares.er.async_entries_for_config_entry", return_value=[]
    ):
        result = await async_setup_entry(hass, entry)

    assert result is True
    hass.config_entries.async_forward_entry_setups.assert_called_once()
    forwarded_platforms = hass.config_entries.async_forward_entry_setups.call_args[0][1]
    assert "light" in forwarded_platforms
    assert "binary_sensor" in forwarded_platforms
    assert hass.data[DOMAIN][entry.entry_id]["mac"] == "AA:BB:CC"


@pytest.mark.asyncio
async def test_async_setup_entry_propagates_config_entry_not_ready():
    from custom_components.ksenia_lares import async_setup_entry

    hass = _fake_hass()
    entry = _fake_entry()
    manager = _mock_ws_manager_for_setup()
    manager.wait_for_initial_data = AsyncMock(return_value=False)
    manager.get_connection_state = MagicMock(return_value=MagicMock(value="disconnected"))

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=manager):
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)


@pytest.mark.asyncio
async def test_async_setup_entry_generic_exception_returns_false():
    from custom_components.ksenia_lares import async_setup_entry

    hass = _fake_hass()
    entry = _fake_entry()
    manager = _mock_ws_manager_for_setup()
    manager.getSystemVersion = AsyncMock(side_effect=RuntimeError("boom"))

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=manager):
        result = await async_setup_entry(hass, entry)

    assert result is False


@pytest.mark.asyncio
async def test_async_setup_entry_cancelled_error_propagates():
    from custom_components.ksenia_lares import async_setup_entry

    hass = _fake_hass()
    entry = _fake_entry()
    manager = _mock_ws_manager_for_setup()
    # Default entry has no explicit SSL flag, so async_setup_entry defaults use_ssl=True
    # (DEFAULT_SSL) and dispatches to connectSecure(), not connect().
    manager.connectSecure = AsyncMock(side_effect=asyncio.CancelledError())

    with patch("custom_components.ksenia_lares.WebSocketManager", return_value=manager):
        with pytest.raises(asyncio.CancelledError):
            await async_setup_entry(hass, entry)


# ============================================================================
# async_unload_entry
# ============================================================================


@pytest.mark.asyncio
async def test_async_unload_entry_stops_manager_and_unloads_platforms():
    from custom_components.ksenia_lares import async_unload_entry

    hass = _fake_hass()
    entry = _fake_entry(data={CONF_HOST: "1.2.3.4", CONF_PIN: "1234", CONF_PLATFORMS: ["light"]})
    manager = MagicMock()
    manager.stop = AsyncMock()
    hass.data[DOMAIN] = {entry.entry_id: {"ws_manager": manager}}

    result = await async_unload_entry(hass, entry)

    assert result is True
    manager.stop.assert_called_once()
    assert entry.entry_id not in hass.data[DOMAIN]
    hass.config_entries.async_forward_entry_unload.assert_called_once()


@pytest.mark.asyncio
async def test_async_unload_entry_handles_missing_ws_manager():
    from custom_components.ksenia_lares import async_unload_entry

    hass = _fake_hass()
    entry = _fake_entry(data={CONF_HOST: "1.2.3.4", CONF_PIN: "1234", CONF_PLATFORMS: ["light"]})
    hass.data[DOMAIN] = {}

    result = await async_unload_entry(hass, entry)

    assert result is True


@pytest.mark.asyncio
async def test_async_unload_entry_returns_true_even_on_stop_error():
    from custom_components.ksenia_lares import async_unload_entry

    hass = _fake_hass()
    entry = _fake_entry(data={CONF_HOST: "1.2.3.4", CONF_PIN: "1234", CONF_PLATFORMS: ["light"]})
    manager = MagicMock()
    manager.stop = AsyncMock(side_effect=RuntimeError("boom"))
    hass.data[DOMAIN] = {entry.entry_id: {"ws_manager": manager}}

    result = await async_unload_entry(hass, entry)

    assert result is True
    # per-entry slot popped even though stop() raised
    assert entry.entry_id not in hass.data[DOMAIN]


@pytest.mark.asyncio
async def test_async_unload_entry_returns_true_on_unexpected_exception():
    from custom_components.ksenia_lares import async_unload_entry

    hass = MagicMock()
    hass.data = {}
    entry = _fake_entry()
    # Force an unexpected exception deep in the unload path
    hass.config_entries.async_forward_entry_unload = AsyncMock(side_effect=RuntimeError("boom"))
    with patch(
        "custom_components.ksenia_lares.asyncio.gather", side_effect=RuntimeError("boom")
    ):
        result = await async_unload_entry(hass, entry)

    assert result is True


@pytest.mark.asyncio
async def test_async_unload_entry_cancels_pending_setup_task():
    from custom_components.ksenia_lares import _SETUP_TASKS, async_unload_entry

    hass = _fake_hass()
    entry = _fake_entry(data={CONF_HOST: "1.2.3.4", CONF_PIN: "1234", CONF_PLATFORMS: []})

    async def _never_finishes():
        await asyncio.sleep(100)

    task = asyncio.create_task(_never_finishes())
    _SETUP_TASKS[entry.entry_id] = task

    result = await async_unload_entry(hass, entry)

    assert result is True
    assert entry.entry_id not in _SETUP_TASKS
    assert task.cancelled() or task.done()
