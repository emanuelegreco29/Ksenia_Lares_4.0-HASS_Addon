"""Constants for Ksenia Lares integration."""

from enum import StrEnum

# Domain
DOMAIN = "ksenia_lares"

# Configuration keys
CONF_HOST = "host"
CONF_PORT = "port"
CONF_PIN = "pin"
CONF_USER_PIN = "user_pin"
CONF_SSL = "ssl"
CONF_PLATFORMS = "platforms"
CONF_BRAND = "brand"
CONF_ARM_HOME_SCENARIO_ID = "arm_home_scenario_id"
CONF_ARM_NIGHT_SCENARIO_ID = "arm_night_scenario_id"
CONF_LOGIN_TYPE = "login_type"
CONF_ALLOW_BYPASS_ARMING = "allow_bypass_arming"

# Defaults
DEFAULT_PORT = 443
DEFAULT_SSL = True
SETUP_TIMEOUT = 60  # seconds; allow for device startup delays and initial data fetch retries
DEFAULT_SCAN_INTERVAL = 60  # seconds; matches the integration's historical hardcoded behavior
MIN_SCAN_INTERVAL = 10  # seconds; UI floor for non-zero values, 0 (disabled) is always allowed
DEFAULT_PLATFORMS = [
    "light",
    "cover",
    "switch",
    "sensor",
    "binary_sensor",
    "button",
    "alarm_control_panel",
    "climate",
]

# Categories of zones that should be treated as binary sensors (shared by sensor.py and binary_sensor.py)
BINARY_ZONE_CATS = {
    "DOOR",
    "WINDOW",
    "IMOV",
    "EMOV",
    "PMC",
    "SMOKE",
    "SEISM",
    "CMD",
    "GEN",
    "FLOOD",
    "PER",  # generic perimeter contact (windows, shutter cords, ...)
}

# Event fired on the HA bus when an arming attempt fails
EVENT_ARMING_FAILED = f"{DOMAIN}_arming_failed"

# Zone categories treated as physical openings for arming-failure detection
# (subset of BINARY_ZONE_CATS — excludes motion/smoke/command/generic zones)
OPENING_ZONE_CATS = {"DOOR", "WINDOW", "PMC", "PER"}

# Entity types
ENTITY_TYPES = {
    "lights": "Light",
    "covers": "Cover",
    "switches": "Switch",
    "partitions": "Partition",
    "zones": "Zone",
    "powerlines": "Power Line",
    "domus": "Domus Sensor",
    "systems": "System",
}

# Alarm panel state mappings
KSENIA_TO_HA_ALARM_STATE = {
    "disarmed": "disarmed",
    "armed": "armed_away",
    "alarm": "triggered",
    "alarm_memory": "pending",
}

HA_TO_KSENIA_ALARM_STATE = {
    "disarmed": "disarmed",
    "armed_away": "armed",
    "armed_home": "armed",
    "armed_night": "armed",
    "armed_vacation": "armed",
    "armed_custom_bypass": "armed",
}

_ARM_STATE_MAP = {
    "T": "fully_armed",
    "T_IN": "fully_armed_entry_delay",
    "T_OUT": "fully_armed_exit_delay",
    "P": "partially_armed",
    "P_IN": "partially_armed_entry_delay",
    "P_OUT": "partially_armed_exit_delay",
    "D": "disarmed",
}


class ArmState(StrEnum):
    """ARM.S field states from device."""

    DISARMED = "D"
    FULLY_ARMED = "T"
    PARTIALLY_ARMED = "P"
    FULLY_ARMED_EXIT_DELAY = "T_OUT"
    PARTIALLY_ARMED_EXIT_DELAY = "P_OUT"
    FULLY_ARMED_ENTRY_DELAY = "T_IN"
    PARTIALLY_ARMED_ENTRY_DELAY = "P_IN"


class AlarmStatus(StrEnum):
    """AST field states from device (partition alarm status)."""

    NO_ALARM = "OK"
    ONGOING_ALARM = "AL"
    ALARM_MEMORY = "AM"


class PartitionTamperStatus(StrEnum):
    """TST field states from partition (STATUS_PARTITIONS.TST)."""

    NO_TAMPERING = "OK"
    ONGOING_TAMPERING = "TAM"
    TAMPERING_MEMORY = "TM"


class TriggeredStatus(StrEnum):
    """Custom enum for representing alarm triggered status sensor entity states."""

    NOT_TRIGGERED = "not_triggered"
    ONGOING_ALARM = "ongoing_alarm"
    ALARM_MEMORY = "alarm_memory"


class PartitionArmStatus(StrEnum):
    """ARM field states from partition (STATUS_PARTITIONS.ARM), plus ongoing alarm derived from AST."""

    DISARMED = "D"
    IMMEDIATE_ARMING = "IA"
    DELAYED_ARMING = "DA"
    ENTRY_DELAY_ACTIVE = "IT"
    EXIT_DELAY_ACTIVE = "OT"
    ONGOING_ALARM = "AL"


class ZoneBypassState(StrEnum):
    """Zone bypass states from BYP field."""

    NO = "NO"
    AUTO = "AUTO"
    MANUAL_MAIN = "MAN_M"
    MANUAL_TEST = "MAN_T"


class SystemTamperingStatus(StrEnum):
    """System tampering sensor states"""

    OK = "ok"
    RF_JAMMING = "rf_jamming_detected"
    PANEL_TAMPERING = "panel_tampering"
    PERIPHERAL_TAMPERING = "peripheral_tampering"
    ZONE_TAMPERING = "zone_tampering"
    ONGOING_TAMPERING = "ongoing_tampering"
    TAMPERING_MEMORY = "tampering_memory"


class ConnectionStatus(StrEnum):
    """Connection status states"""

    ETHERNET = "ethernet"
    MOBILE = "mobile"
    CLOUD = "cloud"
    OFFLINE = "offline"


class PowerSupplyStatus(StrEnum):
    """Power supply sensor states"""

    OK = "ok"
    LOW_BATTERY = "low_battery"
    LOW_MAIN_POWER = "low_main_power"
    CRITICAL = "critical"


class SystemFaults(StrEnum):
    """System faults sensor states"""

    OK = "ok"
    MINOR_FAULTS = "minor_faults"
    MULTIPLE_FAULTS = "multiple_faults"
    CRITICAL_FAULTS = "critical_faults"


class InfoFlag(StrEnum):
    """INFO field flags indicating system states."""

    BYPASS_ZONE = "BYP_ZONE"
    BYPASS_AUTO = "BYP_AUTO"
    BYPASS_MANUAL_MAIN = "BYP_MAN_M"
    BYPASS_MANUAL_TEST = "BYP_MAN_T"


class ClearCommand(StrEnum):
    """Clear command protocol identifiers sent to the panel."""

    COMMUNICATIONS = "communications"
    ALARM_CYCLES = "cycles_or_memories"
    FAULTS_MEMORY = "faults_memory"


class DeviceBrand(StrEnum):
    """Device brand, used to select TLS settings for the WebSocket connection.

    BTicino panels (e.g. 4200C) are Ksenia Lares boards with different firmware
    that only accepts legacy ciphers (AES128-SHA) at a relaxed OpenSSL security
    level; Ksenia-branded panels use the default TLS settings.
    """

    KSENIA = "ksenia"
    BTICINO = "bticino"


DEFAULT_BRAND = DeviceBrand.KSENIA


class LoginType(StrEnum):
    """How the integration authenticates against the panel."""

    USER = "user"
    SUPERVISOR = "supervisor"


LOGIN_PAYLOAD_TYPES = {LoginType.USER: "USER", LoginType.SUPERVISOR: "IP_SUPERV"}

# MAC address of the panel, remembered to identify it across address changes
CONF_MAC = "mac"
# RESULT_DETAIL values the panel returns for a refused PIN
# Values of a zone's A (alarm) and T (tamper) fields meaning "in progress".
# C is the current cycle; M is only the memory of a past one.
ZONE_ALARM_ACTIVE = ("C", "Y")
ZONE_TAMPER_ACTIVE = ("C", "T")

WRONG_PIN_REASONS = ("LOGIN_KO", "WRONG_PIN")
