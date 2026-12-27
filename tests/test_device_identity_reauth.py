"""The device is identified by MAC, and a refused PIN asks for a new one."""

import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.ksenia_lares import (
    _migrate_device_identifier,
    _setup_connection,
    async_setup_entry,
)
from custom_components.ksenia_lares.config_flow import KseniaConfigFlow
from custom_components.ksenia_lares.const import CONF_HOST, CONF_MAC, CONF_PIN, DOMAIN
from custom_components.ksenia_lares.helpers import build_device_info
from custom_components.ksenia_lares.websocketmanager import (
    AuthenticationError,
    WebSocketManager,
)

MODULE = "custom_components.ksenia_lares"
MAC = "AA:BB:CC:DD:EE:FF"


def _entry(**data):
    entry = MagicMock()
    entry.data = {CONF_HOST: "1.2.3.4", CONF_PIN: "1234", **data}
    entry.options = {}
    entry.entry_id = "entry1"
    return entry


def _hass():
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_forward_entry_setups = AsyncMock()
    hass.config_entries.async_unload = AsyncMock()
    hass.config_entries.async_reload = AsyncMock()
    hass.config_entries.async_setup = AsyncMock()
    hass.config_entries.flow.async_progress_by_handler = MagicMock(return_value=[])
    return hass


def _device(device_id, *identifiers):
    return SimpleNamespace(id=device_id, identifiers=set(identifiers))


def _registries(devices, entities_per_device):
    """Patch the device and entity registries with the given content."""
    device_registry = MagicMock()
    return (
        device_registry,
        patch(f"{MODULE}.dr.async_get", return_value=device_registry),
        patch(f"{MODULE}.dr.async_entries_for_config_entry", return_value=devices),
        patch(f"{MODULE}.er.async_get", return_value=MagicMock()),
        patch(
            f"{MODULE}.er.async_entries_for_device",
            side_effect=lambda _reg, device_id, **_kw: [1] * entities_per_device.get(device_id, 0),
        ),
    )


def _migrate(devices, entities_per_device):
    registry, *patches = _registries(devices, entities_per_device)
    with patches[0], patches[1], patches[2], patches[3]:
        _migrate_device_identifier(_hass(), _entry(), MAC)
    return registry


def test_device_info_is_identified_by_mac_and_keeps_the_address_in_the_url():
    info = build_device_info("1.2.3.4", 443, True, {}, MAC)
    assert info["identifiers"] == {(DOMAIN, MAC)}
    assert info["configuration_url"] == "https://1.2.3.4:443"


def test_ip_identifiers_are_replaced_and_foreign_ones_kept():
    device = _device("d1", (DOMAIN, "1.2.3.4"), (DOMAIN, "1.2.3.9"), ("other", "x"))
    registry = _migrate([device], {"d1": 5})
    registry.async_update_device.assert_called_once_with(
        "d1", new_identifiers={(DOMAIN, MAC), ("other", "x")}
    )
    registry.async_remove_device.assert_not_called()


def test_device_with_most_entities_is_migrated_and_empty_ones_removed():
    devices = [_device("empty", (DOMAIN, "1.2.3.9")), _device("full", (DOMAIN, "1.2.3.4"))]
    registry = _migrate(devices, {"full": 3})
    registry.async_update_device.assert_called_once_with("full", new_identifiers={(DOMAIN, MAC)})
    registry.async_remove_device.assert_called_once_with("empty")


def test_already_migrated_device_is_left_alone():
    registry = _migrate([_device("d1", (DOMAIN, MAC))], {"d1": 3})
    registry.async_update_device.assert_not_called()
    registry.async_remove_device.assert_not_called()


def test_other_stale_device_with_entities_is_not_removed():
    devices = [_device("new", (DOMAIN, MAC)), _device("old", (DOMAIN, "1.2.3.4"))]
    registry = _migrate(devices, {"new": 1, "old": 1})
    registry.async_update_device.assert_not_called()
    registry.async_remove_device.assert_not_called()


def test_no_device_yet_is_a_noop():
    registry = _migrate([], {})
    registry.async_update_device.assert_not_called()


def _setup_manager(system_info):
    manager = MagicMock()
    manager.connectSecure = AsyncMock()
    manager.wait_for_initial_data = AsyncMock(return_value=True)
    manager.getSystemVersion = AsyncMock(return_value=system_info)
    return manager


async def _setup(entry, system_info):
    hass = _hass()
    _registry, *patches = _registries([], {})
    with patch(f"{MODULE}.WebSocketManager", return_value=_setup_manager(system_info)):
        with patches[0], patches[1], patches[2], patches[3]:
            assert await async_setup_entry(hass, entry) is True
    return hass


async def test_mac_is_remembered_in_the_entry():
    hass = await _setup(_entry(), {"MAC": MAC})
    data = hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert data[CONF_MAC] == MAC


async def test_remembered_mac_is_used_when_the_panel_does_not_report_it():
    hass = await _setup(_entry(**{CONF_MAC: MAC}), {})
    assert hass.data[DOMAIN]["entry1"]["mac"] == MAC
    assert hass.data[DOMAIN]["entry1"]["device_info"]["identifiers"] == {(DOMAIN, MAC)}


async def test_saving_the_mac_does_not_trigger_a_reload():
    order = []
    entry = _entry()
    entry.add_update_listener = MagicMock(side_effect=lambda _l: order.append("listen"))
    hass = _hass()
    hass.config_entries.async_update_entry.side_effect = lambda *a, **k: order.append("update")
    _registry, *patches = _registries([], {})
    with patch(f"{MODULE}.WebSocketManager", return_value=_setup_manager({"MAC": MAC})):
        with patches[0], patches[1], patches[2], patches[3]:
            await async_setup_entry(hass, entry)
    assert order == ["update", "listen"]


@pytest.mark.parametrize(
    "reason, asked",
    [("LOGIN_KO", True), ("WRONG_PIN", True), ("MAX_NUMBER_OF_LOGIN", False)],
)
async def test_refused_pin_asks_for_a_new_one_and_keeps_retrying(reason, asked):
    hass, entry = _hass(), _entry()
    manager = MagicMock()
    manager.connectSecure = AsyncMock(side_effect=AuthenticationError("no", reason=reason))
    manager.stop = AsyncMock()
    with patch(f"{MODULE}.WebSocketManager", return_value=manager):
        with pytest.raises(ConfigEntryNotReady):
            await _setup_connection(hass, entry, "1.2.3.4", 443, "1234", True, "ksenia")
    assert entry.async_start_reauth.called is asked


async def test_successful_setup_dismisses_a_pending_reauth():
    entry = _entry()
    hass = _hass()
    hass.config_entries.flow.async_progress_by_handler.return_value = [
        {"flow_id": "f1", "context": {"source": "reauth", "entry_id": "entry1"}},
        {"flow_id": "f2", "context": {"source": "reauth", "entry_id": "other"}},
        {"flow_id": "f3", "context": {"source": "user"}},
    ]
    _registry, *patches = _registries([], {})
    with patch(f"{MODULE}.WebSocketManager", return_value=_setup_manager({"MAC": MAC})):
        with patches[0], patches[1], patches[2], patches[3]:
            await async_setup_entry(hass, entry)
    hass.config_entries.flow.async_abort.assert_called_once_with("f1")


def _reauth_flow(**data):
    flow = KseniaConfigFlow()
    flow.hass = _hass()
    flow.context = {"source": "reauth", "entry_id": "entry1"}
    entry = _entry(**{CONF_MAC: MAC, **data})
    entry.disabled_by = None
    flow.hass.config_entries.async_get_entry = MagicMock(return_value=entry)
    return flow, entry


async def test_reauth_asks_only_for_the_pin():
    flow, entry = _reauth_flow()
    result = await flow.async_step_reauth(entry.data)
    assert result["step_id"] == "reauth_confirm"
    assert [str(key) for key in result["data_schema"].schema] == [CONF_PIN]


async def test_reauth_of_a_supervisor_login_also_offers_the_user_pin():
    flow, entry = _reauth_flow(login_type="supervisor", user_pin="111111")
    result = await flow.async_step_reauth(entry.data)
    assert [str(key) for key in result["data_schema"].schema] == [CONF_PIN, "user_pin"]


async def test_reauth_saves_the_new_pin_and_keeps_the_rest():
    flow, entry = _reauth_flow(port=8443)
    flow._test_connection = AsyncMock(return_value={})
    result = await flow.async_step_reauth_confirm({CONF_PIN: "9999"})
    assert result["reason"] == "reauth_successful"
    tested = flow._test_connection.call_args[0][0]
    assert (tested[CONF_PIN], tested[CONF_HOST], tested["port"]) == ("9999", "1.2.3.4", 8443)
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[CONF_PIN] == "9999" and saved[CONF_MAC] == MAC
    flow.hass.config_entries.async_reload.assert_awaited_once_with("entry1")


async def test_reauth_with_a_wrong_pin_shows_the_error_and_restarts_the_entry():
    flow, _ = _reauth_flow()
    flow._test_connection = AsyncMock(return_value={CONF_PIN: "invalid_pin_user"})
    result = await flow.async_step_reauth_confirm({CONF_PIN: "0000"})
    assert result["errors"] == {CONF_PIN: "invalid_pin_user"}
    flow.hass.config_entries.async_unload.assert_awaited_once_with("entry1")
    flow.hass.config_entries.async_setup.assert_awaited_once_with("entry1")


async def test_reauth_reads_entries_made_by_old_versions():
    flow, entry = _reauth_flow()
    entry.data = {"Host": "1.2.3.4", "Pin": "1", "Port": 8443, "SSL": False}
    flow._test_connection = AsyncMock(return_value={})
    await flow.async_step_reauth_confirm({CONF_PIN: "9999"})
    tested = flow._test_connection.call_args[0][0]
    assert (tested[CONF_HOST], tested["port"], tested["ssl"]) == ("1.2.3.4", 8443, False)


async def test_reauth_of_a_removed_entry_aborts():
    flow, _ = _reauth_flow()
    flow.hass.config_entries.async_get_entry.return_value = None
    result = await flow.async_step_reauth_confirm({CONF_PIN: "1"})
    assert result["reason"] == "entry_not_found"


def test_tls_context_is_pinned_to_1_2_without_deprecated_protocol(recwarn):
    context = WebSocketManager("1.2.3.4", "1", 443, MagicMock())._build_ssl_context()
    assert context.minimum_version == context.maximum_version == ssl.TLSVersion.TLSv1_2
    assert context.verify_mode == ssl.CERT_NONE and context.check_hostname is False
    assert not [w for w in recwarn if issubclass(w.category, DeprecationWarning)]


def test_async_listener_check_does_not_use_the_deprecated_asyncio_helper(recwarn):
    async def listener(_data):
        pass

    WebSocketManager("1.2.3.4", "1", 443, MagicMock()).register_listener("zones", listener)
    assert not [w for w in recwarn if issubclass(w.category, DeprecationWarning)]
