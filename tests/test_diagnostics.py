"""Tests for privacy-conscious diagnostics output."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from custom_components.oracle_state_exporter.const import (
    CONF_ATTRIBUTE_POLICY,
    CONF_CONNECTION_MODE,
    CONF_DSN,
    CONF_PASSWORD,
    CONF_USERNAME,
    MODE_TLS,
)
from custom_components.oracle_state_exporter.diagnostics import (
    async_get_config_entry_diagnostics,
)


def test_diagnostics_omit_connection_secrets() -> None:
    """Diagnostics show safe settings without returning their values."""
    secret_password = "not-a-real-password"
    secret_dsn = "private.example.invalid:1521/private_service"
    secret_username = "HA_ORACLE_EXPORT"
    entry = SimpleNamespace(
        data={
            CONF_DSN: secret_dsn,
            CONF_USERNAME: secret_username,
            CONF_PASSWORD: secret_password,
            CONF_CONNECTION_MODE: MODE_TLS,
            CONF_ATTRIBUTE_POLICY: "safe",
        },
        options={},
        runtime_data=SimpleNamespace(
            diagnostics_snapshot=lambda: {"running": True, "rows_written": 0}
        ),
    )

    diagnostics = asyncio.run(async_get_config_entry_diagnostics(None, entry))
    serialized = json.dumps(diagnostics)

    assert diagnostics["settings"]["connection_mode"] == MODE_TLS
    assert diagnostics["settings"]["password_configured"] is True
    assert diagnostics["runtime"]["running"] is True
    assert secret_password not in serialized
    assert secret_dsn not in serialized
    assert secret_username not in serialized
