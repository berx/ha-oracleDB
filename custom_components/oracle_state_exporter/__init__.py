"""Oracle State Exporter integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store

from .const import (
    DIAGNOSTICS_STORAGE_VERSION,
    DOMAIN,
    REPAIR_ISSUE_ID_PERMANENT_ERROR,
)
from .exporter import OracleStateExporter


async def _async_update_listener(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Reload the integration when options are updated in the UI."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the exporter without doing database work on the event loop."""
    exporter = OracleStateExporter(
        hass, {**entry.data, **entry.options}, entry.entry_id
    )
    await exporter.async_start()
    entry.runtime_data = exporter
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Stop listening and stop the background writer."""
    exporter: OracleStateExporter = entry.runtime_data
    await exporter.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove persisted diagnostic counters and any active repair issues."""
    ir.async_delete_issue(hass, DOMAIN, REPAIR_ISSUE_ID_PERMANENT_ERROR)
    store: Store[dict[str, object]] = Store(
        hass, DIAGNOSTICS_STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}"
    )
    await store.async_remove()
