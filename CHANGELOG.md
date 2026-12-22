# Changelog

Notable changes to Oracle State Exporter are recorded here. Database schema versions are tracked separately in `HA_ORACLE_EXPORT_STATUS`.

## 0.1.0 — 2026-12-22

- Initial Home Assistant integration release for live entity state export to Oracle.
- Added the `HA_STATE_EVENT` view as the exporter's database interface, with internal storage behind it.
- Added a database status view exposing integration release, schema version, and provisioning state.
- Added bounded batching, retries, safe attribute filtering, and downloadable diagnostics.
