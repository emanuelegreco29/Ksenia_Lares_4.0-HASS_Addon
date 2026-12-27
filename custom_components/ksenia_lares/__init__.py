"""Ksenia Lares Home Assistant Integration."""

import asyncio
import contextlib
import logging

from homeassistant.const import CONF_SCAN_INTERVAL, EVENT_HOMEASSISTANT_STOP
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC

from .const import (
    CONF_BRAND,
    CONF_HOST,
    CONF_LOGIN_TYPE,
    CONF_MAC,
    CONF_PIN,
    CONF_PLATFORMS,
    CONF_PORT,
    CONF_SSL,
    CONF_USER_PIN,
    DEFAULT_BRAND,
    DEFAULT_PLATFORMS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    SETUP_TIMEOUT,
    WRONG_PIN_REASONS,
    LoginType,
)
from .helpers import build_device_info
from .websocketmanager import AuthenticationError, WebSocketManager

_LOGGER = logging.getLogger(__name__)
# Track setup tasks to allow cancellation during removal
_SETUP_TASKS = {}


def _migrate_device_identifier(hass, entry, base_id) -> None:
    """Identify the panel device by MAC instead of by its IP address.

    Keeping the device (rather than letting a new one be created) preserves its
    area, name and automations. IP identifiers are dropped, so that another
    panel later using the same address is not merged into this device.
    """
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    devices = [
        device
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        if any(domain == DOMAIN for domain, _ in device.identifiers)
    ]
    if not devices:
        return

    counts = {
        device.id: len(
            er.async_entries_for_device(entity_registry, device.id, include_disabled_entities=True)
        )
        for device in devices
    }
    panel = next((d for d in devices if (DOMAIN, base_id) in d.identifiers), None)
    if panel is None:
        panel = max(devices, key=lambda d: counts[d.id])

    identifiers = {i for i in panel.identifiers if i[0] != DOMAIN} | {(DOMAIN, base_id)}
    if identifiers != panel.identifiers:
        device_registry.async_update_device(panel.id, new_identifiers=identifiers)

    for device in devices:
        if device.id != panel.id and not counts[device.id]:
            device_registry.async_remove_device(device.id)


def _dismiss_reauth(hass, entry) -> None:
    """Close a PIN request that a successful login made pointless."""
    # A flow that is restarting the entry closes itself
    if hass.data.get(DOMAIN, {}).get(f"reauth_running_{entry.entry_id}"):
        return
    for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        context = flow["context"]
        if context.get("source") == "reauth" and context.get("entry_id") == entry.entry_id:
            hass.config_entries.flow.async_abort(flow["flow_id"])


def _register_device(hass, entry, base_id, ip, use_ssl, port, system_info):
    """Register device in Home Assistant device registry."""
    device_registry = dr.async_get(hass)

    # Prepare device connections (MAC address if available)
    connections = set()
    mac_address = system_info.get("MAC")
    if mac_address:
        connections.add((CONNECTION_NETWORK_MAC, mac_address))

    protocol = "https" if use_ssl else "http"
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, base_id)},
        connections=connections if connections else None,
        manufacturer=system_info.get("BRAND", "Ksenia"),
        model=system_info.get("MODEL", "Lares 4.0"),
        name="Ksenia Lares",
        sw_version=system_info.get("VER_LITE", {}).get("FW", "Unknown"),
        configuration_url=f"{protocol}://{ip}:{port}",
    )


async def _stop_ws_manager(ws_manager) -> None:
    """Release the panel session of a manager that is being discarded."""
    try:
        await ws_manager.stop()
    except Exception as e:
        _LOGGER.debug("Error stopping WebSocket manager: %s", e)


def _cleanup_ws_manager(hass, entry_id) -> None:
    """Remove the ws_manager from hass.data if present."""
    entry_data = hass.data.get(DOMAIN, {}).get(entry_id)
    if entry_data and "ws_manager" in entry_data:
        entry_data.pop("ws_manager", None)


async def _setup_connection(hass, entry, ip, port, pin, use_ssl, brand) -> WebSocketManager:
    """Create and connect a WebSocketManager, seeding hass.data.

    Raises ConfigEntryNotReady on connection failure so HA retries with backoff.
    Raises asyncio.CancelledError if the setup task is cancelled.
    """

    async def _on_prolonged_connection_loss() -> None:
        _LOGGER.error(
            "Runtime reconnect exhausted for %s:%s; scheduling config entry reload",
            ip,
            port,
        )
        hass.config_entries.async_schedule_reload(entry.entry_id)

    ws_manager = WebSocketManager(
        ip,
        pin,
        port,
        _LOGGER,
        max_retries=3,
        on_prolonged_connection_loss=_on_prolonged_connection_loss,
        brand=brand,
        login_type=entry.data.get(CONF_LOGIN_TYPE, LoginType.USER),
        user_pin=entry.data.get(CONF_USER_PIN),
        periodic_read_interval=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
    )
    hass.data.setdefault(DOMAIN, {}).setdefault(entry.entry_id, {})["ws_manager"] = ws_manager
    try:
        connection_method = ws_manager.connectSecure if use_ssl else ws_manager.connect
        _LOGGER.info(f"Starting connection to {ip}:{port}")
        await connection_method()
        _LOGGER.info(
            f"Connection established, waiting for initial data (timeout: {SETUP_TIMEOUT}s)"
        )
        ready = await ws_manager.wait_for_initial_data(timeout=SETUP_TIMEOUT)
        if not ready:
            raise ConnectionError(
                f"Initial data not available after {SETUP_TIMEOUT}s (connection state: {ws_manager.get_connection_state().value})"
            )
        _LOGGER.info("Initial data available, setup continuing")
        return ws_manager
    except asyncio.CancelledError:
        await _stop_ws_manager(ws_manager)
        _cleanup_ws_manager(hass, entry.entry_id)
        raise
    except Exception as e:
        await _stop_ws_manager(ws_manager)
        _cleanup_ws_manager(hass, entry.entry_id)
        if isinstance(e, AuthenticationError) and e.reason in WRONG_PIN_REASONS:
            # Ask for the PIN but keep retrying: panels also refuse good ones at times
            entry.async_start_reauth(hass)
        error_msg = f"Failed to connect to Ksenia Lares at {ip}:{port}: {e}"
        _LOGGER.warning("%s - HA will retry with backoff", error_msg)
        raise ConfigEntryNotReady(error_msg) from e


async def _async_update_listener(hass, entry):
    """Reload the config entry when its options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass, entry):
    """Set up Ksenia Lares integration from a config entry.

    Establishes WebSocket connection, retrieves system information,
    registers the device, and forwards setup to all platforms.

    During normal HA startup, this will keep retrying indefinitely with exponential
    backoff to handle temporary network issues or device unavailability.

    Note: Connection validation during initial setup/reconfiguration is handled by
    the config flow, which uses limited retries for quick user feedback.

    Raises:
        ConfigEntryNotReady: On connection errors (will trigger HA retry with backoff)
    """
    # Track this setup task so it can be cancelled if removal is requested
    current_task = asyncio.current_task()
    if current_task:
        _SETUP_TASKS[entry.entry_id] = current_task

    try:
        # Extract configuration (fallback to legacy capitalized keys for backward compatibility)
        ip = entry.data.get(CONF_HOST) or entry.data.get("Host")
        pin = entry.data.get(CONF_PIN) or entry.data.get("Pin")
        port = entry.data.get(CONF_PORT) or entry.data.get("Port", 443)
        use_ssl = entry.options.get(CONF_SSL, entry.data.get(CONF_SSL, entry.data.get("SSL", True)))
        brand = entry.data.get(CONF_BRAND, DEFAULT_BRAND)

        if not ip or not pin:
            _LOGGER.error("Missing required configuration: host and/or pin not found")
            return False

        ws_manager = await _setup_connection(hass, entry, ip, port, pin, use_ssl, brand)

        # Entries are not unloaded on shutdown: log out so the panel frees the slot
        async def _release_on_shutdown(_event) -> None:
            await _stop_ws_manager(ws_manager)

        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _release_on_shutdown)
        )

        system_info = await ws_manager.getSystemVersion()
        # The entity unique_ids depend on the MAC: never lose it once known
        mac = system_info.get("MAC") or entry.data.get(CONF_MAC)
        if mac and mac != entry.data.get(CONF_MAC):
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_MAC: mac})
        base_id = mac or ip

        device_info = build_device_info(ip, port, use_ssl, system_info, base_id)
        _migrate_device_identifier(hass, entry, base_id)
        _register_device(hass, entry, base_id, ip, use_ssl, port, system_info)
        entry_data = hass.data.setdefault(DOMAIN, {}).setdefault(entry.entry_id, {})
        entry_data["device_info"] = device_info
        entry_data["mac"] = mac
        _dismiss_reauth(hass, entry)
        # Registered after the entry is updated above, which must not reload it
        entry.async_on_unload(entry.add_update_listener(_async_update_listener))

        platforms = entry.data.get(CONF_PLATFORMS, DEFAULT_PLATFORMS)

        _LOGGER.debug("Setting up platforms: %s", platforms)
        await hass.config_entries.async_forward_entry_setups(entry, platforms)

        _SETUP_TASKS.pop(entry.entry_id, None)
        return True
    except asyncio.CancelledError:
        _LOGGER.info("Setup task cancelled for entry %s", entry.title)
        _SETUP_TASKS.pop(entry.entry_id, None)
        _cleanup_ws_manager(hass, entry.entry_id)
        raise
    except ConfigEntryNotReady:
        _SETUP_TASKS.pop(entry.entry_id, None)
        raise
    except Exception as e:
        _LOGGER.error("Error setting up Ksenia Lares integration: %s", e, exc_info=True)
        _SETUP_TASKS.pop(entry.entry_id, None)
        return False


async def async_unload_entry(hass, entry):
    """Unload Ksenia Lares integration.

    Stops the WebSocket connection and unloads all platforms.
    Gracefully handles cases where setup failed during initialization.
    """
    _LOGGER.info("Unloading config entry: %s", entry.title)

    try:
        # Cancel setup task if it's still running
        if entry.entry_id in _SETUP_TASKS:
            task = _SETUP_TASKS.pop(entry.entry_id)
            if not task.done():
                _LOGGER.info("Cancelling setup task during unload for %s", entry.title)
                task.cancel()
                with contextlib.suppress(Exception):
                    await asyncio.sleep(0)  # Allow task to process cancellation

        # Gracefully handle cases where setup failed and ws_manager wasn't created
        entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
        ws_manager = entry_data.get("ws_manager")
        if ws_manager:
            try:
                await ws_manager.stop()
                _LOGGER.info("WebSocket manager stopped successfully")
            except Exception as e:
                _LOGGER.warning("Error stopping WebSocket manager during unload: %s", e)
            finally:
                entry_data.pop("ws_manager", None)

        # Drop the whole per-entry slot once cleaned up
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)

        platforms = entry.data.get(CONF_PLATFORMS, DEFAULT_PLATFORMS)

        # Only unload platforms if any were actually set up
        # If setup failed early, platforms may not have been forwarded
        unload_results = await asyncio.gather(
            *[
                hass.config_entries.async_forward_entry_unload(entry, platform)
                for platform in platforms
            ],
            return_exceptions=True,  # Don't fail if a platform wasn't set up
        )

        # Check if unload was successful (filter out exceptions for platforms that weren't set up)
        unload_ok = all(
            result is True or isinstance(result, Exception) for result in unload_results
        )

        _LOGGER.debug(
            "Integration unload complete: unload_ok=%s, platforms=%s", unload_ok, platforms
        )
        return True  # Always return True to allow deletion

    except Exception as e:
        _LOGGER.exception("Exception in async_unload_entry: %s", e)
        return True  # Return True even on exception to allow deletion
