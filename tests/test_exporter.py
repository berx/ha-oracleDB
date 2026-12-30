"""Tests for state conversion and entity filtering."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from homeassistant.core import Context, Event, EventOrigin, State

from custom_components.oracle_state_exporter.const import (
    ATTRIBUTE_POLICY_ALL,
    ATTRIBUTE_POLICY_NONE,
    ATTRIBUTE_POLICY_SAFE,
    FAILURE_ENTITY_ID,
)
from custom_components.oracle_state_exporter.exporter import (
    _attributes_for,
    _entity_is_included,
    _is_redundant_attribute_only_change,
    _numeric_state,
    _patterns,
    _synthetic_failure_row,
    _to_record,
)


def test_patterns_include_and_exclude() -> None:
    """Exclusions take precedence and an empty include accepts all entities."""
    include = _patterns("sensor.*\nlight.kitchen")
    exclude = _patterns("sensor.private_*")

    assert _entity_is_included("sensor.temperature", include, exclude)
    assert _entity_is_included("light.kitchen", include, exclude)
    assert not _entity_is_included("sensor.private_alarm", include, exclude)
    assert not _entity_is_included("switch.garage", include, exclude)
    assert _entity_is_included("switch.garage", (), ())


def test_attribute_policies_and_safe_default() -> None:
    """The safe policy keeps measurement metadata and omits personal fields."""
    state = State(
        "sensor.temperature",
        "21.5",
        {
            "unit_of_measurement": "°C",
            "device_class": "temperature",
            "state_class": "measurement",
            "friendly_name": "Private room name",
            "latitude": 48.2,
        },
    )

    safe, safe_truncated = _attributes_for(state, ATTRIBUTE_POLICY_SAFE)
    all_attributes, all_truncated = _attributes_for(state, ATTRIBUTE_POLICY_ALL)
    no_attributes, none_truncated = _attributes_for(state, ATTRIBUTE_POLICY_NONE)

    assert safe == {
        "unit_of_measurement": "°C",
        "device_class": "temperature",
        "state_class": "measurement",
    }
    assert "friendly_name" not in safe
    assert "latitude" not in safe
    assert all_attributes["friendly_name"] == "Private room name"
    assert "latitude" in all_attributes
    assert no_attributes == {}
    assert safe_truncated == all_truncated == none_truncated == 0


def test_state_conversion_uses_utc_and_preserves_state() -> None:
    """Rows retain exact state strings and normalize timestamps to UTC."""
    event_time = datetime(2026, 12, 10, 12, 30, tzinfo=timezone.utc)
    old_state = State("sensor.temperature", "20.0", {})
    new_state = State(
        "sensor.temperature",
        "21.5",
        {"unit_of_measurement": "°C", "friendly_name": "Do not export"},
    )
    event = Event(
        "state_changed",
        {
            "entity_id": "sensor.temperature",
            "old_state": old_state,
            "new_state": new_state,
        },
        EventOrigin.local,
        event_time.timestamp(),
        Context(),
    )

    record = _to_record(event, "sensor.temperature", ATTRIBUTE_POLICY_SAFE)

    assert record.event_time == event_time
    assert record.event_time.tzinfo == timezone.utc
    assert record.old_state == "20.0"
    assert record.new_state == "21.5"
    assert record.numeric_state == Decimal("21.5")
    assert record.attributes == {"unit_of_measurement": "°C"}
    assert record.attributes_truncated == 0


def test_numeric_state_rejects_non_numeric_values() -> None:
    """Non-numeric Home Assistant states remain valid but have no numeric value."""
    assert _numeric_state(State("sensor.count", "0", {})) == Decimal("0")
    assert _numeric_state(State("binary_sensor.door", "on", {})) is None
    assert _numeric_state(State("sensor.huge", "1" * 39, {})) is None
    assert _numeric_state(State("sensor.exp", "1e200", {})) is None


def test_redundant_attribute_only_change_filtering() -> None:
    """Attribute-only updates are skipped under safe/none when exported data is unchanged."""
    old = State(
        "media_player.living_room",
        "playing",
        {"media_position": 10, "unit_of_measurement": "s"},
    )
    new_same_safe = State(
        "media_player.living_room",
        "playing",
        {"media_position": 15, "unit_of_measurement": "s"},
    )
    new_diff_safe = State(
        "media_player.living_room",
        "playing",
        {"media_position": 15, "unit_of_measurement": "ms"},
    )

    assert _is_redundant_attribute_only_change(old, new_same_safe, ATTRIBUTE_POLICY_NONE)
    assert _is_redundant_attribute_only_change(old, new_same_safe, ATTRIBUTE_POLICY_SAFE)
    assert not _is_redundant_attribute_only_change(old, new_diff_safe, ATTRIBUTE_POLICY_SAFE)
    assert not _is_redundant_attribute_only_change(old, new_same_safe, ATTRIBUTE_POLICY_ALL)


def test_synthetic_failure_row_shape() -> None:
    """Synthetic failure rows capture safe metadata without original state/attributes."""
    event_time = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    failed_row = {
        "event_id": "orig-uuid-123",
        "event_time": event_time,
        "entity_id": "sensor.bad",
        "old_state": "secret",
        "new_state": "secret2",
        "attributes": {"private": "value"},
    }
    err_obj = type("OraErr", (), {"code": 12899})()
    row = _synthetic_failure_row(failed_row, ValueError(err_obj))

    assert row["entity_id"] == FAILURE_ENTITY_ID
    assert row["event_time"] == event_time.replace(tzinfo=None)
    assert row["event_time"].tzinfo is None
    assert row["new_state"] == "ORA-12899"
    assert row["old_state"] is None
    assert row["attributes"]["original_event_id"] == "orig-uuid-123"
    assert row["attributes"]["ora_code"] == 12899
    assert "private" not in str(row["attributes"])
