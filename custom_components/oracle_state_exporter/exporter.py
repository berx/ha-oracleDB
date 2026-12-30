"""State event listener and bounded asynchronous batch writer."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import fnmatch
import itertools
import json
import logging
import math
import time
from typing import Any
import uuid

from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store

from .const import (
    ATTRIBUTE_POLICY_ALL,
    ATTRIBUTE_POLICY_NONE,
    ATTRIBUTE_POLICY_SAFE,
    CALL_TIMEOUT_MS,
    CIRCUIT_BREAKER_DELAYS_SECONDS,
    CONF_ATTRIBUTE_POLICY,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    DATABASE_SCHEMA_VERSION,
    DIAGNOSTICS_SAVE_INTERVAL_SECONDS,
    DIAGNOSTICS_STORAGE_VERSION,
    DOMAIN,
    FAILURE_ENTITY_ID,
    FLUSH_INTERVAL_SECONDS,
    INTEGRATION_VERSION,
    MAX_ATTRIBUTE_BYTES,
    MAX_BATCH_SIZE,
    MAX_QUEUED_EVENTS,
    NON_RETRYABLE_ORACLE_CODES,
    REPAIR_ISSUE_ID_PERMANENT_ERROR,
    ROW_LEVEL_ORACLE_CODES,
    SAFE_ATTRIBUTE_KEYS,
    SHUTDOWN_CALL_TIMEOUT_MS,
    SHUTDOWN_FLUSH_TIMEOUT_SECONDS,
)
from .db import OracleWriter

_LOGGER = logging.getLogger(__name__)
_MAX_ATTRIBUTE_NODES = 256
_MAX_ATTRIBUTE_ITEMS = 64
_MAX_ATTRIBUTE_STRING_CHARS = 512
_MAX_ATTRIBUTE_DEPTH = 8
_MAX_ERROR_TEXT_CHARS = 1024


@dataclass(frozen=True, slots=True)
class RawStateEvent:
    """Lightweight event snapshot captured on the event loop."""

    event_id: str
    event_time: datetime
    entity_id: str
    old_state: str | None
    new_state: str | None
    raw_attributes: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StateChange:
    """A bounded, serializable representation of one Home Assistant event."""

    event_id: str
    event_time: datetime
    entity_id: str
    old_state: str | None
    new_state: str | None
    numeric_state: Decimal | None
    attributes: dict[str, Any]
    attributes_truncated: int

    def as_bind_values(self) -> dict[str, Any]:
        """Return driver bind values for this event (EVENT_TIME as naive UTC)."""
        return {
            "event_id": self.event_id,
            "event_time": self.event_time.astimezone(timezone.utc).replace(
                tzinfo=None
            ),
            "entity_id": self.entity_id,
            "old_state": self.old_state,
            "new_state": self.new_state,
            "numeric_state": self.numeric_state,
            "attributes": self.attributes,
            "attributes_truncated": self.attributes_truncated,
        }


@dataclass(frozen=True, slots=True)
class BatchWriteResult:
    """Outcome of one executor batch write (including any single-row fallback)."""

    rows_written: int
    rows_lost: int
    failure_rows_written: int


def _patterns(value: str | None) -> tuple[str, ...]:
    """Parse newline or comma separated entity glob patterns."""
    if not value:
        return ()
    return tuple(
        item.strip()
        for item in value.replace(",", "\n").splitlines()
        if item.strip()
    )


def _entity_is_included(
    entity_id: str, include: tuple[str, ...], exclude: tuple[str, ...]
) -> bool:
    """Apply include patterns first and make excludes take precedence."""
    if any(fnmatch.fnmatchcase(entity_id, pattern) for pattern in exclude):
        return False
    return not include or any(
        fnmatch.fnmatchcase(entity_id, pattern) for pattern in include
    )


def _is_redundant_attribute_only_change(
    old_state: State | None, new_state: State | None, policy: str
) -> bool:
    """Return True when state is unchanged and filtered attributes did not change."""
    if old_state is None or new_state is None:
        return False
    if old_state.state != new_state.state:
        return False
    if policy == ATTRIBUTE_POLICY_NONE:
        return True
    if policy == ATTRIBUTE_POLICY_SAFE:
        old_attrs = old_state.attributes if isinstance(old_state.attributes, Mapping) else {}
        new_attrs = new_state.attributes if isinstance(new_state.attributes, Mapping) else {}
        old_safe = {k: old_attrs[k] for k in SAFE_ATTRIBUTE_KEYS if k in old_attrs}
        new_safe = {k: new_attrs[k] for k in SAFE_ATTRIBUTE_KEYS if k in new_attrs}
        return old_safe == new_safe
    return False


def _json_safe(
    value: Any,
    budget: list[int],
    was_truncated: list[bool],
    depth: int = 0,
) -> Any:
    """Convert common Home Assistant attribute values to JSON-safe values."""
    if depth > _MAX_ATTRIBUTE_DEPTH or budget[0] <= 0:
        was_truncated[0] = True
        return None
    budget[0] -= 1
    if isinstance(value, str):
        if len(value) > _MAX_ATTRIBUTE_STRING_CHARS:
            was_truncated[0] = True
            return value[:_MAX_ATTRIBUTE_STRING_CHARS]
        return value
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        was_truncated[0] = True
        return None
    if isinstance(value, Decimal):
        if value.is_finite():
            return str(value)
        was_truncated[0] = True
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        items = list(itertools.islice(value.items(), _MAX_ATTRIBUTE_ITEMS))
        if len(value) > len(items):
            was_truncated[0] = True
        return {
            str(key): _json_safe(item, budget, was_truncated, depth + 1)
            for key, item in items
        }
    if isinstance(value, (tuple, list)):
        if len(value) > _MAX_ATTRIBUTE_ITEMS:
            was_truncated[0] = True
        return [
            _json_safe(item, budget, was_truncated, depth + 1)
            for item in value[:_MAX_ATTRIBUTE_ITEMS]
        ]
    was_truncated[0] = True
    return None


def _normalize_attributes(
    source: Mapping[str, Any] | None, policy: str
) -> tuple[dict[str, Any], int]:
    """Filter and bound attributes, recording when the all policy is capped."""
    if not isinstance(source, Mapping) or policy == ATTRIBUTE_POLICY_NONE:
        return {}, 0

    policy_truncated = [False]
    if policy == ATTRIBUTE_POLICY_ALL:
        selected_items = list(itertools.islice(source.items(), _MAX_ATTRIBUTE_NODES))
        if len(source) > len(selected_items):
            policy_truncated[0] = True
        selected = dict(selected_items)
    else:
        selected = {key: source[key] for key in SAFE_ATTRIBUTE_KEYS if key in source}

    normalized = _json_safe(selected, [_MAX_ATTRIBUTE_NODES], policy_truncated)
    if not isinstance(normalized, dict):
        return {}, 0

    encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) <= MAX_ATTRIBUTE_BYTES:
        return normalized, int(policy_truncated[0])

    # Oversized opt-in payloads fall back to the safe subset and are marked in SQL.
    safe = {key: source[key] for key in SAFE_ATTRIBUTE_KEYS if key in source}
    safe_truncated = [True]
    safe_normalized = _json_safe(safe, [_MAX_ATTRIBUTE_NODES], safe_truncated)
    if not isinstance(safe_normalized, dict):
        return {}, 1
    safe_encoded = json.dumps(
        safe_normalized, ensure_ascii=False, separators=(",", ":")
    )
    if len(safe_encoded.encode("utf-8")) > MAX_ATTRIBUTE_BYTES:
        return {}, 1
    return safe_normalized, 1


def _attributes_for(
    state: State | None, policy: str
) -> tuple[dict[str, Any], int]:
    """Filter and bound attributes for a Home Assistant State object."""
    if state is None:
        return {}, 0
    return _normalize_attributes(state.attributes, policy)


def _numeric_state_from_str(state_value: str | None) -> Decimal | None:
    """Parse finite numeric state strings while retaining the original string."""
    if state_value is None:
        return None
    try:
        value = Decimal(state_value)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value == 0:
        return value if value == 0 else None
    if len(value.as_tuple().digits) > 38 or not -130 <= value.adjusted() <= 125:
        return None
    return value


def _numeric_state(state: State | None) -> Decimal | None:
    """Parse finite numeric state strings from a State object."""
    if state is None:
        return None
    return _numeric_state_from_str(state.state)


def _utc_timestamp(value: datetime) -> datetime:
    """Normalize a datetime to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _to_raw_event(event: Event, entity_id: str, policy: str) -> RawStateEvent:
    """Capture a lightweight event snapshot on the event loop without JSON work."""
    old_state: State | None = event.data.get("old_state")
    new_state: State | None = event.data.get("new_state")

    raw_attributes: dict[str, Any] = {}
    if new_state is not None and isinstance(new_state.attributes, Mapping):
        if policy == ATTRIBUTE_POLICY_ALL:
            raw_attributes = dict(new_state.attributes)
        elif policy == ATTRIBUTE_POLICY_SAFE:
            raw_attributes = {
                key: new_state.attributes[key]
                for key in SAFE_ATTRIBUTE_KEYS
                if key in new_state.attributes
            }

    return RawStateEvent(
        event_id=str(uuid.uuid4()),
        event_time=_utc_timestamp(event.time_fired),
        entity_id=entity_id,
        old_state=old_state.state if old_state is not None else None,
        new_state=new_state.state if new_state is not None else None,
        raw_attributes=raw_attributes,
    )


def _raw_to_record(raw: RawStateEvent, policy: str) -> StateChange:
    """Convert a RawStateEvent into a bounded StateChange (runs in executor)."""
    attributes, truncated = _normalize_attributes(raw.raw_attributes, policy)
    return StateChange(
        event_id=raw.event_id,
        event_time=raw.event_time,
        entity_id=raw.entity_id,
        old_state=raw.old_state,
        new_state=raw.new_state,
        numeric_state=_numeric_state_from_str(raw.new_state),
        attributes=attributes,
        attributes_truncated=truncated,
    )


def _to_record(event: Event, entity_id: str, policy: str) -> StateChange:
    """Extract a state event directly into a bounded StateChange."""
    return _raw_to_record(_to_raw_event(event, entity_id, policy), policy)


def _oracle_error_code(error: Exception) -> int | None:
    """Return a positive Oracle numeric code without retaining its message."""
    try:
        code = getattr(error.args[0], "code", None)
    except (IndexError, TypeError):
        return None
    return code if isinstance(code, int) and code > 0 else None


def _safe_oracle_code(error: Exception) -> str:
    """Extract only an Oracle or driver error code, never its message or DSN."""
    code = _oracle_error_code(error)
    if code is not None:
        return f" (ORA-{code:05d})"
    try:
        full_code = getattr(error.args[0], "full_code", None)
    except (IndexError, TypeError):
        return ""
    if isinstance(full_code, str) and full_code:
        return f" ({full_code})"
    return ""


def _safe_error_text(error: Exception) -> str:
    """Return bounded error text for synthetic failure rows."""
    text = str(error).strip()
    if len(text) > _MAX_ERROR_TEXT_CHARS:
        return text[:_MAX_ERROR_TEXT_CHARS]
    return text or type(error).__name__


def _synthetic_failure_row(
    failed_row: Mapping[str, Any], error: Exception
) -> dict[str, Any]:
    """Build a synthetic Oracle row recording a row-level DML failure."""
    code = _oracle_error_code(error)
    new_state = f"ORA-{code:05d}" if code is not None else type(error).__name__
    attributes: dict[str, Any] = {
        "original_event_id": failed_row["event_id"],
        "error": _safe_error_text(error),
    }
    if code is not None:
        attributes["ora_code"] = code

    return {
        "event_id": str(uuid.uuid4()),
        "event_time": _utc_timestamp(failed_row["event_time"]).replace(tzinfo=None),
        "entity_id": FAILURE_ENTITY_ID,
        "old_state": None,
        "new_state": new_state[:255],
        "numeric_state": None,
        "attributes": attributes,
        "attributes_truncated": 0,
    }


def _utc_now() -> str:
    """Return a JSON-safe UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


class OracleStateExporter:
    """Listen for state changes and write them from a background task."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: Mapping[str, Any],
        entry_id: str,
        writer: OracleWriter | None = None,
    ) -> None:
        self.hass = hass
        self.config = dict(config)
        self._writer = writer or OracleWriter()
        self._include = _patterns(self.config.get(CONF_INCLUDE))
        self._exclude = _patterns(self.config.get(CONF_EXCLUDE))
        self._attribute_policy = self.config.get(
            CONF_ATTRIBUTE_POLICY, ATTRIBUTE_POLICY_SAFE
        )
        if self._attribute_policy not in {
            ATTRIBUTE_POLICY_SAFE,
            ATTRIBUTE_POLICY_ALL,
            ATTRIBUTE_POLICY_NONE,
        }:
            self._attribute_policy = ATTRIBUTE_POLICY_SAFE

        self._queue: asyncio.Queue[RawStateEvent] = asyncio.Queue(
            maxsize=MAX_QUEUED_EVENTS
        )
        self._active_batch: list[RawStateEvent] = []
        self._unsubscribe: Any = None
        self._writer_task: asyncio.Task[None] | None = None
        self._consecutive_failures = 0
        self._permanent_error = False
        self._dropped_since_log = 0
        self._last_drop_log = 0.0
        self._last_stats_save_request = 0.0
        self._stats_store: Store[dict[str, Any]] = Store(
            hass,
            DIAGNOSTICS_STORAGE_VERSION,
            f"{DOMAIN}_{entry_id}",
            atomic_writes=True,
        )
        self._stats: dict[str, Any] = {
            "started_at": None,
            "batches_succeeded": 0,
            "rows_written": 0,
            "batches_failed": 0,
            "rows_lost": 0,
            "failure_rows_written": 0,
            "queue_dropped": 0,
            "shutdown_pending": 0,
            "retry_attempts": 0,
            "last_success_at": None,
            "last_failure_at": None,
            "last_oracle_code": None,
        }

    async def async_start(self) -> None:
        """Register the state listener and start the writer task."""
        try:
            saved_stats = await self._stats_store.async_load()
        except HomeAssistantError as error:
            _LOGGER.warning(
                "Could not load persisted Oracle exporter diagnostics (%s)",
                type(error).__name__,
            )
        else:
            if isinstance(saved_stats, dict):
                self._restore_stats(saved_stats)

        self._stats["started_at"] = _utc_now()
        self._unsubscribe = self.hass.bus.async_listen(
            EVENT_STATE_CHANGED, self._handle_state_changed
        )
        self._writer_task = self.hass.async_create_task(self._async_write_loop())
        self._schedule_save_stats()
        _LOGGER.info(
            "Oracle State Exporter version %s (database schema %s) started",
            INTEGRATION_VERSION,
            DATABASE_SCHEMA_VERSION,
        )

    async def async_stop(self) -> None:
        """Stop listening, attempt a bounded flush if healthy, and close Oracle."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

        task = self._writer_task
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            self._writer_task = None

        remaining = list(self._active_batch)
        self._active_batch.clear()
        while True:
            try:
                remaining.append(self._queue.get_nowait())
                self._queue.task_done()
            except asyncio.QueueEmpty:
                break

        pending_at_stop = len(remaining)
        if remaining and self._consecutive_failures == 0 and not self._permanent_error:
            try:
                await asyncio.wait_for(
                    self._async_shutdown_flush(remaining),
                    timeout=SHUTDOWN_FLUSH_TIMEOUT_SECONDS,
                )
                pending_at_stop = 0
            except (TimeoutError, asyncio.CancelledError):
                _LOGGER.warning(
                    "Oracle state exporter shutdown flush timed out after %ss",
                    SHUTDOWN_FLUSH_TIMEOUT_SECONDS,
                )
            except Exception as error:  # noqa: BLE001 - best-effort flush
                _LOGGER.warning(
                    "Oracle state exporter shutdown flush failed%s",
                    _safe_oracle_code(error),
                )

        await self.hass.async_add_executor_job(self._writer.close)

        self._stats["shutdown_pending"] += pending_at_stop
        if pending_at_stop:
            _LOGGER.warning(
                "Oracle state exporter stopped with %s queued or in-flight "
                "state changes; some may not have reached Oracle",
                pending_at_stop,
            )
        else:
            _LOGGER.debug("Oracle state exporter stopped")

        await self._async_save_stats()

    async def _async_shutdown_flush(self, remaining: list[RawStateEvent]) -> None:
        """Flush remaining events in bounded chunks with no retries."""
        for start in range(0, len(remaining), MAX_BATCH_SIZE):
            chunk = remaining[start : start + MAX_BATCH_SIZE]
            result = await self.hass.async_add_executor_job(
                self._flush_batch_sync, chunk, SHUTDOWN_CALL_TIMEOUT_MS
            )
            self._record_batch_result(result)

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Return persisted counters plus current bounded queue state."""
        return {
            **self._stats,
            "running": self._writer_task is not None
            and not self._writer_task.done(),
            "circuit_breaker_open": self._consecutive_failures > 0,
            "permanent_error": self._permanent_error,
            "queue_size": self._queue.qsize(),
            "queue_limit": MAX_QUEUED_EVENTS,
            "inflight_rows": len(self._active_batch),
        }

    def _restore_stats(self, saved_stats: dict[str, Any]) -> None:
        """Restore only fields and types owned by this integration."""
        for key in (
            "batches_succeeded",
            "rows_written",
            "batches_failed",
            "rows_lost",
            "failure_rows_written",
            "queue_dropped",
            "shutdown_pending",
            "retry_attempts",
        ):
            value = saved_stats.get(key)
            if isinstance(value, int) and value >= 0:
                self._stats[key] = value

        for key in ("started_at", "last_success_at", "last_failure_at"):
            value = saved_stats.get(key)
            if isinstance(value, str) and len(value) <= 64:
                self._stats[key] = value

        code = saved_stats.get("last_oracle_code")
        if isinstance(code, int) and code >= 0:
            self._stats["last_oracle_code"] = code

    def _schedule_save_stats(self) -> None:
        """Persist small aggregate counters without writing on every event."""
        now = self.hass.loop.time()
        if now - self._last_stats_save_request < DIAGNOSTICS_SAVE_INTERVAL_SECONDS:
            return
        self._last_stats_save_request = now
        self._stats_store.async_delay_save(self._stats_snapshot, 2)

    def _stats_snapshot(self) -> dict[str, Any]:
        """Return only JSON-safe aggregate diagnostics, never event data."""
        return dict(self._stats)

    async def _async_save_stats(self) -> None:
        """Flush diagnostic counters during unload or shutdown."""
        try:
            await self._stats_store.async_save(self._stats_snapshot())
        except HomeAssistantError as error:
            _LOGGER.warning(
                "Could not save Oracle exporter diagnostics (%s)",
                type(error).__name__,
            )

    def _handle_state_changed(self, event: Event) -> None:
        """Accept only matching state events and enqueue without waiting."""
        entity_id = event.data.get("entity_id")
        if not isinstance(entity_id, str) or not _entity_is_included(
            entity_id, self._include, self._exclude
        ):
            return

        old_state: State | None = event.data.get("old_state")
        new_state: State | None = event.data.get("new_state")
        if _is_redundant_attribute_only_change(
            old_state, new_state, self._attribute_policy
        ):
            return

        record = _to_raw_event(event, entity_id, self._attribute_policy)
        try:
            self._queue.put_nowait(record)
            return
        except asyncio.QueueFull:
            pass

        # Preserve the newest live state while keeping memory bounded.
        try:
            self._queue.get_nowait()
            self._queue.task_done()
        except asyncio.QueueEmpty:
            pass
        self._queue.put_nowait(record)
        self._dropped_since_log += 1
        self._stats["queue_dropped"] += 1

        now = time.monotonic()
        if now - self._last_drop_log >= 60:
            _LOGGER.warning(
                "Oracle state exporter queue is full; dropped %s older state "
                "change(s). The Oracle history may have gaps",
                self._dropped_since_log,
            )
            self._dropped_since_log = 0
            self._last_drop_log = now
            self._schedule_save_stats()

    async def _take_batch(self) -> None:
        """Wait for a row, then gather a batch into _active_batch."""
        self._active_batch = [await self._queue.get()]
        deadline = asyncio.get_running_loop().time() + FLUSH_INTERVAL_SECONDS

        while len(self._active_batch) < MAX_BATCH_SIZE:
            timeout = deadline - asyncio.get_running_loop().time()
            if timeout <= 0:
                break
            try:
                self._active_batch.append(
                    await asyncio.wait_for(self._queue.get(), timeout)
                )
            except TimeoutError:
                break

    def _flush_batch_sync(
        self,
        raw_batch: list[RawStateEvent],
        call_timeout_ms: int = CALL_TIMEOUT_MS,
    ) -> BatchWriteResult:
        """Serialize and write a batch in the executor, with single-row fallback."""
        bind_rows = [
            _raw_to_record(raw, self._attribute_policy).as_bind_values()
            for raw in raw_batch
        ]
        try:
            self._writer.write_batch(
                self.config, bind_rows, call_timeout_ms=call_timeout_ms
            )
            return BatchWriteResult(
                rows_written=len(bind_rows),
                rows_lost=0,
                failure_rows_written=0,
            )
        except Exception as error:  # noqa: BLE001 - classify below
            ora_code = _oracle_error_code(error)
            is_row_error = ora_code in ROW_LEVEL_ORACLE_CODES or isinstance(
                error, (ValueError, TypeError)
            )
            if not is_row_error:
                raise

            _LOGGER.warning(
                "Oracle batch write hit row-level error%s; falling back to "
                "single-row inserts for %s row(s)",
                _safe_oracle_code(error),
                len(bind_rows),
            )
            written = 0
            lost = 0
            failure_rows = 0
            for row in bind_rows:
                try:
                    self._writer.write_single(
                        self.config, row, call_timeout_ms=call_timeout_ms
                    )
                    written += 1
                except Exception as row_error:  # noqa: BLE001
                    lost += 1
                    _LOGGER.warning(
                        "Oracle single-row insert failed%s; recording synthetic "
                        "failure event",
                        _safe_oracle_code(row_error),
                    )
                    try:
                        self._writer.write_single(
                            self.config,
                            _synthetic_failure_row(row, row_error),
                            call_timeout_ms=call_timeout_ms,
                        )
                        failure_rows += 1
                    except Exception as failure_error:  # noqa: BLE001
                        _LOGGER.error(
                            "Could not write synthetic failure event to Oracle%s",
                            _safe_oracle_code(failure_error),
                        )

            return BatchWriteResult(
                rows_written=written,
                rows_lost=lost,
                failure_rows_written=failure_rows,
            )

    def _record_batch_result(self, result: BatchWriteResult) -> None:
        """Update aggregate stats after a completed batch or fallback."""
        self._stats["batches_succeeded"] += 1
        self._stats["rows_written"] += result.rows_written
        self._stats["rows_lost"] += result.rows_lost
        self._stats["failure_rows_written"] += result.failure_rows_written
        self._stats["last_success_at"] = _utc_now()
        self._schedule_save_stats()

    async def _async_write_loop(self) -> None:
        """Drain batches with circuit-breaker backoff and error classification."""
        while True:
            await self._take_batch()
            batch = self._active_batch

            try:
                result = await self.hass.async_add_executor_job(
                    self._flush_batch_sync, batch
                )
            except Exception as error:  # noqa: BLE001 - classified below
                ora_code = _oracle_error_code(error)
                self._consecutive_failures += 1
                self._stats["batches_failed"] += 1
                self._stats["rows_lost"] += len(batch)
                self._stats["last_failure_at"] = _utc_now()
                self._stats["last_oracle_code"] = ora_code

                for _record in batch:
                    self._queue.task_done()
                self._active_batch = []

                if ora_code in NON_RETRYABLE_ORACLE_CODES:
                    self._permanent_error = True
                    self._schedule_save_stats()
                    _LOGGER.error(
                        "Oracle write stopped due to non-retryable error%s; "
                        "discarded %s state change(s). Resolve the database "
                        "issue (credentials, quota, or schema)",
                        _safe_oracle_code(error),
                        len(batch),
                    )
                    ir.async_create_issue(
                        self.hass,
                        DOMAIN,
                        REPAIR_ISSUE_ID_PERMANENT_ERROR,
                        is_fixable=False,
                        severity=ir.IssueSeverity.ERROR,
                        translation_key=REPAIR_ISSUE_ID_PERMANENT_ERROR,
                        translation_placeholders={
                            "ora_code": f"ORA-{ora_code:05d}",
                        },
                    )
                    await asyncio.sleep(CIRCUIT_BREAKER_DELAYS_SECONDS[-1])
                else:
                    self._stats["retry_attempts"] += 1
                    self._schedule_save_stats()
                    delay_idx = min(
                        self._consecutive_failures - 1,
                        len(CIRCUIT_BREAKER_DELAYS_SECONDS) - 1,
                    )
                    delay = CIRCUIT_BREAKER_DELAYS_SECONDS[delay_idx]
                    _LOGGER.warning(
                        "Oracle write failed%s; discarded %s state change(s). "
                        "Backing off for %s seconds",
                        _safe_oracle_code(error),
                        len(batch),
                        delay,
                    )
                    await asyncio.sleep(delay)
                continue

            if self._consecutive_failures > 0 or self._permanent_error:
                self._consecutive_failures = 0
                self._permanent_error = False
                ir.async_delete_issue(
                    self.hass, DOMAIN, REPAIR_ISSUE_ID_PERMANENT_ERROR
                )

            self._record_batch_result(result)
            for _record in batch:
                self._queue.task_done()
            self._active_batch = []
