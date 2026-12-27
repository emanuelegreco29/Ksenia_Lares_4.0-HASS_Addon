"""Configuration flow for Ksenia Lares integration."""

import ipaddress
import logging
from typing import Any

import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_ALLOW_BYPASS_ARMING,
    CONF_ARM_HOME_SCENARIO_ID,
    CONF_ARM_NIGHT_SCENARIO_ID,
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
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SSL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    WRONG_PIN_REASONS,
    DeviceBrand,
    LoginType,
)
from .websocketmanager import AuthenticationError, WebSocketManager

_LOGGER = logging.getLogger(__name__)

_BRAND_OPTIONS = [brand.value for brand in DeviceBrand]
_LOGIN_TYPE_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[login_type.value for login_type in LoginType],
        mode=SelectSelectorMode.DROPDOWN,
        translation_key="login_type",
    )
)


def _schema(fields: dict) -> Any:
    """Build a form schema.

    Recent Home Assistant releases annotate form schemas with ``probatio`` types
    while older ones use ``voluptuous``, so the result is left untyped.
    """
    return vol.Schema(fields)


# Validation schema
_CONFIG_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PIN): str,
        vol.Required(CONF_LOGIN_TYPE, default=LoginType.USER.value): vol.In(
            [login_type.value for login_type in LoginType]
        ),
        vol.Optional(CONF_USER_PIN): str,
        vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
        vol.Required(CONF_SSL, default=DEFAULT_SSL): bool,
        vol.Required(CONF_BRAND, default=DEFAULT_BRAND): vol.In(_BRAND_OPTIONS),
        vol.Required(CONF_PLATFORMS, default=DEFAULT_PLATFORMS): cv.multi_select(DEFAULT_PLATFORMS),
    }
)


# Keys written by the first releases of the integration
_LEGACY_KEYS = {
    "Host": CONF_HOST,
    "Pin": CONF_PIN,
    "Port": CONF_PORT,
    "SSL": CONF_SSL,
    "Platforms": CONF_PLATFORMS,
}


def _current_settings(entry) -> dict:
    """Settings of an entry as the running integration reads them."""
    data = {_LEGACY_KEYS.get(key, key): value for key, value in entry.data.items()}
    if CONF_SSL in entry.options:
        data[CONF_SSL] = entry.options[CONF_SSL]
    return data


class KseniaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Ksenia Lares configuration flow."""

    VERSION = 1

    # RESULT_DETAIL of the last refused login, shown in the form
    _refusal_reason: str = ""
    # Confirmation step to show before saving settings that only partly work
    _warning: str | None = None
    _pending_data: dict
    _pending_entry: config_entries.ConfigEntry | None = None

    async def _test_connection(self, user_input: dict) -> dict:
        """Attempt a test connection with user_input credentials.

        Returns an error dict (suitable for the form's ``errors`` parameter) or
        an empty dict on success.
        """
        ws_manager = None
        self._warning = None
        try:
            ws_manager = WebSocketManager(
                user_input[CONF_HOST],
                user_input[CONF_PIN],
                user_input.get(CONF_PORT, DEFAULT_PORT),
                _LOGGER,
                max_retries=1,
                brand=user_input.get(CONF_BRAND, DEFAULT_BRAND),
                login_type=user_input.get(CONF_LOGIN_TYPE, LoginType.USER),
            )
            if user_input.get(CONF_SSL, DEFAULT_SSL):
                await ws_manager.connectSecure()
            else:
                await ws_manager.connect()
            if user_input.get(CONF_LOGIN_TYPE) == LoginType.SUPERVISOR:
                user_pin = user_input.get(CONF_USER_PIN)
                if not user_pin:
                    self._warning = "confirm_no_user_pin"
                elif reason := await ws_manager.check_user_pin(user_pin):
                    if reason in WRONG_PIN_REASONS:
                        return {CONF_USER_PIN: "invalid_pin"}
                    self._refusal_reason = reason
                    self._warning = "confirm_unverified_user_pin"
            return {}
        except AuthenticationError as e:
            _LOGGER.error(f"Authentication failed: {e}")
            self._refusal_reason = e.reason or ""
            if e.reason == "MAX_NUMBER_OF_LOGIN":
                return {"base": "max_sessions"}
            if e.reason is None or e.reason in WRONG_PIN_REASONS:
                # Name the login type: the panel refuses a PIN sent with the wrong one
                login_type = LoginType(user_input.get(CONF_LOGIN_TYPE, LoginType.USER))
                return {CONF_PIN: f"invalid_pin_{login_type.value}"}
            return {"base": "login_refused"}
        except Exception as e:
            _LOGGER.error(f"Connection test failed: {e}")
            return {"base": "cannot_connect"}
        finally:
            if ws_manager:
                await ws_manager.stop()

    def _input_errors(self, user_input: dict) -> dict:
        """Errors that can be found without contacting the panel."""
        if not self._validate_host(user_input.get(CONF_HOST)):
            return {CONF_HOST: "invalid_host"}
        if (
            user_input.get(CONF_USER_PIN)
            and user_input.get(CONF_LOGIN_TYPE, LoginType.USER) != LoginType.SUPERVISOR
        ):
            return {CONF_USER_PIN: "user_pin_unused"}
        return {}

    async def _save(self, data: dict, entry: config_entries.ConfigEntry | None):
        """Create the entry, or update and reload the one being reconfigured."""
        if entry is None:
            return self.async_create_entry(title=f"Ksenia @ {data[CONF_HOST]}", data=data)
        if mac := entry.data.get(CONF_MAC):
            data = {CONF_MAC: mac, **data}
        self.hass.config_entries.async_update_entry(entry, data=data)
        await self.hass.config_entries.async_reload(entry.entry_id)
        reauth = self.context.get("source") == "reauth"
        return self.async_abort(reason="reauth_successful" if reauth else "reconfigure_successful")

    async def _test_and_save(self, data: dict, entry: config_entries.ConfigEntry):
        """Test new settings of a configured panel and save them if they work.

        Returns (result, errors): a flow result, or the errors to show in the form.
        """
        # The panel refuses a second supervisor session: release ours first
        await self.hass.config_entries.async_unload(entry.entry_id)
        errors = await self._test_connection(data)
        if not errors and not self._warning:
            return await self._save(data, entry), {}
        # Keep the integration running while the form is open
        if not entry.disabled_by:
            await self.hass.config_entries.async_setup(entry.entry_id)
        if not errors and self._warning:
            self._pending_data, self._pending_entry = data, entry
            return await self._confirm(self._warning, None), {}
        return None, errors

    async def _confirm(self, step_id: str, user_input):
        """Show a warning and save the pending settings once it is accepted."""
        if user_input is not None:
            return await self._save(self._pending_data, self._pending_entry)
        return self.async_show_form(
            step_id=step_id,
            data_schema=_schema({}),
            description_placeholders={"reason": self._refusal_reason},
        )

    async def async_step_confirm_no_user_pin(self, user_input=None):
        """Supervisor login saved without a user PIN."""
        return await self._confirm("confirm_no_user_pin", user_input)

    async def async_step_confirm_unverified_user_pin(self, user_input=None):
        """The panel did not let the user PIN be checked."""
        return await self._confirm("confirm_unverified_user_pin", user_input)

    async def async_step_user(self, user_input=None):
        """Handle initial configuration by user."""
        errors = {}

        if user_input is not None:
            errors = self._input_errors(user_input) or await self._test_connection(user_input)
            if not errors:
                if self._warning:
                    self._pending_data, self._pending_entry = user_input, None
                    return await self._confirm(self._warning, None)
                return await self._save(user_input, None)

        # Preserve user input in form fields on error
        schema_data = {
            vol.Required(
                CONF_HOST,
                default=user_input.get(CONF_HOST) if user_input else "",
            ): str,
            vol.Required(
                CONF_PIN,
                default=user_input.get(CONF_PIN) if user_input else "",
            ): str,
            vol.Required(
                CONF_LOGIN_TYPE,
                default=user_input.get(CONF_LOGIN_TYPE) if user_input else LoginType.USER.value,
            ): _LOGIN_TYPE_SELECTOR,
            vol.Optional(
                CONF_USER_PIN,
                description={"suggested_value": (user_input or {}).get(CONF_USER_PIN)},
            ): str,
            vol.Optional(
                CONF_PORT,
                default=user_input.get(CONF_PORT) if user_input else DEFAULT_PORT,
            ): int,
            vol.Required(
                CONF_SSL,
                default=user_input.get(CONF_SSL) if user_input else DEFAULT_SSL,
            ): bool,
            vol.Required(
                CONF_BRAND,
                default=user_input.get(CONF_BRAND) if user_input else DEFAULT_BRAND,
            ): SelectSelector(
                SelectSelectorConfig(
                    options=_BRAND_OPTIONS,
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="brand",
                )
            ),
            vol.Required(
                CONF_PLATFORMS,
                default=user_input.get(CONF_PLATFORMS) if user_input else DEFAULT_PLATFORMS,
            ): SelectSelector(
                SelectSelectorConfig(
                    options=DEFAULT_PLATFORMS,
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="platforms",
                )
            ),
        }

        return self.async_show_form(
            step_id="user",
            data_schema=_schema(schema_data),
            errors=errors,
            description_placeholders={"reason": self._refusal_reason},
            last_step=False,
        )

    async def async_step_reauth(self, entry_data):  # noqa: ARG002
        """The panel refused the stored PIN."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Ask for the new PIN, keeping every other setting."""
        entry = self.hass.config_entries.async_get_entry(self.context.get("entry_id", ""))
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        current = _current_settings(entry)
        errors = {}

        if user_input is not None:
            data = {**current, **user_input}
            errors = self._input_errors(data)
            if not errors:
                running = f"reauth_running_{entry.entry_id}"
                self.hass.data.setdefault(DOMAIN, {})[running] = True
                try:
                    result, errors = await self._test_and_save(data, entry)
                finally:
                    self.hass.data[DOMAIN].pop(running, None)
                if result:
                    return result

        fields: dict = {vol.Required(CONF_PIN): str}
        if current.get(CONF_LOGIN_TYPE) == LoginType.SUPERVISOR:
            fields[
                vol.Optional(
                    CONF_USER_PIN, description={"suggested_value": current.get(CONF_USER_PIN)}
                )
            ] = str
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_schema(fields),
            errors=errors,
            description_placeholders={
                "host": str(current.get(CONF_HOST)),
                "reason": self._refusal_reason,
            },
        )

    async def async_step_reconfigure(self, user_input=None):
        """Handle reconfiguration of existing entry."""
        config_entry = self.hass.config_entries.async_get_entry(self.context.get("entry_id", ""))
        if config_entry is None:
            return self.async_abort(reason="entry_not_found")
        errors = {}

        if user_input is not None:
            errors = self._input_errors(user_input)
            if not errors:
                result, errors = await self._test_and_save(user_input, config_entry)
                if result:
                    return result

        # After an error keep what was submitted, otherwise show the stored settings
        values = user_input if user_input is not None else config_entry.data

        # Prepare schema with current values (with fallback to old capitalized keys for backward compatibility)
        schema_data = {
            vol.Required(CONF_HOST, default=values.get(CONF_HOST) or values.get("Host")): str,
            vol.Required(CONF_PIN, default=values.get(CONF_PIN) or values.get("Pin")): str,
            vol.Required(
                CONF_LOGIN_TYPE,
                default=values.get(CONF_LOGIN_TYPE, LoginType.USER.value),
            ): _LOGIN_TYPE_SELECTOR,
            vol.Optional(
                CONF_USER_PIN,
                description={"suggested_value": values.get(CONF_USER_PIN)},
            ): str,
            vol.Optional(
                CONF_PORT,
                default=values.get(CONF_PORT) or values.get("Port", DEFAULT_PORT),
            ): int,
            vol.Required(
                CONF_SSL,
                default=(
                    values.get(CONF_SSL)
                    if values.get(CONF_SSL) is not None
                    else values.get("SSL", DEFAULT_SSL)
                ),
            ): bool,
            vol.Required(
                CONF_BRAND,
                default=values.get(CONF_BRAND, DEFAULT_BRAND),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=_BRAND_OPTIONS,
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="brand",
                )
            ),
            vol.Required(
                CONF_PLATFORMS,
                default=values.get(CONF_PLATFORMS) or values.get("Platforms", DEFAULT_PLATFORMS),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=DEFAULT_PLATFORMS,
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="platforms",
                )
            ),
        }

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_schema(schema_data),
            errors=errors,
            description_placeholders={"reason": self._refusal_reason},
        )

    @staticmethod
    def _validate_host(host):
        """Validate that host is a valid IP address."""
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return False

    @staticmethod
    def async_get_options_flow(config_entry):  # noqa: ARG004
        """Get the options flow for this handler."""
        return KseniaOptionsFlowHandler()


class KseniaOptionsFlowHandler(config_entries.OptionsFlow):
    """Ksenia Lares options flow.

    Lets the installer choose which CAT=PARTIAL scenario the Arm Home and
    (optional) Arm Night actions execute, for panels that expose more than
    one PARTIAL scenario (e.g. "Arm Home" and a custom "Arm Motion" scenario).
    Also lets them configure (or disable) the periodic state-polling interval.
    """

    async def async_step_init(self, user_input=None):
        """Manage integration options."""
        errors = {}
        if user_input is not None:
            interval = user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            if 0 < interval < MIN_SCAN_INTERVAL:
                errors[CONF_SCAN_INTERVAL] = "scan_interval_too_low"
            else:
                return self.async_create_entry(title="", data=user_input)

        entry_data = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id, {})
        ws_manager = entry_data.get("ws_manager")
        if ws_manager is None:
            return self.async_abort(reason="not_connected")

        scenarios = await ws_manager.getScenarios()
        partial_scenarios = [s for s in scenarios if s.get("CAT", "").upper() == "PARTIAL"]
        if not partial_scenarios:
            return self.async_abort(reason="no_partial_scenarios")

        # Matches _build_scenario_map's current last-CAT-wins behavior, so the
        # preselected default reflects what Arm Home actually does today.
        default_home_id = str(partial_scenarios[-1].get("ID"))

        partial_options: list[SelectOptionDict] = [
            SelectOptionDict(
                value=str(scenario.get("ID")),
                label=f"{scenario.get('DES', scenario.get('ID'))} (ID {scenario.get('ID')})",
            )
            for scenario in partial_scenarios
        ]

        schema: Any = vol.Schema(
            {
                vol.Optional(CONF_ARM_HOME_SCENARIO_ID): SelectSelector(
                    SelectSelectorConfig(
                        options=partial_options,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                # No default: Arm Night stays disabled until explicitly configured.
                vol.Optional(CONF_ARM_NIGHT_SCENARIO_ID): SelectSelector(
                    SelectSelectorConfig(
                        options=partial_options,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                # 0 disables polling entirely; 1-9 rejected server-side (see errors above).
                vol.Optional(CONF_SCAN_INTERVAL): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=3600,
                        step=1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="s",
                    )
                ),
                vol.Optional(CONF_ALLOW_BYPASS_ARMING): BooleanSelector(),
            }
        )

        suggested_values = {
            CONF_ARM_HOME_SCENARIO_ID: self.config_entry.options.get(
                CONF_ARM_HOME_SCENARIO_ID, default_home_id
            ),
            CONF_SCAN_INTERVAL: self.config_entry.options.get(
                CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
            ),
        }
        suggested_values[CONF_ALLOW_BYPASS_ARMING] = self.config_entry.options.get(
            CONF_ALLOW_BYPASS_ARMING, False
        )
        if CONF_ARM_NIGHT_SCENARIO_ID in self.config_entry.options:
            suggested_values[CONF_ARM_NIGHT_SCENARIO_ID] = self.config_entry.options[
                CONF_ARM_NIGHT_SCENARIO_ID
            ]
        schema = self.add_suggested_values_to_schema(schema, suggested_values)

        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
