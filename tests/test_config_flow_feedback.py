"""Config flow behaviour reported after testing 2.5.2-beta on a real panel (#93)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.ksenia_lares.config_flow import KseniaConfigFlow
from custom_components.ksenia_lares.websocketmanager import (
    AuthenticationError,
    WebSocketManager,
)

MANAGER = "custom_components.ksenia_lares.config_flow.WebSocketManager"


def _input(login_type="supervisor", **extra):
    return {
        "host": "192.168.1.50",
        "pin": "4DC65C",
        "login_type": login_type,
        "port": 443,
        "ssl": True,
        "brand": "ksenia",
        "platforms": ["light"],
        **extra,
    }


def _manager(user_pin_reason=None, connect_error=None):
    manager = MagicMock()
    manager.connectSecure = AsyncMock(side_effect=connect_error)
    manager.check_user_pin = AsyncMock(return_value=user_pin_reason)
    manager.stop = AsyncMock()
    return manager


def _reconfigure_flow(data):
    flow = KseniaConfigFlow()
    flow.context = {"entry_id": "e1"}
    flow.hass = MagicMock()
    entry = MagicMock(entry_id="e1", disabled_by=None, data=data)
    entries = flow.hass.config_entries
    entries.async_get_entry.return_value = entry
    entries.async_unload = AsyncMock()
    entries.async_setup = AsyncMock()
    entries.async_reload = AsyncMock()
    return flow


def _form_values(result):
    """Values the form is prefilled with."""
    values = {}
    for marker in result["data_schema"].schema:
        if marker.description and "suggested_value" in marker.description:
            values[str(marker)] = marker.description["suggested_value"]
        elif callable(marker.default):
            values[str(marker)] = marker.default()
    return values


async def test_reconfigure_keeps_what_was_submitted_after_an_error():
    flow = _reconfigure_flow(_input(user_pin="111111"))
    submitted = _input("user", pin="999999", port=8080)

    with patch(MANAGER, return_value=_manager(connect_error=ConnectionError("no"))):
        result = await flow.async_step_reconfigure(submitted)

    values = _form_values(result)
    assert values["login_type"] == "user"
    assert values["pin"] == "999999"
    assert values["port"] == 8080
    assert values["user_pin"] is None


@pytest.mark.parametrize("login_type", ["user", "supervisor"])
async def test_refused_pin_names_the_login_type(login_type):
    error = AuthenticationError("refused", reason="LOGIN_KO")

    with patch(MANAGER, return_value=_manager(connect_error=error)):
        errors = await KseniaConfigFlow()._test_connection(_input(login_type))

    assert errors == {"pin": f"invalid_pin_{login_type}"}


@pytest.mark.parametrize("step", ["user", "reconfigure"])
async def test_user_pin_with_a_user_login_is_rejected_before_connecting(step):
    flow = _reconfigure_flow(_input("user")) if step == "reconfigure" else KseniaConfigFlow()

    with patch(MANAGER) as manager:
        result = await getattr(flow, f"async_step_{step}")(_input("user", user_pin="111111"))

    assert result["errors"] == {"user_pin": "user_pin_unused"}
    manager.assert_not_called()
    if step == "reconfigure":
        flow.hass.config_entries.async_unload.assert_not_called()


@pytest.mark.parametrize(
    ("extra", "reason", "step_id"),
    [
        ({}, None, "confirm_no_user_pin"),
        ({"user_pin": "111111"}, "MAX_NUMBER_OF_LOGIN", "confirm_unverified_user_pin"),
    ],
)
async def test_setup_asks_for_confirmation_before_saving(extra, reason, step_id):
    flow = KseniaConfigFlow()

    with patch(MANAGER, return_value=_manager(user_pin_reason=reason)):
        result = await flow.async_step_user(_input(**extra))

    assert result["type"] == "form"
    assert result["step_id"] == step_id

    result = await getattr(flow, f"async_step_{step_id}")({})

    assert result["type"] == "create_entry"
    assert result["data"] == _input(**extra)


async def test_reconfigure_restores_the_integration_while_waiting_for_confirmation():
    flow = _reconfigure_flow(_input(user_pin="111111"))
    entries = flow.hass.config_entries

    with patch(MANAGER, return_value=_manager()):
        result = await flow.async_step_reconfigure(_input())

    assert result["step_id"] == "confirm_no_user_pin"
    entries.async_setup.assert_awaited_once_with("e1")
    entries.async_update_entry.assert_not_called()

    result = await flow.async_step_confirm_no_user_pin({})

    assert result["reason"] == "reconfigure_successful"
    assert entries.async_update_entry.call_args.kwargs["data"] == _input()
    entries.async_reload.assert_awaited_once_with("e1")


async def test_verified_user_pin_is_saved_without_confirmation():
    with patch(MANAGER, return_value=_manager()):
        result = await KseniaConfigFlow().async_step_user(_input(user_pin="111111"))

    assert result["type"] == "create_entry"


@pytest.mark.parametrize(
    ("login", "expected"),
    [
        (AsyncMock(return_value=(3, None)), None),
        (AsyncMock(return_value=(-1, "LOGIN_KO")), "LOGIN_KO"),
        (AsyncMock(side_effect=TimeoutError()), "NO_ANSWER"),
    ],
)
async def test_check_user_pin_only_returns_none_when_accepted(login, expected):
    manager = WebSocketManager("192.168.1.50", "4DC65C", 443, MagicMock())
    manager._open_temp_connection = AsyncMock()
    manager._cleanup_temp_connection = AsyncMock()

    with patch("custom_components.ksenia_lares.websocketmanager.ws_login", login):
        assert await manager.check_user_pin("111111") == expected
