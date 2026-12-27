"""Less travelled paths of setup/unload, the config flow, buttons and thermostats."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components import ksenia_lares
from custom_components.ksenia_lares import climate
from custom_components.ksenia_lares.button import KseniaClearButtonEntity
from custom_components.ksenia_lares.config_flow import KseniaConfigFlow, _current_settings
from custom_components.ksenia_lares.const import CONF_HOST, CONF_PIN, CONF_PORT, CONF_SSL, DOMAIN

SETTINGS = {CONF_HOST: "192.168.1.50", CONF_PIN: "123456", CONF_PORT: 443, CONF_SSL: True}


def _entry(**extra):
    entry = MagicMock(entry_id="e1", title="Panel", data=dict(SETTINGS), options={})
    for name, value in extra.items():
        setattr(entry, name, value)
    return entry


def _manager():
    manager = MagicMock()
    manager.stop = AsyncMock()
    manager.connect = AsyncMock()
    manager.connectSecure = AsyncMock()
    manager.wait_for_initial_data = AsyncMock()
    manager.getSystemVersion = AsyncMock(return_value={"MAC": "AA"})
    return manager


def _hass():
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
    hass.config_entries.async_unload = AsyncMock()
    hass.config_entries.async_setup = AsyncMock()
    hass.config_entries.flow.async_progress_by_handler.return_value = []
    return hass


def test_reauth_is_not_dismissed_while_it_restarts_the_entry():
    hass = _hass()
    hass.data = {DOMAIN: {"reauth_running_e1": True}}

    ksenia_lares._dismiss_reauth(hass, _entry())

    hass.config_entries.flow.async_progress_by_handler.assert_not_called()


@pytest.mark.asyncio
async def test_lost_connection_reloads_the_entry():
    hass = _hass()
    with patch.object(ksenia_lares, "WebSocketManager", return_value=_manager()) as factory:
        await ksenia_lares._setup_connection(hass, _entry(), "1.2.3.4", 443, "1", True, "ksenia")

    await factory.call_args.kwargs["on_prolonged_connection_loss"]()

    hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
@pytest.mark.parametrize("inside_a_task", [True, False])
async def test_shutdown_releases_the_panel_session(inside_a_task):
    hass, manager = _hass(), _manager()
    task = asyncio.current_task() if inside_a_task else None

    with (
        patch.object(ksenia_lares, "WebSocketManager", return_value=manager),
        patch.object(ksenia_lares.asyncio, "current_task", return_value=task),
        patch.object(ksenia_lares, "_migrate_device_identifier"),
        patch.object(ksenia_lares, "_register_device"),
    ):
        assert await ksenia_lares.async_setup_entry(hass, _entry())
    release = hass.bus.async_listen_once.call_args[0][1]
    await release(None)

    manager.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_unload_after_setup_already_finished():
    hass = _hass()
    done = asyncio.get_running_loop().create_future()
    done.set_result(True)
    ksenia_lares._SETUP_TASKS["e1"] = done

    assert await ksenia_lares.async_unload_entry(hass, _entry())
    assert "e1" not in ksenia_lares._SETUP_TASKS


def test_ssl_chosen_in_the_options_wins():
    assert _current_settings(_entry(options={CONF_SSL: False}))[CONF_SSL] is False


def _flow(entry):
    flow = KseniaConfigFlow()
    flow.hass = _hass()
    flow.hass.config_entries.async_get_entry.return_value = entry
    flow.context = {"entry_id": "e1", "source": "reauth"}
    return flow


@pytest.mark.asyncio
async def test_disabled_entry_is_not_started_after_a_failed_test():
    entry = _entry(disabled_by="user")
    flow = _flow(entry)

    with patch.object(flow, "_test_connection", AsyncMock(return_value={"base": "cannot_connect"})):
        result, errors = await flow._test_and_save(dict(SETTINGS), entry)

    assert result is None and errors == {"base": "cannot_connect"}
    flow.hass.config_entries.async_setup.assert_not_awaited()


@pytest.mark.asyncio
async def test_reauth_does_not_contact_the_panel_with_invalid_input():
    flow = _flow(_entry())

    with patch.object(flow, "_input_errors", return_value={"pin": "invalid_pin"}):
        result = await flow.async_step_reauth_confirm({CONF_PIN: ""})

    assert result["errors"] == {"pin": "invalid_pin"}
    flow.hass.config_entries.async_unload.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconfigure_keeps_the_typed_values_on_invalid_input():
    flow = _flow(_entry())

    result = await flow.async_step_reconfigure({**SETTINGS, CONF_HOST: "nope"})

    assert result["type"] == "form" and result["errors"]
    flow.hass.config_entries.async_unload.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_clear_button_sends_nothing():
    manager = MagicMock(available=True)
    button = KseniaClearButtonEntity(manager, "other", "clear_other", base_id="mac")

    await button.async_press()

    assert not [c for c in manager.method_calls if c[0].startswith("clear")]


def _thermostat(cfg=None, written=True):
    manager = MagicMock()
    manager.write_thermostat_config = AsyncMock(return_value=written)
    data = {"sensor_id": "1", "thermo_id": "10", "DES": "Hall", "status": {}, "cfg": cfg or {}}
    entity = climate.KseniaClimateEntity(manager, data, None, "mac")
    entity.async_write_ha_state = MagicMock()
    return entity


def test_only_configured_setpoints_are_reported():
    attrs = _thermostat({"ACT_SEA": "WIN", "WIN": {"T1": "18"}}).extra_state_attributes

    assert attrs["setpoint_t1"] == "18"
    assert "setpoint_t2" not in attrs


@pytest.mark.asyncio
async def test_unsupported_mode_is_not_written():
    entity = _thermostat()

    await entity.async_set_hvac_mode("dry")

    entity.ws_manager.write_thermostat_config.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, value",
    [("async_set_temperature", {"temperature": 21}), ("async_set_preset_mode", {"preset_mode": "eco"})],
)
async def test_refused_thermostat_write_changes_nothing(method, value):
    entity = _thermostat({"ACT_SEA": "WIN", "WIN": {"T1": "18"}}, written=False)

    await getattr(entity, method)(**value)

    entity.async_write_ha_state.assert_not_called()


def test_older_releases_get_the_previous_temperature_names():
    class Old:
        native_current_temperature = property(lambda _: 20)
        native_target_temperature = property(lambda _: 21)

    climate._add_legacy_temperature_names(Old)

    assert (Old().current_temperature, Old().target_temperature) == (20, 21)
    assert Old().temperature_unit == "°C"
