"""Constants for the Oracle State Exporter integration."""

from typing import Final

DOMAIN: Final = "oracle_state_exporter"
INTEGRATION_VERSION: Final = "0.1.0"
DATABASE_SCHEMA_VERSION: Final = 1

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
MAX_WRITE_ATTEMPTS: Final = 5
RETRY_DELAYS_SECONDS: Final = (1, 2, 4, 8)
CONNECT_TIMEOUT_SECONDS: Final = 5
CALL_TIMEOUT_MS: Final = 10_000
DIAGNOSTICS_STORAGE_VERSION: Final = 1
DIAGNOSTICS_SAVE_INTERVAL_SECONDS: Final = 15

EVENT_VIEW: Final = "HA_STATE_EVENT"
