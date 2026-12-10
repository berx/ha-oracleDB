"""Synchronous Oracle operations, always called from Home Assistant's executor."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
    MODE_MTLS,
)

_MERGE_SQL = """
MERGE INTO HA_STATE_EVENT destination
USING (
    SELECT :event_id AS event_id,
           :event_time AS event_time,
           :entity_id AS entity_id,
           :old_state AS old_state,
           :new_state AS new_state,
           :numeric_state AS numeric_state,
           :attributes AS attributes,
           :attributes_truncated AS attributes_truncated
    FROM dual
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
    source.event_time,
    source.entity_id,
    source.old_state,
    source.new_state,
    source.numeric_state,
    source.attributes,
    source.attributes_truncated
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


def test_connection(config: Mapping[str, Any]) -> None:
    """Verify credentials and that the provisioned exporter table is readable."""
    with oracledb.connect(**_connect_kwargs(config)) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT EVENT_ID FROM HA_STATE_EVENT WHERE 1 = 0")


def write_batch(config: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """Insert a batch idempotently; caller must use an executor thread."""
    if not rows:
        return

    with oracledb.connect(**_connect_kwargs(config)) as connection:
        connection.call_timeout = CALL_TIMEOUT_MS
        with connection.cursor() as cursor:
            cursor.setinputsizes(
                event_id=oracledb.DB_TYPE_VARCHAR,
                event_time=oracledb.DB_TYPE_TIMESTAMP_TZ,
                entity_id=oracledb.DB_TYPE_VARCHAR,
                old_state=oracledb.DB_TYPE_CLOB,
                new_state=oracledb.DB_TYPE_CLOB,
                numeric_state=oracledb.DB_TYPE_NUMBER,
                attributes=oracledb.DB_TYPE_JSON,
                attributes_truncated=oracledb.DB_TYPE_NUMBER,
            )
            cursor.executemany(_MERGE_SQL, rows)
        connection.commit()
