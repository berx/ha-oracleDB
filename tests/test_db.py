"""Tests for the public database view contract."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from custom_components.oracle_state_exporter.db import (
    _MERGE_SQL,
    OracleWriter,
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


def test_oracle_writer_reuses_healthy_connection() -> None:
    """OracleWriter keeps one connection open across batches while healthy."""
    cursor = MagicMock()
    connection = MagicMock()
    connection.is_healthy.return_value = True
    connection.cursor.return_value.__enter__.return_value = cursor
    config = {
        "username": "test_user",
        "password": "test_password",
        "dsn": "example.invalid/service",
        "connection_mode": "tls",
    }
    writer = OracleWriter()

    with patch(
        "custom_components.oracle_state_exporter.db.oracledb.connect",
        return_value=connection,
    ) as connect_mock:
        writer.write_batch(config, [{"event_id": "1"}])
        writer.write_batch(config, [{"event_id": "2"}])
        writer.close()

    assert connect_mock.call_count == 1
    assert cursor.executemany.call_count == 2
    assert connection.commit.call_count == 2
    connection.close.assert_called_once()


def test_oracle_writer_reconnects_when_unhealthy() -> None:
    """OracleWriter replaces an unhealthy connection before writing."""
    conn1 = MagicMock()
    conn1.is_healthy.return_value = False
    conn2 = MagicMock()
    conn2.is_healthy.return_value = True
    config = {
        "username": "test_user",
        "password": "test_password",
        "dsn": "example.invalid/service",
        "connection_mode": "tls",
    }
    writer = OracleWriter()

    with patch(
        "custom_components.oracle_state_exporter.db.oracledb.connect",
        side_effect=[conn1, conn2],
    ) as connect_mock:
        writer.write_batch(config, [{"event_id": "1"}])
        writer.write_batch(config, [{"event_id": "2"}])
        writer.close()

    assert connect_mock.call_count == 2
    conn1.close.assert_called_once()
    conn2.close.assert_called_once()
