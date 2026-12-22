"""Privacy-conscious support diagnostics for the Oracle State Exporter."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    DATABASE_SCHEMA_VERSION,
    CONF_ATTRIBUTE_POLICY,
    CONF_CONNECTION_MODE,
    CONF_DSN,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_WALLET_LOCATION,
    CONF_WALLET_PASSWORD,
    INTEGRATION_VERSION,
)
from .exporter import OracleStateExporter, _patterns


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return safe settings and aggregate counters, never event payloads."""
    config = {**entry.data, **entry.options}
    exporter: OracleStateExporter | None = getattr(entry, "runtime_data", None)

    return {
        "integration_version": INTEGRATION_VERSION,
        "expected_database_schema_version": DATABASE_SCHEMA_VERSION,
        "settings": {
            "connection_mode": config.get(CONF_CONNECTION_MODE),
            "dsn_configured": bool(config.get(CONF_DSN)),
            "username_configured": bool(config.get(CONF_USERNAME)),
            "password_configured": bool(config.get(CONF_PASSWORD)),
            "wallet_configured": bool(config.get(CONF_WALLET_LOCATION)),
            "wallet_password_configured": bool(config.get(CONF_WALLET_PASSWORD)),
            "attribute_policy": config.get(CONF_ATTRIBUTE_POLICY),
            "include_pattern_count": len(_patterns(config.get(CONF_INCLUDE))),
            "exclude_pattern_count": len(_patterns(config.get(CONF_EXCLUDE))),
        },
        "runtime": (
            exporter.diagnostics_snapshot()
            if exporter is not None
            else {"running": False, "status": "not_loaded"}
        ),
    }
