"""Alarm control panel entity for Ksenia Lares integration.

Single device-level alarm entity managing all partitions via scenarios.
Scenarios are discovered from SCENARIOS configuration using CAT (category) field.
"""

import asyncio
import logging

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
)
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.restore_state import RestoreEntity

from .const import (
    CONF_ALLOW_BYPASS_ARMING,
    CONF_ARM_HOME_SCENARIO_ID,
    CONF_ARM_NIGHT_SCENARIO_ID,
    DOMAIN,
    OPENING_ZONE_CATS,
    WRONG_PIN_REASONS,
    PartitionArmStatus,
)
from .helpers import KseniaEntity, build_unique_id, get_entity_name, merge_by_id

_LOGGER = logging.getLogger(__name__)


def _build_scenario_map(scenarios):
    """Build scenario CAT→ID mapping from scenarios.

    Args:
        scenarios: List of scenario dictionaries from SCENARIOS

    Returns:
        Dictionary mapping CAT values to scenario IDs
        Example: {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
    """
    mapping = {}
    for scenario in scenarios:
        cat = scenario.get("CAT", "").upper()
        scenario_id = scenario.get("ID")
        if cat and scenario_id:
            mapping[cat] = str(scenario_id)
    _LOGGER.debug("Scenario mapping from CAT field: %s", mapping)
    return mapping


def _get_valid_partial_ids(scenarios):
    """Return the set of scenario IDs (as strings) with CAT=PARTIAL."""
    return {
        str(scenario.get("ID"))
        for scenario in scenarios
        if scenario.get("CAT", "").upper() == "PARTIAL"
    }


def _apply_arm_home_override(scenario_map, scenarios, config_entry):
    """Override the PARTIAL (Arm Home) scenario with the user's configured choice.

    Falls back to _build_scenario_map's default (last CAT=PARTIAL scenario) if
    no override is configured, or if a configured scenario ID no longer refers
    to a CAT=PARTIAL scenario on the panel (e.g. it was renamed/removed).
    """
    override_id = config_entry.options.get(CONF_ARM_HOME_SCENARIO_ID)
    if not override_id:
        return

    if str(override_id) in _get_valid_partial_ids(scenarios):
        scenario_map["PARTIAL"] = str(override_id)
    else:
        _LOGGER.warning(
            "Configured Arm Home scenario ID %s is no longer a valid PARTIAL "
            "scenario on the panel; falling back to default",
            override_id,
        )


def _apply_arm_night_scenario(scenario_map, scenarios, config_entry):
    """Enable the optional Arm Night action if a CAT=PARTIAL scenario is configured.

    Unlike Arm Home, there is no default: Arm Night has no fixed Ksenia
    scenario, so ARM_NIGHT stays unavailable (not advertised in
    supported_features) until the installer explicitly picks a scenario for
    it via the integration's options flow.
    """
    night_id = config_entry.options.get(CONF_ARM_NIGHT_SCENARIO_ID)
    if not night_id:
        return

    if str(night_id) in _get_valid_partial_ids(scenarios):
        scenario_map["NIGHT"] = str(night_id)
    else:
        _LOGGER.warning(
            "Configured Arm Night scenario ID %s is no longer a valid PARTIAL "
            "scenario on the panel; Arm Night action will not be available",
            night_id,
        )


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Set up Ksenia Lares alarm control panel entity.

    Creates single device-level alarm control panel entity managing all partitions
    via scenarios. Scenarios are discovered from configuration using CAT field.
    """
    try:
        ws_manager = hass.data[DOMAIN][config_entry.entry_id]["ws_manager"]
        device_info = hass.data[DOMAIN][config_entry.entry_id].get("device_info")
        base_id = hass.data[DOMAIN][config_entry.entry_id].get("mac") or ws_manager.ip

        # Discover scenarios and build CAT-based mapping
        scenarios = await ws_manager.getScenarios()
        scenario_map = _build_scenario_map(scenarios)
        _apply_arm_home_override(scenario_map, scenarios, config_entry)
        _apply_arm_night_scenario(scenario_map, scenarios, config_entry)

        if not scenario_map:
            _LOGGER.error(
                "No scenarios with CAT field found. "
                "Available CAT values should be: DISARM, ARM, PARTIAL"
            )
            return

        # Create single alarm panel entity for entire device
        entity = KseniaAlarmControlPanel(
            ws_manager,
            scenario_map,
            device_info,
            base_id,
            allow_bypass_arming=config_entry.options.get(CONF_ALLOW_BYPASS_ARMING, False),
        )
        async_add_entities([entity])
    except Exception as e:
        _LOGGER.error("Error setting up alarm control panel: %s", e, exc_info=True)


class KseniaAlarmControlPanel(KseniaEntity, AlarmControlPanelEntity, RestoreEntity):
    """Alarm control panel entity for Ksenia Lares device.

    Manages all partitions as a single device entity using scenarios.
    Scenarios are discovered from device configuration using CAT field.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "alarm_control_panel"

    def __init__(
        self, ws_manager, scenario_map, device_info=None, base_id=None, allow_bypass_arming=False
    ):
        """Initialize the alarm control panel.

        Args:
            ws_manager: WebSocketManager instance
            scenario_map: Dictionary mapping scenario CAT→ID
                Example: {"DISARM": "1", "ARM": "2", "PARTIAL": "3"}
            device_info: Device information for grouping entities
            base_id: MAC address or IP for unique_id generation
            allow_bypass_arming: Offer "Arm custom bypass" (excludes open zones)
        """
        self._allow_bypass_arming = allow_bypass_arming
        # Zones this entity bypassed itself: only these are restored on disarm
        self._bypassed_by_us: list[str] = []
        self._restore_task = None
        self.ws_manager = ws_manager
        self._scenarios = scenario_map
        self._device_info = device_info
        self._base_id = base_id or ws_manager.ip
        self._state = None  # Unknown until real data arrives from device
        self._system_status = {}  # Track system status from STATUS_SYSTEM
        self._partitions_status = []  # Track partition status from STATUS_PARTITIONS
        self._attr_changed_by = "Unknown"
        self._ha_action_pending = False  # Track if state change was initiated from HA

    async def async_added_to_hass(self):
        """Subscribe to system and partition status realtime updates."""
        await super().async_added_to_hass()
        _LOGGER.debug("[KseniaACP] Registering listener for 'systems' realtime updates")
        self.ws_manager.register_listener("systems", self._handle_system_status_update)
        _LOGGER.debug("[KseniaACP] Registering listener for 'partitions' realtime updates")
        self.ws_manager.register_listener("partitions", self._handle_partition_status_update)
        self.ws_manager.register_listener("zones", self._handle_zone_status_update)
        _LOGGER.debug("[KseniaACP] Listeners registered successfully")

        if self._allow_bypass_arming:
            last_state = await self.async_get_last_state()
            if last_state is not None:
                self._bypassed_by_us = list(last_state.attributes.get("auto_bypassed_zones", []))

        # Load initial data from cache if available
        try:
            system = self.ws_manager.get_cached_data("STATUS_SYSTEM")
            if system and len(system) > 0:
                self._system_status.update(system[0])
                _LOGGER.debug(f"[KseniaACP] Loaded initial system data from cache: {system[0]}")
            else:
                _LOGGER.debug("[KseniaACP] No STATUS_SYSTEM in cache")
        except Exception as e:
            _LOGGER.debug(f"[KseniaACP] Could not load initial system data: {e}")

        try:
            partitions = self.ws_manager.get_cached_data("STATUS_PARTITIONS")
            if partitions:
                self._partitions_status = partitions
                _LOGGER.debug(f"[KseniaACP] Loaded initial partition data from cache: {partitions}")
        except Exception as e:
            _LOGGER.debug(f"[KseniaACP] Could not load initial partition data: {e}")

        # Compute initial state from cached data
        if self._system_status or self._partitions_status:
            self._compute_state_from_system()
            _LOGGER.debug(f"[KseniaACP] Initial state from cache: {self._state}")

    async def _handle_system_status_update(self, system_list):
        """Handle realtime system status changes.

        Uses ARM field from STATUS_SYSTEM to determine alarm state.

        Args:
            system_list: List of system status dictionaries from WebSocket
        """
        _LOGGER.debug(
            f"[KseniaACP] _handle_system_status_update called with {len(system_list) if system_list else 0} systems"
        )
        if system_list and len(system_list) > 0:
            _LOGGER.debug(f"[KseniaACP] System data: {system_list[0]}")
            old_state = self._state
            self._system_status.update(system_list[0])
            self._compute_state_from_system()
            self._restore_zones_on_disarm(old_state)
            if self._state != old_state and not self._ha_action_pending:
                self._attr_changed_by = "External"
            self._ha_action_pending = False
            _LOGGER.debug(f"[KseniaACP] Computed state: {self._state}")
            self.async_write_ha_state()
        else:
            _LOGGER.debug("[KseniaACP] No system list provided to handler")

    async def _handle_partition_status_update(self, partitions_list):
        """Handle realtime partition status changes.

        Monitors partition alarm status (AST field) for alarm states.
        Partition ARM can be: D, IA, DA, IT, OT (no AL/AM per protocol).

        CRITICAL: Must compute state on partition updates to detect alarm triggers
        immediately through the AST field check in _has_partition_alarm().

        Args:
            partitions_list: List of partition status dictionaries from WebSocket
        """
        _LOGGER.debug(
            f"[KseniaACP] _handle_partition_status_update called with {len(partitions_list) if partitions_list else 0} partitions"
        )
        if partitions_list:
            known = {str(p.get("ID")): p for p in self._partitions_status}
            self._partitions_status = merge_by_id(known, partitions_list)
            _LOGGER.debug(f"[KseniaACP] Partition data: {partitions_list}")
            # CRITICAL: Compute state to detect partition alarms (AST field)
            # This must happen immediately when partition updates arrive, not deferred
            old_state = self._state
            self._compute_state_from_system()
            self._restore_zones_on_disarm(old_state)
            _LOGGER.debug(f"[KseniaACP] Computed state after partition update: {self._state}")
            self.async_write_ha_state()
        else:
            _LOGGER.debug("[KseniaACP] No partition data in update")

    def _compute_state_from_system(self):
        """Compute alarm state from system status.

        Evaluates system ARM state, partition alarms, and zone bypass status
        to determine overall alarm control panel state.

        Uses system status (from STATUS_SYSTEM) plus partition alarm status (AST)
        and zone bypass status to determine overall alarm control panel state.
        """
        # Don't compute until at least one data source has arrived from the device.
        # This prevents publishing a false state before we have real information.
        # Note: partition alarms (AST) are still checked even if system status is
        # absent, so a genuine AL cannot be missed during the startup window.
        if not self._system_status and not self._partitions_status:
            _LOGGER.debug("[KseniaACP] No data yet — skipping state computation")
            return

        arm_state = self._get_arm_state_code()
        has_bypassed_zones = self._has_bypassed_zones()
        partition_alarm_active = self._has_partition_alarm()

        # Determine state based on arm state and conditions
        # IMPORTANT: Check disarmed state FIRST before alarm state
        if arm_state == "D":
            self._state = AlarmControlPanelState.DISARMED
        elif partition_alarm_active:
            self._state = AlarmControlPanelState.TRIGGERED
            _LOGGER.info(
                "ALARM TRIGGERED - Partition alarm detected, alarm control panel state set to TRIGGERED"
            )
        elif self._is_delay_active(arm_state):
            self._state = AlarmControlPanelState.PENDING
        elif has_bypassed_zones and arm_state in ("T", "P"):
            self._state = AlarmControlPanelState.ARMED_CUSTOM_BYPASS
        elif arm_state == "T":
            self._state = AlarmControlPanelState.ARMED_AWAY
        elif arm_state == "P":
            self._state = AlarmControlPanelState.ARMED_HOME
        else:
            # Unrecognized ARM.S code - keep current state rather than
            # defaulting to DISARMED which causes false state flips
            _LOGGER.debug(
                "Unrecognized ARM.S code '%s', keeping current state: %s",
                arm_state,
                self._state,
            )

        arm_data = self._system_status.get("ARM", {})
        _LOGGER.debug(
            "Alarm state computed: %s (ARM.S=%s, ARM.D=%s, partition_alarm=%s, bypassed_zones=%s)",
            self._state,
            arm_state,
            arm_data.get("D", "Unknown") if isinstance(arm_data, dict) else "N/A",
            partition_alarm_active,
            has_bypassed_zones,
        )

    def _get_arm_state_code(self) -> str:
        """Extract ARM.S code from system status.

        Returns:
            ARM state code string, defaults to "D" (disarmed)
        """
        arm_data = self._system_status.get("ARM", {})
        if isinstance(arm_data, dict):
            return arm_data.get("S", "")
        return ""

    def _is_delay_active(self, arm_state: str) -> bool:
        """Check if entry or exit delay is active.

        Args:
            arm_state: ARM.S code from STATUS_SYSTEM

        Returns:
            True if delay is active (entry/exit delay in STATUS_SYSTEM)

        Supported delay states (per protocol specification):
            - T_IN: Fully armed with entry delay active
            - P_IN: Partially armed with entry delay active
            - T_OUT: Fully armed with exit delay active
            - P_OUT: Partially armed with exit delay active
        """
        return arm_state in ("T_IN", "P_IN", "T_OUT", "P_OUT")

    def _has_partition_alarm(self) -> bool:
        """Check if any partition has an ongoing alarm.

        Uses AST (Alarm Status) field to detect alarms:
        - AL: Ongoing alarm → triggers TRIGGERED state
        - AM: Alarm memory (past alarm, now cleared) → surfaced as attribute only,
              does NOT trigger TRIGGERED to avoid false positives on boot/reconnect

        Returns:
            True if any partition reports an active AL alarm via AST field
        """
        for partition in self._partitions_status:
            partition_ast = partition.get("AST", "OK")
            # Only check AST field for alarm states, not ARM field
            # ARM field only contains armed modes (D, IA, DA, IT, OT), never alarm states
            if partition_ast == "AL":
                _LOGGER.debug(
                    f"[KseniaACP] Partition {partition.get('ID')} active alarm detected: AST={partition_ast}"
                )
                return True
        return False

    def _has_partition_alarm_memory(self) -> bool:
        """Check if any partition has alarm memory (past alarm, now cleared).

        AM means the alarm has already been cleared but not yet acknowledged.
        Surfaced as an attribute so users/automations can act on it without
        the panel entering TRIGGERED.

        Returns:
            True if any partition reports AST=AM
        """
        return any(partition.get("AST", "OK") == "AM" for partition in self._partitions_status)

    def _has_bypassed_zones(self) -> bool:
        """Check if any zones are bypassed.

        Checks both INFO field and individual zone bypass status.

        Returns:
            True if any zone is bypassed
        """
        # Check INFO field first
        info_flags = self._system_status.get("INFO", [])
        if "BYP_ZONE" in info_flags:
            return True

        # Check individual zone bypass status
        zones = self.ws_manager.get_cached_data("STATUS_ZONES")
        for zone in zones:
            zone_byp = zone.get("BYP", "NO")
            if zone_byp in ("AUTO", "MAN_M", "MAN_T"):
                return True
        return False

    @property
    def unique_id(self):
        """Return unique ID for the entity."""
        return build_unique_id(self._base_id, "alarm_control_panel")

    @property
    def alarm_state(self):
        """Return the current alarm state."""
        return self._state

    @property
    def code_format(self) -> CodeFormat:
        """Return the code format for PIN entry.

        Ksenia uses 6-digit numeric PIN.
        """
        return CodeFormat.NUMBER

    @property
    def code_arm_required(self) -> bool:
        """Return whether code is required for arm actions.

        Ksenia requires PIN to arm/disarm for security.
        """
        return True

    @property
    def supported_features(self) -> AlarmControlPanelEntityFeature:
        """Return supported features based on configured scenarios.

        ARM_HOME is always present; ARM_AWAY depends on a scenario with the
        corresponding CAT (category) value. ARM_NIGHT is disabled by
        default — it only appears once the installer selects a CAT=PARTIAL
        scenario for it in the integration's options flow.
        """
        features = AlarmControlPanelEntityFeature(0)

        if self._scenarios.get("ARM"):
            features |= AlarmControlPanelEntityFeature.ARM_AWAY

        # Always offered: the panel can report a partial arm with no PARTIAL
        # scenario, and HomeKit ignores states the entity does not advertise.
        features = features | AlarmControlPanelEntityFeature.ARM_HOME

        if self._scenarios.get("NIGHT"):
            features |= AlarmControlPanelEntityFeature.ARM_NIGHT

        if self._allow_bypass_arming and self._scenarios.get("ARM"):
            features |= AlarmControlPanelEntityFeature.ARM_CUSTOM_BYPASS

        return features

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Disarm all partitions.

        Args:
            code: PIN code required to disarm (user-entered, dynamic)

        Raises:
            ValueError: If code is not provided
            Exception: If DISARM scenario not configured or execution fails
        """
        if code is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pin_required_disarm",
            )

        scenario_id = self._scenarios.get("DISARM")
        if not scenario_id:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="scenario_missing",
                translation_placeholders={"cat": "DISARM"},
            )

        try:
            _LOGGER.debug("Disarming all partitions via scenario %s", scenario_id)
            # Pass user-entered PIN to create separate authenticated session
            success = await self.ws_manager.executeScenario_with_login(scenario_id, pin=code)

            if success:
                self._attr_changed_by = "HA Alarm control panel"
                self._ha_action_pending = True
                _LOGGER.info("All partitions disarmed successfully")
            else:
                _LOGGER.error("Failed to disarm partitions")
                detail = self.ws_manager.get_last_command_error_detail()
                if detail in WRONG_PIN_REASONS:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="wrong_pin",
                    )
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="disarm_failed",
                )

        except HomeAssistantError:
            raise
        except Exception as e:
            _LOGGER.error("Error disarming partitions: %s", e)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="disarm_failed",
            ) from e

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Arm all partitions in away mode.

        Args:
            code: PIN code required to arm (user-entered, dynamic)

        Raises:
            ValueError: If code is not provided
            Exception: If ARM scenario not configured or execution fails
        """
        if code is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pin_required_arm",
            )

        scenario_id = self._scenarios.get("ARM")
        if not scenario_id:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="scenario_missing",
                translation_placeholders={"cat": "ARM"},
            )

        try:
            _LOGGER.debug("Arming all partitions in away mode via scenario %s", scenario_id)
            # Pass user-entered PIN to create separate authenticated session
            success = await self.ws_manager.executeScenario_with_login(scenario_id, pin=code)

            if success:
                self._attr_changed_by = "HA Alarm control panel"
                self._ha_action_pending = True
                _LOGGER.info("All partitions armed in away mode")
            else:
                _LOGGER.error("Failed to arm partitions in away mode")
                detail = self.ws_manager.get_last_command_error_detail()
                if detail in WRONG_PIN_REASONS:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="wrong_pin",
                    )
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="arm_away_failed",
                )

        except HomeAssistantError:
            raise
        except Exception as e:
            _LOGGER.error("Error arming partitions in away mode: %s", e)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="arm_away_failed",
            ) from e

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Arm all partitions in home/stay mode.

        Home mode typically uses partial arming where volume protection
        (motion sensors) is disabled while perimeter protection remains active.
        Users can manually bypass zones if needed.

        Args:
            code: PIN code required to arm (user-entered, dynamic)

        Raises:
            ValueError: If code is not provided
            Exception: If PARTIAL scenario not configured or execution fails
        """
        if code is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pin_required_arm",
            )

        scenario_id = self._scenarios.get("PARTIAL")
        if not scenario_id:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="scenario_missing",
                translation_placeholders={"cat": "PARTIAL"},
            )

        try:
            _LOGGER.debug("Arming all partitions in home mode via scenario %s", scenario_id)
            # Pass user-entered PIN to create separate authenticated session
            success = await self.ws_manager.executeScenario_with_login(scenario_id, pin=code)

            if success:
                self._attr_changed_by = "HA Alarm control panel"
                self._ha_action_pending = True
                _LOGGER.info("All partitions armed in home mode")
            else:
                _LOGGER.error("Failed to arm partitions in home mode")
                detail = self.ws_manager.get_last_command_error_detail()
                if detail in WRONG_PIN_REASONS:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="wrong_pin_check",
                    )
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="arm_home_failed",
                )

        except HomeAssistantError:
            raise
        except Exception as e:
            _LOGGER.error("Error arming partitions in home mode: %s", e)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="arm_home_failed",
            ) from e

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Arm all partitions in night mode via the configured Night scenario.

        Unlike Arm Away/Home, Night has no fixed Ksenia CAT — the installer
        selects any CAT=PARTIAL scenario for it via the integration's options
        flow. Disabled (not in supported_features) until one is selected.

        Args:
            code: PIN code required to arm (user-entered, dynamic)

        Raises:
            ValueError: If code is not provided
            Exception: If no Night scenario configured or execution fails
        """
        if code is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pin_required_arm",
            )

        scenario_id = self._scenarios.get("NIGHT")
        if not scenario_id:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="arm_night_not_configured",
            )

        try:
            _LOGGER.debug("Arming all partitions in night mode via scenario %s", scenario_id)
            # Pass user-entered PIN to create separate authenticated session
            success = await self.ws_manager.executeScenario_with_login(scenario_id, pin=code)

            if success:
                self._attr_changed_by = "HA Alarm control panel"
                self._ha_action_pending = True
                _LOGGER.info("All partitions armed in night mode")
            else:
                _LOGGER.error("Failed to arm partitions in night mode")
                detail = self.ws_manager.get_last_command_error_detail()
                if detail in WRONG_PIN_REASONS:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="wrong_pin_check",
                    )
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="arm_night_failed",
                )

        except HomeAssistantError:
            raise
        except Exception as e:
            _LOGGER.error("Error arming partitions in night mode: %s", e)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="arm_night_failed",
            ) from e

    async def async_alarm_arm_custom_bypass(self, code: str | None = None) -> None:
        """Exclude the currently open doors and windows, then arm away.

        Only available when enabled in the integration options. The excluded
        zones are restored automatically once the system is disarmed.

        Args:
            code: PIN code required to bypass and arm (user-entered, dynamic)
        """
        if code is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pin_required_arm",
            )
        scenario_id = self._scenarios.get("ARM")
        if not self._allow_bypass_arming or not scenario_id:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="bypass_arming_disabled",
            )

        zone_ids = [str(zone.get("ID")) for zone in self._open_zones()]
        if not await self.ws_manager.arm_with_bypass(scenario_id, code, zone_ids):
            detail = self.ws_manager.get_last_command_error_detail()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=(
                    "wrong_pin_check" if detail in WRONG_PIN_REASONS else "arm_bypass_failed"
                ),
            )
        self._bypassed_by_us = sorted(set(self._bypassed_by_us) | set(zone_ids))
        self._attr_changed_by = "HA Alarm control panel"
        self._ha_action_pending = True
        self.async_write_ha_state()

    async def _handle_zone_status_update(self, _zones_list) -> None:
        """Keep the open_zones attribute current when a zone changes."""
        self.async_write_ha_state()

    def _open_zones(self) -> list:
        """Return open, bypassable and not yet bypassed door/window zones."""
        status = {str(z.get("ID")): z for z in self.ws_manager.get_cached_data("STATUS_ZONES")}
        zones = [
            {**zone, **status.get(str(zone.get("ID")), {})}
            for zone in self.ws_manager.get_cached_data("ZONES")
        ]
        return [
            zone
            for zone in zones
            if (zone.get("CAT") or "").upper() in OPENING_ZONE_CATS
            and zone.get("STA") == "A"
            and zone.get("BYP", "NO") == "NO"
            and zone.get("BYP_EN") != "F"
        ]

    def _restore_zones_on_disarm(self, old_state) -> None:
        """Re-include the zones we bypassed, once an armed system gets disarmed."""
        if (
            not self._bypassed_by_us
            or old_state in (None, AlarmControlPanelState.DISARMED)
            or self._state != AlarmControlPanelState.DISARMED
        ):
            return
        # Run apart: the reply is delivered by the listener that is calling us
        self._restore_task = asyncio.create_task(self._restore_zones())

    async def _restore_zones(self) -> None:
        for zone_id in list(self._bypassed_by_us):
            if await self.ws_manager.bypass_zone(zone_id, "NO"):
                self._bypassed_by_us.remove(zone_id)
            else:
                _LOGGER.error("Could not restore bypassed zone %s", zone_id)
        self.async_write_ha_state()

    @property
    def icon(self):
        """Return icon based on alarm state."""
        icon_map = {
            AlarmControlPanelState.DISARMED: "mdi:shield-off",
            AlarmControlPanelState.ARMED_AWAY: "mdi:shield-check",
            AlarmControlPanelState.ARMED_HOME: "mdi:shield-home",
            AlarmControlPanelState.ARMED_NIGHT: "mdi:shield-moon",
            AlarmControlPanelState.ARMED_VACATION: "mdi:shield-star",
            AlarmControlPanelState.ARMED_CUSTOM_BYPASS: "mdi:shield-half",
            AlarmControlPanelState.TRIGGERED: "mdi:alarm-light",
            AlarmControlPanelState.PENDING: "mdi:alarm-light-outline",
        }
        if self._state is None:
            return "mdi:shield"
        return icon_map.get(self._state, "mdi:shield")

    def _get_bypassed_zones(self) -> list:
        """Return a list of human-readable bypassed zone strings."""
        result = []
        try:
            for zone in self.ws_manager.get_cached_data("STATUS_ZONES"):
                zone_byp = zone.get("BYP", "NO")
                if zone_byp != "NO":
                    zone_id = zone.get("ID", "Unknown")
                    zone_label = zone.get("LBL", "") or zone.get("DES", f"Zone {zone_id}")
                    bypass_type = "Manual" if zone_byp in ("MAN_M", "MAN_T") else "Auto"
                    result.append(f"{zone_label} ({bypass_type})")
        except Exception as e:
            _LOGGER.debug(f"Error loading bypassed zones for attributes: {e}")
        return result

    def _get_partition_status(self) -> dict:
        """Return a dict mapping partition_<id> to a readable ARM state string."""
        result = {}
        for part in self._partitions_status:
            part_id = part.get("ID", "Unknown")
            part_arm = part.get("ARM", "Unknown")
            result[f"partition_{part_id}"] = next(
                (s.name for s in PartitionArmStatus if s == part_arm), part_arm
            )
        return result

    @property
    def extra_state_attributes(self):
        """Return additional state attributes from system status.

        Attributes show user-friendly information:
        - device_status: Device's own description (e.g., "Partially Armed with Exit Delay Active")
        - alarm_condition: Current alarm condition (No Alarm, Ongoing Alarm, Alarm Memory)
        - bypassed_zones: List of zones that are manually bypassed with type
        - partition_status: Status of each partition
        """
        arm_data = self._system_status.get("ARM", {})
        device_description = (
            arm_data.get("D", "Unknown") if isinstance(arm_data, dict) else "Unknown"
        )
        bypassed_zones = self._get_bypassed_zones()
        return {
            "open_zones": [get_entity_name(z, z.get("ID")) for z in self._open_zones()],
            "auto_bypassed_zones": list(self._bypassed_by_us),
            "device_status": device_description,
            "alarm_condition": ("Ongoing Alarm" if self._has_partition_alarm() else "No Alarm"),
            "alarm_memory": self._has_partition_alarm_memory(),
            "bypassed_zones": bypassed_zones if bypassed_zones else "None",
            "partition_status": self._get_partition_status(),
            "scenarios_available": list(self._scenarios.keys()),
            "connection_state": (
                self.ws_manager.get_connection_state().name
                if self.ws_manager.get_connection_state()
                else "unknown"
            ),
        }
