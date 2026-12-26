from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import batched
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Any, Protocol, cast
from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from redis.exceptions import NoPermissionError, RedisError

from relayna.api import EVENTS_FEED_ROUTE_ID, CapabilityDocument, sse_response
from relayna.observability import (
    RelaynaServiceEvent,
    RelaynaServiceEventFeedResponse,
    ServiceEventSourceKind,
    StudioEventIngestMethod,
)

from ._coerce_text import _normalize_string as _normalize_string
from ._diagnostic_observations import _record
from .registry import OutboundUrlPolicyError as OutboundUrlPolicyError
from .registry import (
    ServiceNotFoundError,
    ServiceRecord,
    ServiceRegistryService,
    ServiceStatus,
    StudioOutboundUrlPolicy,
    _validate_service_url,
)

if TYPE_CHECKING:
    from .search import StudioSearchIndexer

LOGGER = logging.getLogger(__name__)
_REPLAY_BATCH_SIZE = 128
_PULL_WORKERS = 16
_PULL_PER_ORIGIN = 4


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _parse_timestamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _timestamp_key(value: str | None) -> tuple[int, datetime]:
    parsed = _parse_timestamp(value)
    if parsed is None:
        return (0, datetime.min.replace(tzinfo=UTC))
    return (1, parsed)


def _decode_optional(value: str | bytes | None) -> str | None:
    return value.decode() if isinstance(value, bytes) else value


def _parse_required_timestamp(value: str | None, *, field_name: str) -> datetime | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    parsed = _parse_timestamp(normalized)
    if parsed is None:
        raise ValueError(f"{field_name} must be a valid ISO-8601 timestamp")
    return parsed


def _event_filter_timestamp(item: StudioControlPlaneEvent) -> datetime:
    return _parse_timestamp(item.timestamp) or _parse_timestamp(item.ingested_at) or datetime.min.replace(tzinfo=UTC)


class StudioEventEnvelope(BaseModel):
    service_id: str = Field(min_length=1)
    ingest_method: StudioEventIngestMethod
    event: RelaynaServiceEvent


class StudioEventIngestRequest(BaseModel):
    events: list[StudioEventEnvelope] = Field(default_factory=list)


class StudioEventIngestResponse(BaseModel):
    inserted: int = 0
    duplicate: int = 0
    invalid: int = 0


class StudioControlPlaneEvent(BaseModel):
    service_id: str
    ingest_method: StudioEventIngestMethod
    ingested_at: str
    dedupe_key: str
    out_of_order: bool = False
    task_id: str
    event_type: str
    source_kind: ServiceEventSourceKind
    component: str | None = None
    timestamp: str | None = None
    event_id: str | None = None
    correlation_id: str | None = None
    parent_task_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


def _normalize_event(envelope: StudioEventEnvelope, dedupe_key: str, *, out_of_order: bool) -> StudioControlPlaneEvent:
    event = envelope.event
    return StudioControlPlaneEvent(
        service_id=envelope.service_id,
        ingest_method=envelope.ingest_method,
        ingested_at=_utcnow().isoformat(),
        dedupe_key=dedupe_key,
        out_of_order=out_of_order,
        task_id=event.task_id,
        event_type=event.event_type,
        source_kind=event.source_kind,
        component=event.component,
        timestamp=event.timestamp,
        event_id=event.event_id,
        correlation_id=event.correlation_id,
        parent_task_id=event.parent_task_id,
        payload=event.payload,
    )


class StudioEventListResponse(BaseModel):
    count: int
    items: list[StudioControlPlaneEvent] = Field(default_factory=list)
    next_cursor: str | None = None


class StudioServiceActivitySnapshot(BaseModel):
    service_id: str
    latest_status_event_at: str | None = None
    latest_observation_event_at: str | None = None
    latest_ingested_at: str | None = None


class StudioEventStore(Protocol):
    async def insert_event(self, envelope: StudioEventEnvelope) -> bool: ...

    async def list_service_events(
        self,
        service_id: str,
        *,
        task_id: str | None = None,
        source_kind: ServiceEventSourceKind | None = None,
        event_type: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        before: str | None = None,
        limit: int = 100,
    ) -> StudioEventListResponse: ...

    async def list_task_events(
        self,
        service_id: str,
        task_id: str,
        *,
        before: str | None = None,
        limit: int = 100,
    ) -> StudioEventListResponse: ...

    async def get_pull_cursor(self, service_id: str) -> str | None: ...

    async def set_pull_cursor(self, service_id: str, cursor: str) -> None: ...

    async def get_service_activity_snapshot(self, service_id: str) -> StudioServiceActivitySnapshot: ...

    def service_channel(self, service_id: str) -> str: ...

    def task_channel(self, service_id: str, task_id: str) -> str: ...


def _task_key_part(service_id: str, task_id: str) -> str:
    # Every legacy pair contains a colon. Use a colon-free representation only
    # for ambiguous pairs so existing unambiguous keys and channels still work.
    if ":" in service_id or ":" in task_id:
        return f"{quote(service_id, safe='')}|{quote(task_id, safe='')}"
    return f"{service_id}:{task_id}"


class RedisStudioEventStore:
    def __init__(
        self,
        redis: Any,
        *,
        prefix: str = "studio:events",
        ttl_seconds: int | None = 86400,
        history_maxlen: int = 5000,
    ) -> None:
        self.redis = redis
        self.prefix = prefix
        self.ttl_seconds = ttl_seconds
        self.history_maxlen = history_maxlen

    def event_key(self, dedupe_key: str) -> str:
        return f"{self.prefix}:event:{dedupe_key}"

    def service_history_key(self, service_id: str) -> str:
        return f"{self.prefix}:service:{service_id}:history"

    def task_history_key(self, service_id: str, task_id: str) -> str:
        return f"{self.prefix}:task:{_task_key_part(service_id, task_id)}:history"

    def task_latest_timestamp_key(self, service_id: str, task_id: str) -> str:
        return f"{self.prefix}:task:{_task_key_part(service_id, task_id)}:latest-timestamp"

    def service_latest_status_timestamp_key(self, service_id: str) -> str:
        return f"{self.prefix}:service:{service_id}:latest-status-timestamp"

    def service_latest_observation_timestamp_key(self, service_id: str) -> str:
        return f"{self.prefix}:service:{service_id}:latest-observation-timestamp"

    def service_latest_ingested_timestamp_key(self, service_id: str) -> str:
        return f"{self.prefix}:service:{service_id}:latest-ingested-timestamp"

    def pull_cursor_key(self, service_id: str) -> str:
        return f"{self.prefix}:pull-cursor:{service_id}"

    def service_channel(self, service_id: str) -> str:
        return f"{self.prefix}:channel:service:{service_id}"

    def task_channel(self, service_id: str, task_id: str) -> str:
        return f"{self.prefix}:channel:task:{_task_key_part(service_id, task_id)}"

    async def _replay_task_evidence(self, envelopes: Iterable[StudioEventEnvelope]) -> None:
        for batch in batched(envelopes, _REPLAY_BATCH_SIZE):
            # Check only key lifetimes. Reading the payloads here would transfer history twice.
            pipe = self.redis.pipeline(transaction=False)
            for envelope in batch:
                pipe.pttl(self.event_key(_event_dedupe_key(envelope.service_id, envelope.event)))
            started = monotonic()
            try:
                lifetimes = await pipe.execute()
            except NoPermissionError:
                # Redis ACLs that predate this optimization may only allow the original commands.
                lifetimes = [-2] * len(batch)
            for envelope, ttl_ms in zip(batch, lifetimes, strict=True):
                # -1 is persistent, -2 is absent. Earlier inserts may outlast a short TTL.
                if ttl_ms != -1 and ttl_ms <= (monotonic() - started) * 1000:
                    await self.insert_event(envelope)

    async def insert_event(self, envelope: StudioEventEnvelope) -> bool:
        event = envelope.event
        dedupe_key = _event_dedupe_key(envelope.service_id, event)
        service_id = envelope.service_id
        event_key = self.event_key(dedupe_key)
        task_timestamp = self.task_latest_timestamp_key(service_id, event.task_id)
        service_timestamp = (
            self.service_latest_status_timestamp_key(service_id)
            if event.source_kind == ServiceEventSourceKind.STATUS
            else self.service_latest_observation_timestamp_key(service_id)
        )
        keys = [event_key, task_timestamp, service_timestamp]

        async def insert(pipe: Any) -> bool:
            existing, task_latest, service_latest = await pipe.mget(keys)
            if existing is not None:
                return False
            latest = _decode_optional(task_latest)
            if latest is None and (":" in service_id or ":" in event.task_id):
                # The old timestamp alone cannot identify its owner.
                legacy = f"{self.prefix}:task:{service_id}:{event.task_id}:history"
                latest = max(
                    (
                        item.timestamp
                        for item in await self._load_history(legacy, client=pipe)
                        if item.service_id == service_id and item.task_id == event.task_id
                    ),
                    key=_timestamp_key,
                    default=None,
                )
            out_of_order = (
                latest is not None
                and event.timestamp is not None
                and _timestamp_key(event.timestamp) < _timestamp_key(latest)
            )
            normalized = _normalize_event(envelope, dedupe_key, out_of_order=out_of_order)
            serialized = normalized.model_dump_json()

            def save(key: str, value: str) -> None:
                pipe.set(key, value)
                if self.ttl_seconds:
                    pipe.expire(key, self.ttl_seconds)

            # WATCH retries competing inserts. No payload is visible to replay
            # or deduplication until EXEC also commits history and publication.
            pipe.multi()
            save(event_key, serialized)
            for key in (self.service_history_key(service_id), self.task_history_key(service_id, event.task_id)):
                pipe.lpush(key, dedupe_key)
                pipe.ltrim(key, 0, self.history_maxlen - 1)
                if self.ttl_seconds:
                    pipe.expire(key, self.ttl_seconds)
            if event.timestamp is not None:
                if latest is None or _timestamp_key(event.timestamp) > _timestamp_key(latest):
                    save(task_timestamp, event.timestamp)
                elif task_latest is None:
                    save(task_timestamp, latest)
                if service_latest is None or _timestamp_key(event.timestamp) > _timestamp_key(
                    _decode_optional(service_latest)
                ):
                    save(service_timestamp, event.timestamp)
            save(self.service_latest_ingested_timestamp_key(service_id), normalized.ingested_at)
            pipe.publish(self.service_channel(service_id), serialized)
            pipe.publish(self.task_channel(service_id, event.task_id), serialized)
            return True

        return await self.redis.transaction(insert, *keys, value_from_callable=True)

    async def list_service_events(
        self,
        service_id: str,
        *,
        task_id: str | None = None,
        source_kind: ServiceEventSourceKind | None = None,
        event_type: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        before: str | None = None,
        limit: int = 100,
    ) -> StudioEventListResponse:
        items = await self._load_history(self.service_history_key(service_id))
        from_dt = _parse_timestamp(from_time)
        to_dt = _parse_timestamp(to_time)
        filtered = [
            item
            for item in items
            if item.service_id == service_id
            and (task_id is None or item.task_id == task_id)
            and (source_kind is None or item.source_kind == source_kind)
            and (event_type is None or item.event_type == event_type)
            and (from_dt is None or _event_filter_timestamp(item) >= from_dt)
            and (to_dt is None or _event_filter_timestamp(item) <= to_dt)
        ]
        filtered.sort(key=_event_order, reverse=True)
        return _page_events(filtered, before=before, limit=limit)

    async def list_task_events(
        self,
        service_id: str,
        task_id: str,
        *,
        before: str | None = None,
        limit: int = 100,
    ) -> StudioEventListResponse:
        key = self.task_history_key(service_id, task_id)
        items = await self._load_history(key)
        legacy = f"{self.prefix}:task:{service_id}:{task_id}:history"
        if key != legacy:
            # Old lists may contain several pairs. Apply the retention cap in
            # ingestion order across both lists before sorting for display.
            items.extend(await self._load_history(legacy))
            items.sort(key=lambda item: item.ingested_at, reverse=True)
        matching = {
            item.dedupe_key: item for item in items if item.service_id == service_id and item.task_id == task_id
        }
        retained = list(matching.values())[: self.history_maxlen]
        retained.sort(key=_event_order, reverse=True)
        return _page_events(retained, before=before, limit=limit)

    async def get_pull_cursor(self, service_id: str) -> str | None:
        value = await cast(Awaitable[str | bytes | None], self.redis.get(self.pull_cursor_key(service_id)))
        return _decode_optional(value)

    async def set_pull_cursor(self, service_id: str, cursor: str) -> None:
        await self.redis.set(self.pull_cursor_key(service_id), cursor)

    async def get_service_activity_snapshot(self, service_id: str) -> StudioServiceActivitySnapshot:
        snapshots = await self._get_service_activity_snapshots([service_id])
        return snapshots[0]

    async def _get_service_activity_snapshots(self, service_ids: list[str]) -> list[StudioServiceActivitySnapshot]:
        if not service_ids:
            return []
        keys = [
            key
            for service_id in service_ids
            for key in (
                self.service_latest_status_timestamp_key(service_id),
                self.service_latest_observation_timestamp_key(service_id),
                self.service_latest_ingested_timestamp_key(service_id),
            )
        ]
        values = await cast(Awaitable[list[str | bytes | None]], self.redis.mget(keys))
        snapshots: list[StudioServiceActivitySnapshot] = []
        for index, service_id in enumerate(service_ids):
            latest_status, latest_observation, latest_ingested = values[index * 3 : index * 3 + 3]
            snapshots.append(
                StudioServiceActivitySnapshot(
                    service_id=service_id,
                    latest_status_event_at=_decode_optional(latest_status),
                    latest_observation_event_at=_decode_optional(latest_observation),
                    latest_ingested_at=_decode_optional(latest_ingested),
                )
            )
        return snapshots

    async def _load_history(self, key: str, *, client: Any = None) -> list[StudioControlPlaneEvent]:
        client = self.redis if client is None else client
        ids = await cast(Awaitable[list[str | bytes]], client.lrange(key, 0, max(0, self.history_maxlen - 1)))
        if not ids:
            return []
        # Replaying an expired payload can leave the same cursor twice in a live history list.
        event_keys = list(
            dict.fromkeys(
                self.event_key(item_id.decode() if isinstance(item_id, bytes) else item_id) for item_id in ids
            )
        )
        payloads = await cast(Awaitable[list[str | bytes | None]], client.mget(event_keys))
        items: list[StudioControlPlaneEvent] = []
        for payload in payloads:
            if payload is None:
                continue
            try:
                items.append(StudioControlPlaneEvent.model_validate_json(payload))
            except ValidationError:
                continue
        return items


def _event_order(item: StudioControlPlaneEvent) -> tuple[tuple[int, datetime], str, str]:
    return _timestamp_key(item.timestamp), item.ingested_at, item.dedupe_key


class _PullProgress(BaseModel):
    previous: str | None
    head: str
    after: str


@dataclass(slots=True)
class StudioEventIngestService:
    registry_service: ServiceRegistryService
    event_store: StudioEventStore
    http_client: httpx.AsyncClient
    search_indexer: StudioSearchIndexer | None = None
    outbound_policy: StudioOutboundUrlPolicy | None = None
    pull_page_limit: int = 200
    pull_max_pages: int = 25
    pull_storage_slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1), repr=False)
    _local_progress: dict[str, _PullProgress] = field(default_factory=dict, init=False, repr=False)

    async def ingest_request(self, request: StudioEventIngestRequest) -> StudioEventIngestResponse:
        return await self.ingest_events(request.events)

    async def ingest_events(self, events: list[StudioEventEnvelope]) -> StudioEventIngestResponse:
        response = StudioEventIngestResponse()
        for envelope in events:
            try:
                service = await self.registry_service.get_service(envelope.service_id)
                inserted = await self.event_store.insert_event(envelope)
            except ServiceNotFoundError:
                response.invalid += 1
                continue
            if inserted:
                if self.search_indexer is not None:
                    await self.search_indexer.upsert_task_document(
                        service,
                        _normalize_event(
                            envelope, _event_dedupe_key(envelope.service_id, envelope.event), out_of_order=False
                        ),
                    )
                response.inserted += 1
            else:
                response.duplicate += 1
        return response

    async def list_service_events(
        self,
        service_id: str,
        *,
        task_id: str | None = None,
        source_kind: ServiceEventSourceKind | None = None,
        event_type: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        before: str | None = None,
        limit: int = 100,
    ) -> StudioEventListResponse:
        await self.registry_service.get_service(service_id)
        return await self.event_store.list_service_events(
            service_id,
            task_id=task_id,
            source_kind=source_kind,
            event_type=event_type,
            from_time=from_time,
            to_time=to_time,
            before=before,
            limit=limit,
        )

    async def list_task_events(
        self,
        service_id: str,
        task_id: str,
        *,
        before: str | None = None,
        limit: int = 100,
    ) -> StudioEventListResponse:
        await self.registry_service.get_service(service_id)
        return await self.event_store.list_task_events(service_id, task_id, before=before, limit=limit)

    async def sync_registered_services(self) -> None:
        by_origin: defaultdict[tuple[str, bytes] | None, deque[ServiceRecord]] = defaultdict(deque)
        for service in await self.registry_service.list_services():
            if service.status != ServiceStatus.HEALTHY or not _supports_events_feed(service):
                continue
            try:
                url = httpx.URL(service.base_url)
                origin = (url.scheme, url.netloc)
            except (httpx.InvalidURL, ValueError):
                # Let sync_service record the individual failure as usual.
                origin = None
            by_origin[origin].append(service)

        # Each reference grants one worker a turn at this origin. Rotate turns
        # so workers never wait behind a saturated gateway with other work ready.
        pending = deque(queue for turn in range(_PULL_PER_ORIGIN) for queue in by_origin.values() if len(queue) > turn)

        async def pull() -> None:
            while pending:
                queue = pending.popleft()
                if not queue:
                    continue
                service = queue.popleft()
                try:
                    await self.sync_service(service)
                except Exception:
                    pass
                if queue:
                    pending.append(queue)

        async with asyncio.TaskGroup() as group:
            workers = [group.create_task(pull()) for _ in range(min(_PULL_WORKERS, len(pending)))]
            # Surface individual cancellation, which TaskGroup otherwise ignores.
            # Only the group cancels and drains siblings before coordinator unlock.
            for completed in asyncio.as_completed(workers):
                await completed

    async def sync_service(self, service: ServiceRecord) -> None:
        try:
            await self._sync_service(service)
        except Exception:
            await _record(
                getattr(self.event_store, "redis", None),
                getattr(self.event_store, "prefix", "studio:events"),
                f"pull:{service.service_id}",
                succeeded=False,
            )
            raise
        await _record(
            getattr(self.event_store, "redis", None),
            getattr(self.event_store, "prefix", "studio:events"),
            f"pull:{service.service_id}",
            succeeded=True,
        )

    async def _sync_service(self, service: ServiceRecord) -> None:
        self._validate_service_base_url(service)
        async with self.pull_storage_slots:
            stored_cursor = await self.event_store.get_pull_cursor(service.service_id)
        # This continuation is disposable. Losing it restarts the walk from
        # the head without changing the authoritative (possibly PostgreSQL) cursor.
        redis = getattr(self.event_store, "redis", None)
        progress_key = f"{getattr(self.event_store, 'prefix', 'studio:events')}:pull-progress:{service.service_id}"
        progress = self._local_progress.get(service.service_id)
        if redis is not None:
            try:
                raw = await redis.get(progress_key)
                progress = _PullProgress.model_validate_json(raw) if raw is not None else None
            except (RedisError, ValidationError):
                LOGGER.warning("Could not read pull progress for %s. Restarting from the head.", service.service_id)
        if progress is not None and progress.previous != stored_cursor:
            progress = None
        if progress is None and stored_cursor is not None:
            probe_response = await self.http_client.get(
                f"{service.base_url.rstrip('/')}/events/feed",
                params={"limit": 1},
            )
            probe_response.raise_for_status()
            probe = RelaynaServiceEventFeedResponse.model_validate(probe_response.json())
            if not probe.items or probe.items[0].cursor == stored_cursor:
                return

        newest_cursor = progress.head if progress else None
        next_after = progress.after if progress else None
        for _ in range(self.pull_max_pages):
            response = await self.http_client.get(
                f"{service.base_url.rstrip('/')}/events/feed",
                params={"limit": self.pull_page_limit, **({"after": next_after} if next_after is not None else {})},
            )
            response.raise_for_status()
            payload = RelaynaServiceEventFeedResponse.model_validate(response.json())
            if payload.items and newest_cursor is None:
                newest_cursor = payload.items[0].cursor
            batch: list[StudioEventEnvelope] = []
            encountered_existing = False
            for item in payload.items:
                if stored_cursor is not None and item.cursor == stored_cursor:
                    encountered_existing = True
                    break
                batch.append(
                    StudioEventEnvelope(
                        service_id=service.service_id,
                        ingest_method=StudioEventIngestMethod.PULL,
                        event=item,
                    )
                )
            if batch:
                async with self.pull_storage_slots:
                    if (await self.ingest_events(batch)).invalid:
                        raise RuntimeError("Service disappeared during event ingestion")
            if encountered_existing or payload.next_cursor is None:
                if newest_cursor is not None:
                    async with self.pull_storage_slots:
                        await self.event_store.set_pull_cursor(service.service_id, newest_cursor)
                if progress is not None:
                    if redis is None:
                        self._local_progress.pop(service.service_id, None)
                    else:
                        await redis.delete(progress_key)
                return
            if not payload.items or payload.next_cursor == next_after:
                raise RuntimeError("Event feed continuation did not advance")
            next_after = payload.next_cursor

        if newest_cursor is not None and next_after is not None:
            pending = _PullProgress(previous=stored_cursor, head=newest_cursor, after=next_after)
            if redis is None:
                self._local_progress[service.service_id] = pending
            else:
                await redis.set(progress_key, pending.model_dump_json(), ex=86400)

    def _validate_service_base_url(self, service: ServiceRecord) -> None:
        _validate_service_url(service, self.outbound_policy or StudioOutboundUrlPolicy())


@dataclass(slots=True)
class StudioPullSyncWorker:
    ingest_service: StudioEventIngestService
    interval_seconds: float = 5.0
    coordinator: Any | None = None
    _stopped: asyncio.Event = field(default_factory=asyncio.Event, init=False, repr=False)

    def stop(self) -> None:
        self._stopped.set()

    async def run_forever(self) -> None:
        while not self._stopped.is_set():
            try:
                if self.coordinator is None:
                    await self.ingest_service.sync_registered_services()
                else:
                    async with self.coordinator.try_lock("studio-pull-sync") as acquired:
                        if acquired:
                            await self.ingest_service.sync_registered_services()
            except Exception:
                LOGGER.exception("Studio pull-sync iteration failed.")
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                continue


class StudioEventStream:
    def __init__(self, *, event_store: Any, keepalive_interval_seconds: float | None = 15.0) -> None:
        self._event_store = event_store
        self._keepalive_interval_seconds = keepalive_interval_seconds

    def stream_service(self, service_id: str) -> AsyncIterator[bytes]:
        return self._stream(self._event_store.service_channel(service_id), service_id=service_id)

    def stream_task(self, service_id: str, task_id: str) -> AsyncIterator[bytes]:
        channels = [self._event_store.task_channel(service_id, task_id)]
        if ":" in service_id or ":" in task_id:
            # Rolling upgrades and previously queued PostgreSQL outbox rows.
            channels.append(f"{self._event_store.prefix}:channel:task:{service_id}:{task_id}")
        return self._stream(*channels, service_id=service_id, task_id=task_id)

    async def _stream(self, *channels: str, service_id: str, task_id: str | None = None) -> AsyncIterator[bytes]:
        pubsub = self._event_store.redis.pubsub()
        try:
            await pubsub.subscribe(*channels)
            iterator = pubsub.listen().__aiter__()
            # subscribe() sends one command. Redis acknowledges each channel in order.
            for channel in channels:
                reply = await anext(iterator)
                if reply.get("type") != "subscribe" or _decode_optional(reply.get("channel")) != channel:
                    raise RuntimeError("Redis did not confirm the event subscription")
            yield b"event: ready\ndata: {}\n\n"
            while True:
                message = await self._next_message(pubsub, iterator)
                if message is None:
                    yield b": keepalive\n\n"
                    continue
                if message.get("type") != "message":
                    continue
                data_raw = message.get("data")
                if not data_raw:
                    continue
                try:
                    payload = StudioControlPlaneEvent.model_validate_json(data_raw)
                except ValidationError:
                    continue
                if payload.service_id != service_id or (task_id is not None and payload.task_id != task_id):
                    continue
                yield _sse_event(payload)
        finally:
            await pubsub.unsubscribe(*channels)
            await pubsub.close()

    async def _next_message(self, pubsub: Any, iterator: AsyncIterator[dict[str, Any]]) -> dict[str, Any] | None:
        if self._keepalive_interval_seconds is None:
            return await anext(iterator)

        get_message = getattr(pubsub, "get_message", None)
        if callable(get_message):
            try:
                return await get_message(timeout=self._keepalive_interval_seconds)
            except AttributeError:
                pass

        try:
            return await asyncio.wait_for(anext(iterator), timeout=self._keepalive_interval_seconds)
        except TimeoutError:
            return None


def create_studio_events_router(
    *,
    ingest_service: StudioEventIngestService,
    event_stream: StudioEventStream,
    prefix: str = "/studio",
    push_ingest_enabled: bool = False,
) -> APIRouter:
    router = APIRouter()

    @router.post(f"{prefix}/ingest/events", response_model=StudioEventIngestResponse)
    async def ingest_events(request: StudioEventIngestRequest) -> StudioEventIngestResponse:
        if not push_ingest_enabled:
            raise HTTPException(status_code=403, detail="Push event ingest is disabled.")
        return await ingest_service.ingest_request(request)

    @router.get(f"{prefix}/services/{{service_id}}/events", response_model=StudioEventListResponse)
    async def service_events(
        service_id: str,
        task_id: Annotated[str | None, Query()] = None,
        source_kind: Annotated[ServiceEventSourceKind | None, Query()] = None,
        event_type: Annotated[str | None, Query()] = None,
        from_time: Annotated[str | None, Query(alias="from")] = None,
        to_time: Annotated[str | None, Query(alias="to")] = None,
        before: Annotated[str | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> StudioEventListResponse:
        try:
            normalized_from = from_time.strip() if from_time else None
            normalized_to = to_time.strip() if to_time else None
            parsed_from = _parse_required_timestamp(normalized_from, field_name="from")
            parsed_to = _parse_required_timestamp(normalized_to, field_name="to")
            if parsed_from is not None and parsed_to is not None and parsed_from > parsed_to:
                raise HTTPException(status_code=422, detail="from must be earlier than or equal to to")
            return await ingest_service.list_service_events(
                service_id,
                task_id=task_id,
                source_kind=source_kind,
                event_type=event_type,
                from_time=normalized_from,
                to_time=normalized_to,
                before=before,
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get(f"{prefix}/tasks/{{service_id}}/{{task_id}}/events", response_model=StudioEventListResponse)
    async def task_events(
        service_id: str,
        task_id: str,
        before: Annotated[str | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> StudioEventListResponse:
        try:
            return await ingest_service.list_task_events(service_id, task_id, before=before, limit=limit)
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get(f"{prefix}/services/{{service_id}}/events/stream")
    async def service_events_stream(service_id: str) -> StreamingResponse:
        try:
            await ingest_service.registry_service.get_service(service_id)
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return sse_response(event_stream.stream_service(service_id))

    @router.get(f"{prefix}/tasks/{{service_id}}/{{task_id}}/events/stream")
    async def task_events_stream(service_id: str, task_id: str) -> StreamingResponse:
        try:
            await ingest_service.registry_service.get_service(service_id)
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return sse_response(event_stream.stream_task(service_id, task_id))

    return router


def _event_dedupe_key(service_id: str, event: RelaynaServiceEvent) -> str:
    if event.event_id is not None:
        return f"{service_id}:{event.source_kind}:{event.event_id}"
    payload = json.dumps(
        {
            "service_id": service_id,
            "source_kind": event.source_kind,
            "task_id": event.task_id,
            "event_type": event.event_type,
            "timestamp": event.timestamp,
            "payload": event.payload,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    token = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"{service_id}:{event.source_kind}:{event.cursor}:{token}"


def _page_events(items: list[StudioControlPlaneEvent], *, before: str | None, limit: int) -> StudioEventListResponse:
    start_index = 0
    if before is not None:
        for index, item in enumerate(items):
            if item.dedupe_key == before:
                start_index = index + 1
                break
    page = items[start_index : start_index + max(1, limit)]
    next_cursor = page[-1].dedupe_key if start_index + len(page) < len(items) and page else None
    return StudioEventListResponse(count=len(page), items=page, next_cursor=next_cursor)


def _supports_events_feed(service: ServiceRecord) -> bool:
    if not service.capabilities:
        return False
    try:
        document = CapabilityDocument.model_validate(service.capabilities)
    except ValidationError:
        return False
    if document.service_metadata.compatibility != "capabilities_v1":
        return False
    return EVENTS_FEED_ROUTE_ID in document.supported_routes


def _sse_event(payload: StudioControlPlaneEvent) -> bytes:
    lines = [f"id: {payload.dedupe_key}", "event: event", f"data: {payload.model_dump_json()}"]
    return ("\n".join(lines) + "\n\n").encode()


__all__ = [
    "RedisStudioEventStore",
    "StudioControlPlaneEvent",
    "StudioEventEnvelope",
    "StudioEventIngestRequest",
    "StudioEventIngestResponse",
    "StudioEventIngestService",
    "StudioEventListResponse",
    "StudioServiceActivitySnapshot",
    "StudioEventStore",
    "StudioEventStream",
    "StudioPullSyncWorker",
    "create_studio_events_router",
]
