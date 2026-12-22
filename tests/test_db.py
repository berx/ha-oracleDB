"""Tests for the public database view contract."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from custom_components.oracle_state_exporter.db import (
    _MERGE_SQL,
    test_connection as db_test_connection,
)


def test_merge_targets_the_public_view() -> None:
    """The exporter names only the public view, never its backing table."""
    assert _MERGE_SQL.lstrip().startswith("MERGE INTO HA_STATE_EVENT destination")
    assert "HA_STATE_EVENT_INTERNAL" not in _MERGE_SQL

    source_clause = _MERGE_SQL.split("ON (", maxsplit=1)[0]
    insert_clause = _MERGE_SQL.split("WHEN NOT MATCHED", maxsplit=1)[1]
    assert ":event_id AS event_id FROM dual" in source_clause
    assert ":old_state" not in source_clause
    assert ":new_state" not in source_clause
    assert ":old_state" in insert_clause
    assert ":new_state" in insert_clause


def test_connection_checks_the_public_view() -> None:
    """Setup verifies the stable view interface, not the backing table."""
    cursor = MagicMock()
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.cursor.return_value.__enter__.return_value = cursor
    config = {
        "username": "test_user",
        "password": "test_password",
        "dsn": "example.invalid/service",
        "connection_mode": "tls",
    }

    with patch(
        "custom_components.oracle_state_exporter.db.oracledb.connect",
        return_value=connection,
    ):
        db_test_connection(config)

    cursor.execute.assert_called_once_with(
        "SELECT EVENT_ID FROM HA_STATE_EVENT WHERE 1 = 0"
    )
