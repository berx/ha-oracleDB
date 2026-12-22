"""State event listener and bounded asynchronous batch writer."""

from __future__ import annotations

import asyncio
import fnmatch
import itertools
import json
import logging
import math
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import (
    ATTRIBUTE_POLICY_ALL,
    ATTRIBUTE_POLICY_NONE,
    ATTRIBUTE_POLICY_SAFE,
    CONF_ATTRIBUTE_POLICY,
    CONF_EXCLUDE,
    CONF_INCLUDE,
    DATABASE_SCHEMA_VERSION,
    DIAGNOSTICS_SAVE_INTERVAL_SECONDS,
    DIAGNOSTICS_STORAGE_VERSION,
    DOMAIN,
    FLUSH_INTERVAL_SECONDS,
    INTEGRATION_VERSION,
    MAX_ATTRIBUTE_BYTES,
    MAX_BATCH_SIZE,
    MAX_QUEUED_EVENTS,
    MAX_WRITE_ATTEMPTS,
    RETRY_DELAYS_SECONDS,
    SAFE_ATTRIBUTE_KEYS,
)
from .db import write_batch

_LOGGER = logging.getLogger(__name__)
_MAX_ATTRIBUTE_NODES = 256
_MAX_ATTRIBUTE_ITEMS = 64
_MAX_ATTRIBUTE_STRING_CHARS = 512
_MAX_ATTRIBUTE_DEPTH = 8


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
        """Return driver bind values for this event."""
        return {
            "event_id": self.event_id,
            "event_time": self.event_time,
            "entity_id": self.entity_id,
            "old_state": self.old_state,
            "new_state": self.new_state,
            "numeric_state": self.numeric_state,
            "attributes": self.attributes,
            "attributes_truncated": self.attributes_truncated,
        }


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


def _attributes_for(
    state: State | None, policy: str
) -> tuple[dict[str, Any], int]:
    """Filter and bound attributes, recording when the all policy is capped."""
    if state is None or policy == ATTRIBUTE_POLICY_NONE:
        return {}, 0

    source = state.attributes
    if not isinstance(source, Mapping):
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


def _numeric_state(state: State | None) -> Decimal | None:
    """Parse finite numeric state strings while retaining the original string."""
    if state is None:
        return None
    try:
        value = Decimal(state.state)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value == 0:
        return value if value == 0 else None
    if len(value.as_tuple().digits) > 38 or not -130 <= value.adjusted() <= 125:
        return None
    return value


def _to_record(event: Event, entity_id: str, policy: str) -> StateChange:
    """Extract a state event without retaining the full Home Assistant objects."""
    old_state: State | None = event.data.get("old_state")
    new_state: State | None = event.data.get("new_state")
    timestamp: datetime = event.time_fired
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    else:
        timestamp = timestamp.astimezone(timezone.utc)

    attributes, truncated = _attributes_for(new_state, policy)
    return StateChange(
        event_id=str(uuid.uuid4()),
        event_time=timestamp,
        entity_id=entity_id,
        old_state=old_state.state if old_state is not None else None,
        new_state=new_state.state if new_state is not None else None,
        numeric_state=_numeric_state(new_state),
        attributes=attributes,
        attributes_truncated=truncated,
    )


def _safe_oracle_code(error: Exception) -> str:
    """Extract only an Oracle numeric error code, never its message or DSN."""
    try:
        driver_error = error.args[0]
        code = getattr(driver_error, "code", None)
    except (IndexError, TypeError):
        return ""
    if isinstance(code, int):
        return f" (ORA-{code:05d})"
    return ""


def _oracle_error_code(error: Exception) -> int | None:
    """Return an Oracle numeric code without retaining its message."""
    try:
        code = getattr(error.args[0], "code", None)
    except (IndexError, TypeError):
        return None
    return code if isinstance(code, int) else None


def _utc_now() -> str:
    """Return a JSON-safe UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


class OracleStateExporter:
    """Listen for state changes and write them from a background task."""

    def __init__(
        self, hass: HomeAssistant, config: Mapping[str, Any], entry_id: str
    ) -> None:
        self.hass = hass
        self.config = dict(config)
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

        self._queue: asyncio.Queue[StateChange] = asyncio.Queue(
            maxsize=MAX_QUEUED_EVENTS
        )
        self._unsubscribe: Any = None
        self._writer_task: asyncio.Task[None] | None = None
        self._inflight_count = 0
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
        """Remove the listener and cancel the writer without blocking the loop."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

        task = self._writer_task
        pending_at_stop = self._queue.qsize() + self._inflight_count
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            self._writer_task = None

        self._stats["shutdown_pending"] += pending_at_stop

        if pending_at_stop:
            _LOGGER.warning(
                "Oracle state exporter stopped with up to %s queued or in-flight "
                "state changes; some may not have reached Oracle",
                pending_at_stop,
            )
        else:
            _LOGGER.debug("Oracle state exporter stopped")

        await self._async_save_stats()

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Return persisted counters plus current bounded queue state."""
        return {
            **self._stats,
            "running": self._writer_task is not None
            and not self._writer_task.done(),
            "queue_size": self._queue.qsize(),
            "queue_limit": MAX_QUEUED_EVENTS,
            "inflight_rows": self._inflight_count,
        }

    def _restore_stats(self, saved_stats: dict[str, Any]) -> None:
        """Restore only fields and types owned by this integration."""
        for key in (
            "batches_succeeded",
            "rows_written",
            "batches_failed",
            "rows_lost",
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
        self._stats_store.async_delay_save(
            self._stats_snapshot, 2
        )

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

        record = _to_record(event, entity_id, self._attribute_policy)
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

    async def _take_batch(self) -> list[StateChange]:
        """Wait for a row, then gather a batch until its deadline or size limit."""
        batch = [await self._queue.get()]
        deadline = asyncio.get_running_loop().time() + FLUSH_INTERVAL_SECONDS

        while len(batch) < MAX_BATCH_SIZE:
            timeout = deadline - asyncio.get_running_loop().time()
            if timeout <= 0:
                break
            try:
                batch.append(await asyncio.wait_for(self._queue.get(), timeout))
            except TimeoutError:
                break
        return batch

    async def _async_write_loop(self) -> None:
        """Drain and retry batches, keeping blocking Oracle work off-loop."""
        while True:
            batch = await self._take_batch()
            self._inflight_count = len(batch)
            bind_rows = [record.as_bind_values() for record in batch]

            for attempt in range(MAX_WRITE_ATTEMPTS):
                try:
                    await self.hass.async_add_executor_job(
                        write_batch, self.config, bind_rows
                    )
                    self._stats["batches_succeeded"] += 1
                    self._stats["rows_written"] += len(batch)
                    self._stats["last_success_at"] = _utc_now()
                    self._schedule_save_stats()
                    break
                except Exception as error:  # noqa: BLE001 - database errors are transient
                    if attempt + 1 == MAX_WRITE_ATTEMPTS:
                        code = _safe_oracle_code(error)
                        self._stats["batches_failed"] += 1
                        self._stats["rows_lost"] += len(batch)
                        self._stats["last_failure_at"] = _utc_now()
                        self._stats["last_oracle_code"] = _oracle_error_code(error)
                        self._schedule_save_stats()
                        _LOGGER.error(
                            "Oracle write failed after %s attempts; discarded %s "
                            "state change(s). Check the connection, schema, and "
                            "database quota%s. The Oracle history may have gaps",
                            MAX_WRITE_ATTEMPTS,
                            len(batch),
                            code,
                        )
                    else:
                        self._stats["retry_attempts"] += 1
                        await asyncio.sleep(RETRY_DELAYS_SECONDS[attempt])

            for _record in batch:
                self._queue.task_done()
            self._inflight_count = 0
