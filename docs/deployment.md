# Deployment guide

This guide covers the future Home Assistant installation. The user-provisioned Oracle schema has the internal-table/public-view layout. A rollback-only SQL smoke check left no event rows, and the production Home Assistant Green has not been changed.

## Oracle account and table

1. In Oracle Cloud, create an Always Free Autonomous AI Database with the **Transaction Processing** workload, choosing Oracle AI Database 26ai when prompted. Check Always Free capacity and region availability in the console.
2. Keep the database's other playgrounds in separate schemas. In the Autonomous Database **Database Users** UI, create `HA_ORACLE_EXPORT` and set a strong unique password there. Then connect to the SQL worksheet as `ADMIN` and run [01_grant_exporter_privileges.sql](../oracle/01_grant_exporter_privileges.sql). Set a smaller or larger quota deliberately if 1 GiB is not appropriate for your other uses. This keeps the password out of the SQL worksheet history and repository.
3. Sign in as `HA_ORACLE_EXPORT` and run [02_create_state_table.sql](../oracle/02_create_state_table.sql). It creates `HA_STATE_EVENT_INTERNAL`, the initial 1:1 `HA_STATE_EVENT` view, and the internal release marker plus `HA_ORACLE_EXPORT_STATUS` view.
4. Reconnect as `ADMIN` and run [03_revoke_table_creation.sql](../oracle/03_revoke_table_creation.sql). The exporter owns its storage table and view, so it can continue writing and querying after `CREATE TABLE` and `CREATE VIEW` are revoked. Do not grant the integration `ADMIN`, `DBA`, `RESOURCE`, or `UNLIMITED TABLESPACE`.
5. Decide how the Home Assistant host will reach the database:
   - **TLS without a wallet:** enable TLS authentication on Autonomous Database, copy the TLS service connect descriptor, and allow the Green's public IP in the database network ACL. A changing ISP address may require updating that ACL.
   - **Wallet mTLS:** download the client wallet, extract at least `tnsnames.ora` and `ewallet.pem` for python-oracledb Thin mode, and place the files in `/config/oracle_wallet/` on the HA host. Use the service alias from the wallet. Never place the wallet in this Git repository. SQLcl running on another computer needs its own local wallet copy and local path.

## Existing table migration

For a database that already has an earlier `HA_STATE_EVENT_INTERNAL` table, the rule of thumb for schema changes is to rename the existing table to `HA_STATE_EVENT_INTERNAL_YYYYMMDD` (preserving historical rows for manual migration if desired) and run [02_create_state_table.sql](../oracle/02_create_state_table.sql) to create the new partitioned table.

For a database that already has the original `HA_STATE_EVENT` table, inspect its row count and dependencies first. Then, as `HA_ORACLE_EXPORT`, run [04_migrate_state_table_to_internal.sql](../oracle/04_migrate_state_table_to_internal.sql). It renames the table and creates the 1:1 public view without copying rows. The migration is intended to run once.

For an existing database that already has `HA_STATE_EVENT_INTERNAL` and `HA_STATE_EVENT` but not the release marker, run [05_register_version.sql](../oracle/05_register_version.sql) once as `HA_ORACLE_EXPORT`. Query `HA_ORACLE_EXPORT_STATUS` to see the registered integration version and schema status.

### Retention via weekly partitions

`HA_STATE_EVENT_INTERNAL` is interval-partitioned weekly on `EVENT_TIME`. To free space inside the schema quota without slow `DELETE` statements, drop older weekly partitions while keeping the global primary key index valid:

```sql
ALTER TABLE HA_STATE_EVENT_INTERNAL DROP PARTITION <partition_name> UPDATE GLOBAL INDEXES;
```

## Home Assistant installation

The production Green has not been changed. Before doing so, request the deployment step explicitly and prepare a current Home Assistant backup and exact rollback instructions.

When authorized, the planned manual installation is:

1. Because the GitHub repository is private, copy `custom_components/oracle_state_exporter` into `/config/custom_components/oracle_state_exporter` using an available file-transfer method. The Marketplace cannot access private repositories.
2. Restart Home Assistant, then add **Oracle State Exporter** from Settings > Devices & services.
3. Enter the DSN, `HA_ORACLE_EXPORT` credentials, connection mode, optional wallet path/password, and entity filters. Keep the default safe attribute policy unless all attributes are needed.
4. The integration checks the connection and verifies that `HA_STATE_EVENT` is accessible. It does not create the Oracle table; table provisioning must be complete first.
5. Review Home Assistant logs for batch-write errors. Confirm rows arrive through `HA_ORACLE_EXPORT.HA_STATE_EVENT` with a SQL worksheet query before relying on the exporter. Home Assistant's SQL targets the view only.

## Rollback

1. Disable/remove the Oracle State Exporter config entry in Home Assistant and confirm its listener stops.
2. Remove the integration directory and restart Home Assistant using the backup/rollback plan prepared before deployment.
3. Preserve the Oracle table unless you explicitly decide to delete only the exporter's schema objects. Never drop the shared Autonomous Database to roll back this integration.

No live validation on the production Green is part of the current task. Source review and local non-disruptive checks come first.
