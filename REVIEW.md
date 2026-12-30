# Critical Review: `ha-oracleDB` (`oracle_state_exporter` v0.1.0)

Reviewed target: `c:\Users\berx\GitHub\berx\ha-oracleDB`

Overall, the first attempt has a solid architectural foundation: it avoids running Oracle I/O on the Home Assistant event loop, uses a bounded in-memory queue, separates the public `HA_STATE_EVENT` view from the backing table, redacts secrets in diagnostics and error logs, and throttles `.storage` writes.

However, several **defensive, performance, and reliability gaps** could put unnecessary load on Home Assistant or Oracle—especially during database outages, high event rates, or misconfiguration.

---

## 1. High-Priority Findings (HA Protection & Defensive Behavior)

### 1.1 Per-batch `oracledb.connect()` without connection reuse or a circuit breaker
- **Where:** `custom_components/oracle_state_exporter/db.py` (`write_batch`), `exporter.py` (`_async_write_loop`)
- **Issue:**
  - Every batch (potentially every 3 seconds) opens a brand-new TCP + TLS/mTLS connection, parses wallet/PEM files, authenticates, executes `MERGE`, commits, and closes the connection. That creates continuous CPU/network overhead on the HA host (e.g. HA Green) and logon/logoff overhead on Oracle Autonomous Database.
  - During an Oracle outage, `_async_write_loop` retries **every batch** 5 times (`1 + 2 + 4 + 8 = 15s` sleep, plus up to 5 × connect/call timeouts = up to ~75s of blocked executor thread time per batch), then discards the batch and immediately repeats for the next batch.
  - While `_async_write_loop` is stuck retrying for 15–90s, nothing drains `_queue`, causing the 1,000-event queue to overflow much sooner.
- **Recommendation:**
  - Reuse a single persistent connection (or a `min=0, max=1` pool) in the writer and reconnect only when broken.
  - Add a **circuit breaker** (exponential backoff at the writer-loop level, e.g., backing off up to 5–15 minutes when Oracle is unreachable) instead of hammering Oracle 5 times per batch.

### 1.2 Retrying non-retryable Oracle errors can lock the database account
- **Where:** `custom_components/oracle_state_exporter/exporter.py` (`_async_write_loop`)
- **Issue:**
  - `except Exception as error:` retries **all** errors 5 times, including permanent failures:
    - `ORA-01017` (invalid username/password): Oracle's `DEFAULT` profile locks accounts after `FAILED_LOGIN_ATTEMPTS = 10`. Two batches of 5 retries will **lock `HA_ORACLE_EXPORT`** (`ORA-28000`).
    - `ORA-01536` (tablespace quota exceeded), `ORA-00942` (missing view), constraint/data errors (`ORA-01400`, `ORA-12899`, `ORA-02290`).
- **Recommendation:**
  - Classify Oracle error codes into retryable (network/transient/timeout/resource-busy) vs. non-retryable (auth, missing object, quota exceeded, data/constraint errors). Do not retry auth or schema/data errors.

### 1.3 One bad row poisons an entire 250-row batch
- **Where:** `custom_components/oracle_state_exporter/db.py` (`write_batch`), `exporter.py` (`_async_write_loop`)
- **Issue:**
  - `cursor.executemany(_MERGE_SQL, rows)` runs without `batcherrors=True`. If 1 row out of 250 fails (e.g., an `entity_id` > 255 chars or a bind/constraint error), all 249 valid rows in the batch are retried 5 times and then discarded.
- **Recommendation:**
  - Either use `batcherrors=True` (noting how it interacts with `MERGE` and commit semantics) or fall back to smaller/single-row isolation on data errors so one bad event does not drop 249 good ones.

### 1.4 CPU work on the Home Assistant event loop (`_handle_state_changed`)
- **Where:** `custom_components/oracle_state_exporter/exporter.py` (`_handle_state_changed`, `_to_record`, `_attributes_for`)
- **Issue:**
  - `_handle_state_changed` runs synchronously on HA's main event loop for **every** `state_changed` event (and by default `include` is empty, matching all entities).
  - Inside the event-loop callback, it performs `uuid.uuid4()`, `Decimal` parsing, recursive attribute normalization (`_json_safe`), and `json.dumps(...).encode("utf-8")`—twice if the 16 KiB limit is exceeded under `ATTRIBUTE_POLICY_ALL`.
- **Recommendation:**
  - Keep `_handle_state_changed` minimal (filter + shallow copy of needed primitives) or move heavy JSON normalization/serialization to the writer/executor side before `write_batch`.

### 1.5 Attribute-only `state_changed` events still write redundant rows
- **Where:** `custom_components/oracle_state_exporter/exporter.py` (`_handle_state_changed`, `_to_record`)
- **Issue:**
  - Home Assistant fires `state_changed` whenever **any** attribute changes, even when `old_state.state == new_state.state` (e.g., `media_player` `media_position` every second, `sun.sun`, etc.).
  - With the default `safe` or `none` attribute policy, those changing attributes are stripped, yet the exporter still writes a row to Oracle with identical `old_state`, `new_state`, and `attributes`. This can quietly flood the queue and exhaust the 1 GiB Oracle quota.
- **Recommendation:**
  - Decide whether to skip attribute-only changes when `old_state.state == new_state.state` and the selected policy's extracted attributes did not change (or document/warn clearly if every event is intentionally kept).

---

## 2. Medium-Priority Findings (Oracle Schema, Lifecycle & Reliability)

### 2.1 `OLD_STATE` and `NEW_STATE` are `CLOB` instead of `VARCHAR2`
- **Where:** `oracle/02_create_state_table.sql`, `custom_components/oracle_state_exporter/db.py`
- **Issue:**
  - Home Assistant enforces a 255-character limit on `State.state`. Storing `OLD_STATE` and `NEW_STATE` as `CLOB` adds LOB storage/locator overhead, slows down `executemany`, and is the exact reason the `MERGE` statement had to work around `ORA-22849`.
- **Recommendation:**
  - Use `VARCHAR2(255 CHAR)` (or `VARCHAR2(4000 CHAR)` if future-proofing against non-standard states) instead of `CLOB`, unless there is a specific reason to support >4000-char states.

### 2.2 No index on `EVENT_TIME` and no retention/purge strategy
- **Where:** `oracle/02_create_state_table.sql`
- **Issue:**
  - `HA_STATE_EVENT_INTERNAL_ENTITY_TIME_IX` indexes `(ENTITY_ID, EVENT_TIME)`. Any cross-entity time-range query (`WHERE event_time >= ...`) or future retention cleanup (`DELETE WHERE event_time < ...`) will perform a full table scan.
  - With a 1 GiB quota and no retention/cleanup job, the table will eventually hit `ORA-01536` and stop exporting.

### 2.3 Shutdown / reload accounting gap and un-flushed queue
- **Where:** `custom_components/oracle_state_exporter/exporter.py` (`async_stop`, `_take_batch`)
- **Issue:**
  - In `async_stop()`, `pending_at_stop = self._queue.qsize() + self._inflight_count`. However, if `_writer_task` is cancelled while inside `_take_batch()`, any events already popped from `_queue` into the local `batch` list have not yet been counted in `_inflight_count` and are silently lost without being included in `shutdown_pending`.
  - Also, `async_stop()` immediately cancels `_writer_task` rather than attempting a short, bounded flush (e.g., 2–3 seconds) on clean HA shutdown/reload.
  - Additionally, cancelling `async_add_executor_job` cancels the asyncio `Future`, **not** the underlying Python thread running `oracledb.connect` / `executemany`, which continues in the background until its socket/call timeout expires.

### 2.4 No Options Flow for updating filters, policy, or credentials
- **Where:** `custom_components/oracle_state_exporter/config_flow.py`
- **Issue:**
  - `__init__.py` merges `{**entry.data, **entry.options}`, but `OracleStateExporterConfigFlow` does not implement `async_get_options_flow`. Users cannot modify `include`, `exclude`, `attribute_policy`, or connection settings without deleting and re-adding the integration.

### 2.5 Minor input & config edge cases
- `config_flow.py`: `dsn` is stripped/lowercased for `unique_id`, but `user_input` is stored unstripped in the config entry.
- `config_flow.py`: `wallet_location` is not checked for existence/readability before calling `oracledb.connect`, yielding a generic `cannot_connect` error.
- `manifest.json`: `"requirements": ["oracledb==26.2.0"]` uses an exact pin (`==`), which can cause dependency conflicts if another custom component requires a different `oracledb` version.

---

## 3. Testing Gaps

- `tests/test_db.py`: `write_batch()` itself is untested (only `_MERGE_SQL` text and `test_connection()` are tested).
- `tests/test_exporter.py`:
  - No tests for `_async_write_loop` (batching, flush interval, retry/backoff, failure counters, `rows_lost`).
  - No tests for `_handle_state_changed` queue-full drop-oldest behavior or rate-limited logging.
  - No tests for `async_stop()` cancellation and `shutdown_pending` accounting.
  - No tests for `_json_safe` truncation limits (depth > 8, items > 64, nodes > 256, strings > 512, > 16 KiB fallback to `safe`) or `_numeric_state` Oracle `NUMBER` bounds (`> 38` digits, exponent outside `-130..125`).
- `tests/test_integration.py`: Only tests setup/unload/remove; does not fire `state_changed` events end-to-end.
- `config_flow.py`: Completely untested (TLS, mTLS, missing wallet, `ORA-01017`, `ORA-00942`, duplicate DSN).

---

## 4. Agreed Decisions (from Review Discussion)

1. **Skip redundant attribute-only changes (`safe` / `none` policies):** When `old_state.state == new_state.state` and the filtered attributes under `ATTRIBUTE_POLICY_SAFE` or `ATTRIBUTE_POLICY_NONE` did not change, skip the event rather than writing a duplicate row with only a new timestamp.
2. **Persistent connection with health check & max lifetime:** Keep one connection open in the background writer, reconnecting only when broken (e.g., `connection.is_healthy()` or broken-session errors) or after a `max_lifetime` (e.g., 30–60 minutes), instead of opening/closing a TLS/mTLS connection on every batch.
3. **Error classification & circuit breaker:** Stop retrying immediately and log clearly on non-retryable errors (`ORA-01017`, `ORA-28000`, `ORA-00942`, `ORA-01536`, constraint/data errors). For transient/network errors, back off to minutes quickly (circuit breaker) to avoid load on HA and Oracle when the DB is unavailable.
4. **`VARCHAR2(255 CHAR)` for `OLD_STATE` and `NEW_STATE`:** Change both columns from `CLOB` to `VARCHAR2(255 CHAR)`. Home Assistant enforces a 255-character limit via `MAX_LENGTH_STATE_STATE = 255` in `homeassistant/const.py` ([State Objects](https://www.home-assistant.io/docs/configuration/state_object/), [Entity Developer Docs](https://developers.home-assistant.io/docs/core/entity/)). Document this rationale and URL in the SQL/architecture docs.
5. **Weekly Interval Partitioning on `EVENT_TIME`:** Partition `HA_STATE_EVENT_INTERNAL` by `RANGE (EVENT_TIME) INTERVAL (NUMTODSINTERVAL(7, 'DAY'))` for retention management (`DROP PARTITION ... UPDATE GLOBAL INDEXES`), with `HA_STATE_EVENT_INTERNAL_ENTITY_TIME_IX` as a `LOCAL` index.
6. **Bounded "Last Write Attempt" in `async_stop()`:** On unload/shutdown, unsubscribe the listener first; if Oracle is healthy (not in circuit-breaker backoff), attempt one short, bounded flush (no retries, short timeout) of remaining queued rows; if Oracle is down/in backoff, skip immediately so HA shutdown is never delayed. Fix `_take_batch()` / `shutdown_pending` accounting so popped rows are never uncounted.
7. **Options Flow:** Add an Options Flow in `config_flow.py` (with an entry update/reload listener) so `include`, `exclude`, and `attribute_policy` can be edited in the HA UI.
8. **Direct `.sql` updates:** Update the `.sql` files directly (the schema is currently empty/hypothetical). Future schema changes will follow a rename-to-`<TABLE_NAME>_YYYYMMDD` + create-new-table pattern.
9. **Single-row fallback + synthetic failure row in Oracle:** On a batch DML/data error, fall back to single-row inserts so valid rows are preserved. For any row whose DML still fails (row-level data/constraint errors, not connection/auth/quota outages), insert a synthetic row into `HA_STATE_EVENT` with:
   - `entity_id = 'oracle_state_exporter.write_failure'`
   - `event_time` from the failed event
   - `new_state` with a concise status/code (within `VARCHAR2(255 CHAR)`, e.g. `ORA-XXXXX` or exception name)
   - `attributes` (native `JSON`) containing `original_event_id`, `ora_code`, and the error text (bounded to `MAX_ATTRIBUTE_BYTES` and sanitized so credentials/DSN are never included)
10. **HA Repair issue on permanent failures:** Create a Home Assistant Repair issue (`issue_registry.async_create_issue`) on permanent failures (`ORA-01017`, `ORA-28000`, `ORA-00942`, `ORA-01536`) and clear it when writes recover.
