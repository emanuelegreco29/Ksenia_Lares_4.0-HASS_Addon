# Ksenia Lares 4.0 for Home Assistant

[![Release](https://img.shields.io/github/v/release/emanuelegreco29/Ksenia_Lares_4.0-HASS_Addon)](https://github.com/emanuelegreco29/Ksenia_Lares_4.0-HASS_Addon/releases/latest)
[![CI](https://github.com/emanuelegreco29/Ksenia_Lares_4.0-HASS_Addon/actions/workflows/ci.yml/badge.svg)](https://github.com/emanuelegreco29/Ksenia_Lares_4.0-HASS_Addon/actions/workflows/ci.yml)
[![HACS](https://img.shields.io/badge/HACS-default-41BDF5)](https://hacs.xyz)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Control your [Ksenia Lares 4.0](https://www.kseniasecurity.com/en/insights/control-panel-ksenia-lares-4-0-the-most-complete-iot-platform-for-home-automation.html) panel (also sold as BTicino) from Home Assistant. Local connection, updates pushed by the panel in real time.

> Unofficial integration, not affiliated with or endorsed by Ksenia Security S.p.A.

![Dashboard with alarm panel, zones, lights, blinds and thermostat](Documentation/images/dashboard.png)

## What you get

| Panel | Home Assistant |
|:--|:--|
| Partitions and scenarios | Alarm control panel (away, home, night, custom bypass), buttons, active scenario sensor |
| Zones: doors, windows, motion, smoke, flood, sirens | Binary sensors, with a bypass switch per zone |
| Lights and outputs | Lights and switches |
| Roller blinds, shutters, garage doors | Covers |
| Thermostats | Climate |
| Power lines, temperature, humidity, light | Sensors, including energy |
| Faults, tampering, power supply, connection, event log | Diagnostic sensors |
| Firmware updates | Update notice sensor |

## Install

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=emanuelegreco29&repository=Ksenia_Lares_4.0-HASS_Addon&category=integration)

1. In HACS search for **Ksenia Lares 4.0** and download it.
2. Restart Home Assistant.
3. Add the integration:

[![Add integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=ksenia_lares)

## Configure

| Field | Value |
|:--|:--|
| Host | Local IP address of the panel |
| PIN | A panel PIN. Prefer a dedicated user **without admin rights** |
| Login type | **User** for a normal PIN. **Supervisor** if your panel requires it |
| User PIN | Supervisor login only: needed for commands and for the event log |
| SSL | Leave on. Turn it off only if the connection fails with it |
| Platforms | What to create in Home Assistant |

The supervisor PIN is the last 6 characters of the MAC address registered on the panel. The panel accepts a single supervisor connection.

Everything can be changed later with **Reconfigure**.

<p align="center">
  <img src="Documentation/images/setup.png" alt="Configuration form" width="420">
</p>

![The integration page](Documentation/images/integration.png)

## Options

- **Arm Home / Arm Night**: choose which partial scenario each one runs.
- **Arm custom bypass** (off by default): bypasses open doors and windows, arms, and restores only those zones when you disarm.
- **Polling interval**: a periodic refresh on top of the real-time updates, `0` to disable it.

## Automations

The *active scenario* sensor names the scenario that armed the system, to tell apart two scenarios that both arm it fully. It is read from the panel's event log (supervisor logins need the user PIN) and is unknown while disarmed, or when the system was armed without a scenario.

When the panel refuses to arm, the integration fires `ksenia_lares_arming_failed` with the open zones, and the partition's *arming failed* sensor records them.

```yaml
triggers:
  - trigger: event
    event_type: ksenia_lares_arming_failed
actions:
  - action: notify.notify
    data:
      message: "The alarm did not arm: check doors and windows"
```

## Something wrong?

[Open an issue](https://github.com/emanuelegreco29/Ksenia_Lares_4.0-HASS_Addon/issues/new/choose) and attach:

- **Diagnostics**: Settings → Devices & services → Ksenia Lares 4.0 → ⋮ → Download diagnostics. PIN, MAC and serial numbers are removed.
- **Debug log**, if the problem is something happening live: enable debug logging from the same menu, reproduce, disable it.

Pull requests are welcome. `simulator/server.py` emulates a panel, so you can work without one.

## Credits

[@MichaelPihlblad](https://github.com/MichaelPihlblad) and all contributors, [@gvisconti1983](https://github.com/gvisconti1983) for the CRC functions, [@realnot16](https://github.com/realnot16) for the original WebSocket library.

If the integration is useful to you, you can [buy me a coffee](https://www.buymeacoffee.com/lelegreco29).
