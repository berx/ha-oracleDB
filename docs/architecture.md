# Architecture and decisions

Status: v1 design for source development; no Oracle database or production Home Assistant changes have been made.

## Scope and boundaries

- Integration domain: `oracle_state_exporter` (custom integration, separate from Home Assistant's built-in `influxdb`).
- The integration subscribes to `state_changed` only. It does not forward every event-bus event.
- Recorder stays on its current SQLite database. The exporter neither reads nor writes Recorder's database or internals.
- The v1 direction is Home Assistant to Oracle. Backfill, long-term-statistics import, Oracle-to-Home-Assistant sensors, and SQL query entities are out of scope.
- Target Home Assistant 2026.12; target Oracle AI Database 26ai. Initial cloud setup: Autonomous AI Database Always Free, Transaction Processing (ATP) workload. The same database may host other playground objects, but the exporter gets a separate schema and table namespace.

## Runtime shape

1. A UI config flow stores the DSN, dedicated database username/password, connection mode, optional wallet directory/password, include/exclude filters, and attribute policy in a Home Assistant config entry. It checks connectivity and confirms `HA_STATE_EVENT` is accessible using Home Assistant's executor; database calls never run on the event loop.
2. On entry setup, register one listener for `state_changed`. An empty include list means all entities. Excludes take precedence. No past events are fetched.
3. Convert each accepted event to a small immutable row: UUID event key, event time converted to UTC, entity ID, old/new state, optional parsed numeric state, filtered attributes, and an attribute truncation marker.
4. Put rows into a bounded in-memory queue. The event listener never waits for Oracle. When full, discard the oldest queued row to make room for the newest event and log a rate-limited warning with the drop count.
5. A single background task drains bounded batches. It calls synchronous `python-oracledb` work through Home Assistant's executor, uses a short connection timeout and call timeout, and commits each batch.
6. Write with `MERGE` keyed by the generated event UUID. If a commit succeeds but its acknowledgement is lost, retrying that same in-memory batch does not add duplicate rows.
7. Retry a failed batch a bounded number of times with backoff. After the retry budget, discard it and log the number of lost rows plus a safe Oracle error code where available. Never log the DSN, credentials, wallet paths/content, state values, or attributes.
8. Unload removes the event listener and stops the writer. There is no durable queue: queued or in-flight rows can be lost during shutdown or a longer outage, and the logs must make those gaps visible.

The integration persists only aggregate delivery counters and safe timestamps under its Home Assistant `.storage` entry. HA diagnostics download the connection mode, whether secrets are configured, filter counts, queue state, write/retry/drop totals, and the last numeric Oracle error code. It omits the DSN, username, passwords, wallet path, entity IDs, states, and attributes. Counters are saved periodically and on unload; the event queue itself is not persistent.

The queue and per-event payload are both bounded. The initial limits are 1,000 queued events, 250 rows per batch, and 16 KiB for an event's serialized attributes. These are conservative starting values, not measured Green-specific capacity claims.

## Attribute and privacy policy

Default `safe` policy keeps only `unit_of_measurement`, `device_class`, `state_class`, and `last_reset` from the new state's attributes. This preserves metadata useful for interpreting sensor values while avoiding routine export of names, locations, coordinates, tokens, diagnostic payloads, and other arbitrary device attributes. `none` exports no attributes. `all` is an explicit opt-in and still has a per-event size limit; over-limit payloads fall back to the safe allowlist and set `attributes_truncated` so that loss is visible in Oracle. Attribute nesting, item counts, and individual strings are also capped during conversion to keep event-loop work bounded.

Entity state values themselves can also expose private data (for example, presence, door, alarm, or location entities). The default includes all entities as required by the project brief; users should apply entity filters when that is not appropriate. The integration does not log the state or attributes.

## Oracle schema

One append-oriented table, `HA_STATE_EVENT`, owned by the dedicated exporter account:

| Column | Type | Purpose |
| --- | --- | --- |
| `EVENT_ID` | `VARCHAR2(36)` primary key | Client-generated UUID; makes batch retries idempotent |
| `EVENT_TIME` | `TIMESTAMP(6) WITH TIME ZONE` | Original event timestamp normalized to UTC |
| `ENTITY_ID` | `VARCHAR2(255 CHAR)` | Home Assistant entity identifier |
| `OLD_STATE` | `CLOB` | Prior value, nullable when the entity is first created |
| `NEW_STATE` | `CLOB` | Exact new state string; nullable when an entity is removed |
| `NUMERIC_STATE` | `NUMBER` | Parsed finite decimal value when the state is numeric; otherwise `NULL` |
| `ATTRIBUTES` | native `JSON` | Filtered new-state attributes |
| `ATTRIBUTES_TRUNCATED` | `NUMBER(1)` | `1` when attribute values or structure were clipped or replaced to respect serialization limits |

An index on `(ENTITY_ID, EVENT_TIME)` supports the expected entity history query. Do not add a universal partitioning scheme at v1: the Always Free storage budget is small, table sizes are not yet measured, and partitioning availability/benefit must be checked for the chosen Autonomous workload and entitlement before it becomes a dependency.

The native JSON type is appropriate for the chosen 26ai target and is directly bindable by `python-oracledb`. It keeps common fields relational and lets later SQL analysis inspect optional attributes. It requires Oracle 21c or later; 26ai satisfies that. If an older on-premises database (for example, 19c) becomes a deployment target, evaluate a `CLOB IS JSON` compatibility schema then instead of silently assuming native JSON is available.

Example analysis queries:

```sql
-- State changes for one entity, in event order
SELECT event_time, old_state, new_state, numeric_state
FROM ha_state_event
WHERE entity_id = 'sensor.living_room_temperature'
ORDER BY event_time;

-- Numeric samples over a time interval
SELECT event_time, numeric_state,
       json_value(attributes, '$.unit_of_measurement') AS unit
FROM ha_state_event
WHERE entity_id = 'sensor.living_room_temperature'
  AND event_time >= SYSTIMESTAMP - INTERVAL '7' DAY
  AND numeric_state IS NOT NULL
ORDER BY event_time;
```

## Shared database and least privilege

The Home Assistant integration must never use `ADMIN`. Create a dedicated schema user, for example `HA_ORACLE_EXPORT`, with a strong unique password. Grant `CREATE SESSION` and temporarily `CREATE TABLE` while provisioning its own table and index. The checked Autonomous Database allowed the table owner to create the index without a separate `CREATE INDEX` system privilege. After setup, revoke `CREATE TABLE`; ownership still lets the account insert into its table. `CREATE VIEW` is not needed by the exporter. Do not grant roles such as `DBA`, `RESOURCE`, or broad `UNLIMITED TABLESPACE` to the exporter.

Set a deliberate storage quota on the exporter schema so its event history cannot consume the entire shared Always Free database. A 1 GiB quota is a conservative starting cap, not a required value; choose the cap after considering your other playgrounds. Quota exhaustion stops new exports and creates visible gaps rather than consuming the rest of the database. Keep other experiments in their own schemas too.

The user and table creation are a manual one-time web-console/SQL worksheet step, to be prepared when the account is ready. The v1 integration does not run DDL, create users, or alter database privileges. If a separate playground or analysis user later needs read access to these events, grant that user `SELECT` on this one table explicitly; the exporter itself needs no read grant beyond being its owner.

## Autonomous tier, connection, and resource limits

- Use Autonomous AI Database 26ai with the Transaction Processing workload for a live event sink. This is the user's preferred initial workload; ad hoc analysis is still possible, but the exporter does not depend on warehouse-only features.
- Oracle's current Always Free documentation lists approximately 20 GB Exadata storage per database, up to 30 simultaneous database sessions, and at most two Always Free databases per tenancy. Free database availability depends on region and tenancy capacity; confirm at provisioning time.
- Oracle documents walletless TLS for Autonomous AI Database when TLS authentication is enabled. The client uses a database username/password and TLS connection descriptor. Network ACLs must permit the Home Assistant host; a changing home WAN IP may need operational attention.
- Wallet based mTLS is also supported using the wallet's `tnsnames.ora` and PEM files in a protected Home Assistant config subdirectory. Do not commit or log those files or the wallet password.
- Use python-oracledb Thin mode. No Oracle Instant Client is required for the selected paths.
- There is no database connection pool in v1. One writer and one connection per batch keep the connection count comfortably below the Always Free session cap and make reconnect behavior simple. Reuse/a pool can be considered after observing load.
- Expected storage depends on state-change frequency and JSON size. Measure it after a representative run; a planning estimate is `events/day × average row+index bytes × retention days`. For scale only, 10,000 events/day at an assumed 1 KiB per indexed event is about 10 MiB/day or 3.6 GiB/year before additional storage overhead; that would outgrow the suggested 1 GiB schema quota in roughly three months. This is an illustration, not a measured Home Assistant rate or Oracle row size. The exporter does not purge automatically in v1. Keep the schema quota below the capacity reserved for other database uses and review growth before long-term operation.

26ai native JSON storage and SQL/JSON querying are useful for this workload. Vector search, AI features, JSON-relational duality views, and large-scale partitioning are not needed to export state changes and are not v1 dependencies. A paid tier is therefore not required by the proposed v1 design.

## Delivery gaps and historical data

Home Assistant's default Recorder history is detailed for 10 days, while hourly long-term statistics are retained indefinitely for eligible numeric sensors with a state class. Those statistics are summaries, not raw events for every entity. V1 intentionally does not recover gaps. If a later recovery feature is added, decide explicitly whether it imports raw Recorder states (retention window is configurable and default 10 days) or hourly long-term statistics (numeric sensor subset only).

## Licensing and reuse

No Home Assistant implementation code is copied into this project. The Home Assistant InfluxDB integration is a pattern reference only. If code is adapted later, preserve its Apache 2.0 notices, mark modified files, and record source/license/contribution here. Home Assistant documentation prose is not copied; the links below point to it. The runtime dependency is `oracledb==26.2.0` (python-oracledb), dual licensed under UPL 1.0 or Apache License 2.0; this project selects the Apache 2.0 option. No driver source is copied into this repository. Recheck the license before changing the pinned release or redistributing the package.

## References

- [Home Assistant Recorder](https://www.home-assistant.io/integrations/recorder/) — Recorder remains on its supported backend.
- [Home Assistant events](https://www.home-assistant.io/docs/configuration/events/) — distinguishes state-change events from other bus events.
- [Home Assistant History](https://www.home-assistant.io/integrations/history/) and [long-term statistics](https://www.home-assistant.io/docs/configuration/long-term-statistics/) — retention and scope of summaries.
- [Home Assistant integration manifest](https://developers.home-assistant.io/docs/creating_integration_manifest/) and [config entries](https://developers.home-assistant.io/docs/config_entries_index/) — integration and lifecycle patterns.
- [Home Assistant InfluxDB integration source](https://github.com/home-assistant/core/tree/dev/homeassistant/components/influxdb) — selective pattern reference only.
- [Home Assistant licensing](https://github.com/home-assistant/contributors.home-assistant.io/blob/main/src/content/docs/start/licensing.md) and [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0).
- [Autonomous AI Database with 26ai](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/autonomous-always-free-23ai.html) — 26ai availability and feature notes.
- [Always Free Autonomous AI Database](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/autonomous-always-free.html) — free-tier limits; limits can vary by region and change over time.
- [Connect Python without a wallet (TLS)](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/connecting-python-tls.html) and [with a wallet (mTLS)](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/connecting-python-mtls.html).
- [python-oracledb JSON binding](https://python-oracledb.readthedocs.io/en/stable/user_guide/json_data_type.html) and [Oracle JSON overview](https://docs.oracle.com/en/database/oracle/oracle-database/26/adjsn/overview-json-oracle-ai-database.html).
- [python-oracledb 26.2.0 license](https://github.com/oracle/python-oracledb/blob/main/LICENSE.txt) — dual UPL 1.0/Apache 2.0.
- [Home Assistant 2026.12 package](https://pypi.org/project/homeassistant/2026.12.0/) requires Python 3.14.2 or newer. [python-oracledb installation compatibility](https://python-oracledb.readthedocs.io/en/stable/user_guide/installation.html) lists 26.x for Python 3.14, and [the 26.2.0 release files](https://pypi.org/project/oracledb/26.2.0/) include Linux musllinux wheels for ARM64 and x86-64.
