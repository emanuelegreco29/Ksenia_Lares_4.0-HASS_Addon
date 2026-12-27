"""Zone alarm/tamper flags and partial realtime updates.

The panel sends only what changed, and reports zone alarm and tamper as
"C" (in progress), "M" (memory) or "N".
"""

from unittest.mock import MagicMock

import pytest

from custom_components.ksenia_lares.alarm_control_panel import KseniaAlarmControlPanel
from custom_components.ksenia_lares.binary_sensor import _build_zone_attributes
from custom_components.ksenia_lares.sensor import (
    KseniaAlarmTamperStatusSensor,
    KseniaAlarmTriggerStatusSensor,
    KseniaLastAlarmEventSensor,
    KseniaLastTamperedZonesSensor,
)


def _sensor(cls):
    manager = MagicMock()
    manager.ip = "192.168.1.50"
    sensor = cls(manager, base_id="mac")
    sensor.async_write_ha_state = MagicMock()
    sensor._zone_names = {"1": "Door", "2": "Window"}
    return sensor


@pytest.mark.parametrize("value, alarm, tamper", [("C", "On", "Yes"), ("M", "Off", "No"), ("N", "Off", "No")])
def test_zone_flags_as_reported_by_the_panel(value, alarm, tamper):
    attributes = _build_zone_attributes({"A": value, "T": value})

    assert (attributes["Alarm"], attributes["Tamper"]) == (alarm, tamper)


@pytest.mark.asyncio
async def test_alarmed_zone_is_listed_and_survives_other_updates():
    sensor = _sensor(KseniaAlarmTriggerStatusSensor)

    await sensor._handle_zone_update([{"ID": "1", "A": "C"}])
    await sensor._handle_zone_update([{"ID": "2", "STA": "A"}])

    assert sensor.extra_state_attributes["alarmed_zones"] == ["Door"]


@pytest.mark.asyncio
async def test_alarm_stays_while_another_partition_changes():
    sensor = _sensor(KseniaAlarmTriggerStatusSensor)

    await sensor._handle_partition_update([{"ID": "1", "AST": "AL"}])
    await sensor._handle_partition_update([{"ID": "2", "AST": "OK"}])

    assert sensor.native_value == "ongoing_alarm"


@pytest.mark.asyncio
async def test_panel_stays_triggered_while_another_partition_changes():
    manager = MagicMock()
    manager.get_cached_data.return_value = []
    panel = KseniaAlarmControlPanel(manager, {"DISARM": "1"}, base_id="mac")
    panel.async_write_ha_state = MagicMock()
    await panel._handle_system_status_update([{"ID": "1", "ARM": {"S": "T"}}])

    await panel._handle_partition_status_update([{"ID": "1", "ARM": "IA", "AST": "AL"}])
    await panel._handle_partition_status_update([{"ID": "2", "ARM": "IA", "AST": "OK"}])

    assert panel.alarm_state == "triggered"


@pytest.mark.asyncio
async def test_tampered_zone_survives_other_updates_until_it_clears():
    sensor = _sensor(KseniaAlarmTamperStatusSensor)

    await sensor._handle_zone_update([{"ID": "1", "T": "C"}])
    await sensor._handle_zone_update([{"ID": "2", "STA": "A"}])
    assert sensor.native_value == "zone_tampering"

    await sensor._handle_zone_update([{"ID": "1", "T": "N"}])
    assert sensor.native_value == "ok"


@pytest.mark.asyncio
async def test_last_tampered_zones_follow_the_latest_event():
    sensor = _sensor(KseniaLastTamperedZonesSensor)

    await sensor._handle_zone_update([{"ID": "1", "T": "C"}])
    await sensor._handle_zone_update([{"ID": "2", "T": "C"}])
    assert sensor.native_value == "Door, Window"

    await sensor._handle_zone_update([{"ID": "1", "T": "M"}, {"ID": "2", "T": "N"}])
    assert sensor.native_value == "Door, Window"

    await sensor._handle_zone_update([{"ID": "2", "T": "C"}])
    assert sensor.native_value == "Window"


@pytest.mark.asyncio
async def test_last_alarm_follows_the_latest_alarm():
    sensor = _sensor(KseniaLastAlarmEventSensor)
    sensor._partition_labels = {"1": "House", "2": "Garage"}

    await sensor._handle_zone_update([{"ID": "1", "A": "C"}])
    await sensor._handle_partition_update([{"ID": "1", "AST": "AL"}])
    await sensor._handle_partition_update([{"ID": "2", "AST": "OK"}])
    assert "reset_timestamp" not in sensor.extra_state_attributes

    await sensor._handle_partition_update([{"ID": "1", "AST": "AM"}])
    assert "alarm_duration_seconds" in sensor.extra_state_attributes

    await sensor._handle_zone_update([{"ID": "2", "A": "C"}])
    await sensor._handle_partition_update([{"ID": "2", "AST": "AL"}])
    attributes = sensor.extra_state_attributes
    assert sensor.native_value == "Window"
    assert attributes["triggered_partitions"] == ["Garage"]
    assert "reset_timestamp" not in attributes


@pytest.mark.asyncio
async def test_alarm_without_zone_detail_also_starts_over():
    sensor = _sensor(KseniaLastAlarmEventSensor)
    await sensor._handle_zone_update([{"ID": "1", "A": "C"}])
    await sensor._handle_partition_update([{"ID": "1", "AST": "AL"}])
    await sensor._handle_partition_update([{"ID": "1", "AST": "OK"}])

    await sensor._handle_partition_update([{"ID": "2", "AST": "AL"}])

    assert sensor.extra_state_attributes["triggered_zones"] == []
