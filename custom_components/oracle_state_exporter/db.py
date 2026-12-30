"""Synchronous Oracle operations, always called from Home Assistant's executor."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import time
from typing import Any

import oracledb

from .const import (
    CALL_TIMEOUT_MS,
    CONF_CONNECTION_MODE,
    CONF_DSN,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_WALLET_LOCATION,
    CONF_WALLET_PASSWORD,
    CONNECT_TIMEOUT_SECONDS,
    CONNECTION_MAX_AGE_SECONDS,
    EVENT_VIEW,
    MODE_MTLS,
    RECONNECT_ORACLE_CODES,
)

_MERGE_SQL = f"""
MERGE INTO {EVENT_VIEW} destination
USING (
    SELECT :event_id AS event_id FROM dual
) source
ON (destination.event_id = source.event_id)
WHEN NOT MATCHED THEN INSERT (
    event_id,
    event_time,
    entity_id,
    old_state,
    new_state,
    numeric_state,
    attributes,
    attributes_truncated
) VALUES (
    source.event_id,
    :event_time,
    :entity_id,
    :old_state,
    :new_state,
    :numeric_state,
    :attributes,
    :attributes_truncated
)
"""


def _connect_kwargs(config: Mapping[str, Any]) -> dict[str, Any]:
    """Build driver arguments without putting credentials in a DSN."""
    kwargs: dict[str, Any] = {
        "user": config[CONF_USERNAME],
        "password": config[CONF_PASSWORD],
        "dsn": config[CONF_DSN],
        "tcp_connect_timeout": CONNECT_TIMEOUT_SECONDS,
    }

    if config[CONF_CONNECTION_MODE] == MODE_MTLS:
        wallet_location = config[CONF_WALLET_LOCATION]
        kwargs["config_dir"] = wallet_location
        kwargs["wallet_location"] = wallet_location
        wallet_password = config.get(CONF_WALLET_PASSWORD)
        if wallet_password:
            kwargs["wallet_password"] = wallet_password

    return kwargs


def _set_input_sizes(cursor: oracledb.Cursor) -> None:
    """Bind types explicitly to match the HA_STATE_EVENT view contract."""
    cursor.setinputsizes(
        event_id=oracledb.DB_TYPE_VARCHAR,
        event_time=oracledb.DB_TYPE_TIMESTAMP,
        entity_id=oracledb.DB_TYPE_VARCHAR,
        old_state=oracledb.DB_TYPE_VARCHAR,
        new_state=oracledb.DB_TYPE_VARCHAR,
        numeric_state=oracledb.DB_TYPE_NUMBER,
        attributes=oracledb.DB_TYPE_JSON,
        attributes_truncated=oracledb.DB_TYPE_NUMBER,
    )


def _oracle_code(error: Exception) -> int | None:
    """Extract numeric Oracle error code if present."""
    try:
        code = getattr(error.args[0], "code", None)
    except (IndexError, TypeError):
        return None
    return code if isinstance(code, int) else None


def _is_broken_connection_error(error: Exception) -> bool:
    """Return True if the error indicates a dropped/dead Oracle session."""
    code = _oracle_code(error)
    if code in RECONNECT_ORACLE_CODES:
        return True
    try:
        full_code = getattr(error.args[0], "full_code", "")
    except (IndexError, TypeError):
        return False
    return isinstance(full_code, str) and full_code.startswith(("DPY-4011", "DPY-1001"))


class OracleWriter:
    """Manage a single persistent Oracle connection in the executor."""

    def __init__(self) -> None:
        self._connection: oracledb.Connection | None = None
        self._connected_at: float = 0.0

    def close(self) -> None:
        """Close any open Oracle connection quietly."""
        conn = self._connection
        self._connection = None
        self._connected_at = 0.0
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass

    def _ensure_connected(
        self, config: Mapping[str, Any], call_timeout_ms: int = CALL_TIMEOUT_MS
    ) -> oracledb.Connection:
        """Return a healthy connection, refreshing if expired or unhealthy."""
        conn = self._connection
        if conn is not None:
            expired = (time.monotonic() - self._connected_at) >= CONNECTION_MAX_AGE_SECONDS
            if expired or not conn.is_healthy():
                self.close()
                conn = None

        if conn is None:
            conn = oracledb.connect(**_connect_kwargs(config))
            self._connection = conn
            self._connected_at = time.monotonic()

        conn.call_timeout = call_timeout_ms
        return conn

    def write_batch(
        self,
        config: Mapping[str, Any],
        rows: Sequence[Mapping[str, Any]],
        *,
        call_timeout_ms: int = CALL_TIMEOUT_MS,
    ) -> None:
        """Insert a batch idempotently, reconnecting once on a broken session."""
        if not rows:
            return

        for attempt in range(2):
            conn = self._ensure_connected(config, call_timeout_ms=call_timeout_ms)
            try:
                with conn.cursor() as cursor:
                    _set_input_sizes(cursor)
                    cursor.executemany(_MERGE_SQL, rows)
                conn.commit()
                return
            except oracledb.Error as error:
                if attempt == 0 and (
                    _is_broken_connection_error(error) or not conn.is_healthy()
                ):
                    self.close()
                    continue
                if not conn.is_healthy():
                    self.close()
                raise

    def write_single(
        self,
        config: Mapping[str, Any],
        row: Mapping[str, Any],
        *,
        call_timeout_ms: int = CALL_TIMEOUT_MS,
    ) -> None:
        """Insert a single row idempotently (used for poison-row fallback)."""
        conn = self._ensure_connected(config, call_timeout_ms=call_timeout_ms)
        try:
            with conn.cursor() as cursor:
                _set_input_sizes(cursor)
                cursor.execute(_MERGE_SQL, row)
            conn.commit()
        except oracledb.Error:
            if not conn.is_healthy():
                self.close()
            raise


def test_connection(config: Mapping[str, Any]) -> None:
    """Verify credentials and that the public exporter view is readable."""
    with oracledb.connect(**_connect_kwargs(config)) as connection:
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT EVENT_ID FROM {EVENT_VIEW} WHERE 1 = 0")


def write_batch(config: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """One-shot batch write helper; caller must use an executor thread."""
    writer = OracleWriter()
    try:
        writer.write_batch(config, rows)
    finally:
        writer.close()
