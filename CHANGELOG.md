# Changelog

Notable changes to Oracle State Exporter are recorded here. Database schema versions are tracked separately in `HA_ORACLE_EXPORT_STATUS`.

## 0.2.1 — 2026-12-30

- Defaulted `wallet_location` in the setup form to `/config/oracle_wallet` and clarified its label.
- Logged `python-oracledb` driver error codes (`DPY-XXXX`) when `ORA` code is `0` instead of `ORA-00000`.
- Updated `EVENT_TIME` to `TIMESTAMP(6)` (UTC) so Oracle weekly interval partitioning succeeds without `ORA-03001`.

## 0.2.0 — 2026-12-30

- Kept a single persistent Oracle connection in the background writer with health checks and a 30-minute max lifetime instead of reconnecting on every batch.
- Added error classification and a loop-level circuit breaker (15s to 15m backoff) for transient outages, plus immediate stop and a Home Assistant Repair issue on permanent errors (`ORA-01017`, `ORA-28000`, `ORA-00942`, `ORA-01536`, etc.).
- Added single-row fallback for row-level batch DML errors and synthetic `oracle_state_exporter.write_failure` rows in `HA_STATE_EVENT` when individual rows fail.
- Skipped redundant attribute-only `state_changed` events when `old_state.state == new_state.state` and filtered attributes under `safe` or `none` did not change.
- Moved JSON normalization and numeric parsing off the Home Assistant event loop into the executor batch flush.
- Added a bounded "last write attempt" flush during clean shutdown/unload when Oracle is healthy, and fixed `shutdown_pending` accounting.
- Added an Options Flow in the UI to edit `include`, `exclude`, and `attribute_policy` with automatic reload.
- Updated Oracle schema (`SCHEMA_VERSION = 2`) to use `VARCHAR2(255 CHAR)` for `OLD_STATE` and `NEW_STATE` (matching Home Assistant's 255-character state limit) and weekly interval partitioning on `EVENT_TIME` with a `LOCAL` entity/time index.

## 0.1.0 — 2026-12-22

- Initial Home Assistant integration release for live entity state export to Oracle.
- Added the `HA_STATE_EVENT` view as the exporter's database interface, with internal storage behind it.
- Added a database status view exposing integration release, schema version, and provisioning state.
- Added bounded batching, retries, safe attribute filtering, and downloadable diagnostics.
