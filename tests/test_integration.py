"""Home Assistant config-entry lifecycle tests."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.oracle_state_exporter.const import (
    CONF_CONNECTION_MODE,
    CONF_DSN,
    CONF_PASSWORD,
    CONF_USERNAME,
    DOMAIN,
    MODE_TLS,
)


async def test_setup_unload_entry_without_oracle_connection(
    hass: HomeAssistant, monkeypatch
) -> None:
    """The integration loads and unloads while Oracle access is mocked."""
    monkeypatch.setattr(
        "custom_components.oracle_state_exporter.db.OracleWriter.write_batch",
        lambda *_args, **_kwargs: None,
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_DSN: "db.example.invalid/service",
            CONF_USERNAME: "HA_ORACLE_EXPORT",
            CONF_PASSWORD: "not-a-real-password",
            CONF_CONNECTION_MODE: MODE_TLS,
        },
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.config_entries.async_remove(entry.entry_id)
