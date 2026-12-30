# Oracle State Exporter for Home Assistant

Current version: **0.2.1** · [Changelog](CHANGELOG.md)

Export Home Assistant entity state changes to an Oracle database for long-term storage and analysis. Home Assistant Recorder continues using its existing database; this integration writes through a separate Oracle view.

## What it does

- Listens for `state_changed` events. By default, it includes every entity; optional include and exclude patterns can narrow the export and can be updated later from the integration's **Configure** (Options) menu.
- Sends event time in UTC, entity ID, old and new state, an optional numeric value, and selected attributes. Under `safe` or `none` attribute policies, attribute-only events where the state and exported attributes did not change are skipped.
- Writes in batches over a persistent connection without blocking Home Assistant's event loop.
- Uses a bounded queue, a circuit breaker for outages, single-row fallback for row-level DML errors (recording a synthetic `oracle_state_exporter.write_failure` row in Oracle), and a Home Assistant Repair issue for permanent database errors. A long outage can cause gaps; this version does not backfill missed history.

The default attribute policy exports only common measurement metadata (`unit_of_measurement`, `device_class`, `state_class`, and `last_reset`). Entity states can themselves contain personal information, so use the include and exclude filters deliberately. Choosing all attributes is an explicit opt-in.

## Requirements

- Home Assistant 2026.12 or newer.
- An Oracle AI Database 26ai Autonomous Database using the **Transaction Processing** workload.
- A dedicated Oracle schema user and the `HA_STATE_EVENT` view. Do not use the `ADMIN` account for the integration.
- Network access from Home Assistant to Oracle using TLS or wallet-based mTLS.

## Install

This repository is private today. The Home Assistant Marketplace can install public repositories; for this private repository, install the integration folder manually.

1. Copy `custom_components/oracle_state_exporter` into the Home Assistant configuration directory at `/config/custom_components/oracle_state_exporter`.
2. Restart Home Assistant.
3. In Home Assistant, open **Settings → Devices & services → Add integration** and search for **Oracle State Exporter**.

If the repository becomes public and is published through the Marketplace, install it there instead. A first Marketplace install with a config flow can be set up without a restart; updates and removals require one. See the [Home Assistant Marketplace guide](https://www.home-assistant.io/integrations/marketplace/).

## Prepare Oracle

Create a dedicated database user such as `HA_ORACLE_EXPORT` in the Autonomous Database **Database Users** page, with a strong unique password and a deliberate storage quota. Then:

1. Run [`oracle/01_grant_exporter_privileges.sql`](oracle/01_grant_exporter_privileges.sql) as `ADMIN`.
2. Sign in as `HA_ORACLE_EXPORT` and run [`oracle/02_create_state_table.sql`](oracle/02_create_state_table.sql). It creates the internal event and status tables and the public views.
3. Reconnect as `ADMIN` and run [`oracle/03_revoke_table_creation.sql`](oracle/03_revoke_table_creation.sql).

To inspect the Oracle-side release and schema state, query:

```sql
SELECT integration_version, schema_version, status, updated_at
FROM HA_ORACLE_EXPORT_STATUS;
```

For a database where the state-event table and view were already created, run [`oracle/05_register_version.sql`](oracle/05_register_version.sql) once as `HA_ORACLE_EXPORT` to add this status view.

The integration account needs only `CREATE SESSION` after setup. Keep other database playgrounds in separate schemas. The integration connects to and writes through `HA_STATE_EVENT`; its backing tables and indexes are implementation details. The integration does not create database users or objects.

## Configure the integration

The setup form checks that Oracle is reachable and that `HA_STATE_EVENT` is accessible.

- **DSN:** enter the TLS connect descriptor or the service alias from the wallet's `tnsnames.ora` file.
- **Username and password:** use the dedicated exporter account. Do not enter `ADMIN` credentials.
- **Connection security:** choose TLS (no wallet) or mTLS (wallet).
- **Include / exclude:** optional comma-separated entity patterns, such as `sensor.*`. An empty include list exports every entity. Excludes take precedence.
- **Attribute policy:** keep **Safe analytics fields** for the recommended default, choose **No attributes**, or explicitly opt in to **All attributes**.

### Wallet-based mTLS

On the Home Assistant host, create `/config/oracle_wallet/` and place the extracted `tnsnames.ora` and `ewallet.pem` files there. In the setup form, set the wallet directory to `/config/oracle_wallet`, choose the matching service alias as the DSN, and enter the wallet password only if the wallet asks for one.

Keep the wallet out of this repository and out of chat messages. The wallet used by SQLcl on another computer is a separate local copy and path. Protect Home Assistant backups because they contain the integration's saved database credentials.

### TLS without a wallet

Enable TLS authentication for the Autonomous Database and allow the Home Assistant host's public IP in the database network ACL. Enter the TLS connect descriptor as the DSN. If the home internet address changes, the ACL may need updating.

## Check operation and share diagnostics

Check Home Assistant logs for Oracle connection or batch-write errors. The startup log includes the running integration and expected database schema versions. If you need help, open the Oracle State Exporter config entry menu and download its diagnostics JSON, then attach that file here. Diagnostics also include both versions, connection mode, and aggregate delivery counters, but omit credentials, wallet paths, entity IDs, states, and attributes. Review the file before sharing it.

## Limitations

- Recorder remains on its current supported database. This integration does not read or modify Recorder data.
- Only live state changes are exported. There is no historical backfill or Oracle-to-Home-Assistant query feature in this version.
- Data is queued in memory. A full queue, prolonged outage, restart, or shutdown can leave gaps; check logs and diagnostics after a failure.
- The schema quota limits how much space this export can consume in the shared Autonomous Database. `HA_STATE_EVENT_INTERNAL` is interval-partitioned weekly on `EVENT_TIME` so old partitions can be dropped manually (`ALTER TABLE HA_STATE_EVENT_INTERNAL DROP PARTITION ... UPDATE GLOBAL INDEXES`), though no automatic retention job is configured.

## License

Apache License 2.0. See [`LICENSE`](LICENSE).
