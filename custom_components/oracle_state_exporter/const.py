"""Constants for the Oracle State Exporter integration."""

from typing import Final

DOMAIN: Final = "oracle_state_exporter"
INTEGRATION_VERSION: Final = "0.2.1"
DATABASE_SCHEMA_VERSION: Final = 2

CONF_DSN: Final = "dsn"
CONF_USERNAME: Final = "username"
CONF_PASSWORD: Final = "password"
CONF_CONNECTION_MODE: Final = "connection_mode"
CONF_WALLET_LOCATION: Final = "wallet_location"
CONF_WALLET_PASSWORD: Final = "wallet_password"
CONF_INCLUDE: Final = "include"
CONF_EXCLUDE: Final = "exclude"
CONF_ATTRIBUTE_POLICY: Final = "attribute_policy"

MODE_TLS: Final = "tls"
MODE_MTLS: Final = "mtls"

ATTRIBUTE_POLICY_SAFE: Final = "safe"
ATTRIBUTE_POLICY_NONE: Final = "none"
ATTRIBUTE_POLICY_ALL: Final = "all"

SAFE_ATTRIBUTE_KEYS: Final = frozenset(
    {"unit_of_measurement", "device_class", "state_class", "last_reset"}
)

MAX_QUEUED_EVENTS: Final = 1_000
MAX_BATCH_SIZE: Final = 250
MAX_ATTRIBUTE_BYTES: Final = 16 * 1024
FLUSH_INTERVAL_SECONDS: Final = 3
CIRCUIT_BREAKER_DELAYS_SECONDS: Final = (15, 60, 300, 900)
SHUTDOWN_FLUSH_TIMEOUT_SECONDS: Final = 5
CONNECT_TIMEOUT_SECONDS: Final = 5
CALL_TIMEOUT_MS: Final = 10_000
SHUTDOWN_CALL_TIMEOUT_MS: Final = 3_000
CONNECTION_MAX_AGE_SECONDS: Final = 1_800
DIAGNOSTICS_STORAGE_VERSION: Final = 1
DIAGNOSTICS_SAVE_INTERVAL_SECONDS: Final = 15

EVENT_VIEW: Final = "HA_STATE_EVENT"
FAILURE_ENTITY_ID: Final = "oracle_state_exporter.write_failure"
REPAIR_ISSUE_ID_PERMANENT_ERROR: Final = "permanent_database_error"

# Permanent/non-retryable Oracle error codes (auth, locked, missing object, quota, privileges).
NON_RETRYABLE_ORACLE_CODES: Final = frozenset({904, 942, 1017, 1031, 1536, 28000})

# Row-level DML/data Oracle error codes that warrant single-row fallback.
ROW_LEVEL_ORACLE_CODES: Final = frozenset(
    {1400, 1438, 1722, 1843, 1861, 2290, 12899, 40441}
)

# Broken-session Oracle error codes that warrant reconnecting once.
RECONNECT_ORACLE_CODES: Final = frozenset({1012, 3113, 3114, 3135, 12537})
