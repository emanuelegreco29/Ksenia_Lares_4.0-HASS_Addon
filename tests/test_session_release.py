"""The panel keeps a single supervisor connection, so every session must be released.

Regression tests for issue #93: "Reconfigure" opened a second supervisor login
while the integration still held the first one, the panel answered
MAX_NUMBER_OF_LOGIN and the form reported a wrong PIN.
"""

import asyncio
import importlib.util
import logging
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import uvicorn

from custom_components.ksenia_lares import _setup_connection
from custom_components.ksenia_lares.config_flow import KseniaConfigFlow
from custom_components.ksenia_lares.const import DOMAIN
from custom_components.ksenia_lares.websocketmanager import (
    AuthenticationError,
    WebSocketManager,
)

HOST = "127.0.0.1"
PORT = 18767
SERVER_PATH = Path(__file__).parent.parent / "simulator" / "server.py"
SUPERVISOR_PIN = "4DC65C"
USER_PIN = "111111"


@pytest.fixture
async def panel():
    """Run the simulator in-process and close every manager opened against it."""
    spec = importlib.util.spec_from_file_location("ksenia_sim_sessions", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    server = uvicorn.Server(
        uvicorn.Config(module.app, host=HOST, port=PORT, log_level="warning")
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield module.state
    finally:
        server.should_exit = True
        server.force_exit = True
        await task


def _manager(login_type="supervisor", pin=SUPERVISOR_PIN, **kwargs):
    return WebSocketManager(
        HOST, pin, PORT, logging.getLogger("test"), max_retries=1, login_type=login_type, **kwargs
    )


def _user_input(**extra):
    return {
        "host": HOST,
        "pin": SUPERVISOR_PIN,
        "login_type": "supervisor",
        "port": PORT,
        "ssl": False,
        "platforms": ["sensor"],
        **extra,
    }


@pytest.mark.integration
@pytest.mark.parametrize(
    ("login_type", "payload_type"), [("supervisor", "IP_SUPERV"), ("user", "USER")]
)
async def test_stop_logs_out_with_the_login_payload_type(panel, login_type, payload_type):
    manager = _manager(login_type)
    await manager.connect()

    await manager.stop()

    assert panel.logouts == [payload_type]


@pytest.mark.integration
async def test_supervisor_can_log_in_again_right_after_stop(panel):
    panel.free_session_on_disconnect = False
    first = _manager()
    await first.connect()
    await first.stop()

    second = _manager()
    await second.connect()
    await second.stop()


@pytest.mark.integration
async def test_second_supervisor_login_is_refused_with_the_panel_reason(panel):
    first = _manager()
    await first.connect()
    second = _manager()
    try:
        with pytest.raises(AuthenticationError) as error:
            await second.connect()
        assert error.value.reason == "MAX_NUMBER_OF_LOGIN"
    finally:
        await second.stop()
        await first.stop()


def _reconfigure_flow(entry, running):
    """A config flow whose unload stops the running integration session."""
    flow = KseniaConfigFlow()
    flow.context = {"entry_id": "e1"}
    flow.hass = MagicMock()
    entries = flow.hass.config_entries
    entries.async_get_entry.return_value = entry

    async def unload(_entry_id):
        await running.stop()

    entries.async_unload = AsyncMock(side_effect=unload)
    entries.async_setup = AsyncMock()
    entries.async_reload = AsyncMock()
    return flow


def _entry():
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.disabled_by = None
    entry.data = _user_input()
    return entry


@pytest.mark.integration
async def test_reconfigure_works_while_the_integration_is_connected(panel):
    panel.free_session_on_disconnect = False
    running = _manager()
    await running.connect()
    flow = _reconfigure_flow(_entry(), running)

    result = await flow.async_step_reconfigure(_user_input(user_pin=USER_PIN))

    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    flow.hass.config_entries.async_unload.assert_awaited_once_with("e1")
    flow.hass.config_entries.async_reload.assert_awaited_once_with("e1")
    assert panel.supervisor_session is None


@pytest.mark.integration
async def test_failed_reconfigure_restores_the_integration(panel):
    panel.user_pins = {USER_PIN}
    running = _manager()
    await running.connect()
    flow = _reconfigure_flow(_entry(), running)

    result = await flow.async_step_reconfigure(_user_input(user_pin="999999"))

    assert result["errors"] == {"user_pin": "invalid_pin"}
    flow.hass.config_entries.async_setup.assert_awaited_once_with("e1")
    flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.integration
async def test_busy_panel_is_not_reported_as_a_wrong_pin(panel):
    other = _manager()
    await other.connect()
    try:
        errors = await KseniaConfigFlow()._test_connection(_user_input())
        assert errors == {"base": "max_sessions"}
    finally:
        await other.stop()


@pytest.mark.parametrize(
    ("reason", "errors"),
    [
        ("LOGIN_KO", {"pin": "invalid_pin_supervisor"}),
        ("WRONG_PIN", {"pin": "invalid_pin_supervisor"}),
        ("MAX_NUMBER_OF_LOGIN", {"base": "max_sessions"}),
        ("PIN_DISABLED", {"base": "login_refused"}),
    ],
)
async def test_login_refusals_map_to_form_errors(reason, errors):
    manager = MagicMock()
    manager.connect = AsyncMock(side_effect=AuthenticationError("refused", reason=reason))
    manager.stop = AsyncMock()

    with patch(
        "custom_components.ksenia_lares.config_flow.WebSocketManager", return_value=manager
    ):
        assert await KseniaConfigFlow()._test_connection(_user_input()) == errors


@pytest.mark.integration
async def test_setup_without_initial_data_releases_the_session(panel):
    panel.free_session_on_disconnect = False
    hass = MagicMock()
    hass.data = {}
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {"login_type": "supervisor"}
    entry.options = {}

    with (
        patch.object(WebSocketManager, "wait_for_initial_data", AsyncMock(return_value=False)),
        pytest.raises(Exception, match="Initial data not available"),
    ):
        await _setup_connection(hass, entry, HOST, PORT, SUPERVISOR_PIN, False, "ksenia")

    assert panel.logouts == ["IP_SUPERV"]
    assert "ws_manager" not in hass.data[DOMAIN]["e1"]


async def test_refused_reconnection_asks_home_assistant_to_retry():
    callback = AsyncMock()
    manager = _manager(on_prolonged_connection_loss=callback)
    manager.connect = AsyncMock(
        side_effect=AuthenticationError("refused", reason="MAX_NUMBER_OF_LOGIN")
    )

    await manager._reconnect_in_background()

    callback.assert_awaited_once()
