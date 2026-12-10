"""Oracle State Exporter integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DIAGNOSTICS_STORAGE_VERSION, DOMAIN
from .exporter import OracleStateExporter


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the exporter without doing database work on the event loop."""
    exporter = OracleStateExporter(
        hass, {**entry.data, **entry.options}, entry.entry_id
    )
    await exporter.async_start()
    entry.runtime_data = exporter
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Stop listening and stop the background writer."""
    exporter: OracleStateExporter = entry.runtime_data
    await exporter.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove this entry's persisted diagnostic counters."""
    store: Store[dict[str, object]] = Store(
        hass, DIAGNOSTICS_STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}"
    )
    await store.async_remove()
