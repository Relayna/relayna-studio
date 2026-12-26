from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import batched
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ._coerce_text import _normalize_string
from .events import _parse_timestamp
from .identity import _task_detail_path
from .logs import (
    StudioLogConfigError,
    StudioLogEntry,
    StudioLogListResponse,
    StudioLogProviderError,
    StudioLogProviderNotConfiguredError,
    StudioLogQuery,
)
from .registry import ServiceNotFoundError, ServiceRecord, ServiceRegistryService, _decode_members

if TYPE_CHECKING:
    from .events import StudioControlPlaneEvent, StudioEventStore

_TASK_METADATA_BATCH_SIZE = 500
_LOKI_FALLBACK_SCAN_SECONDS = 10
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _normalize_text(value: str | None) -> str:
    if value is None:
        return ""
    return value.strip().lower()


def _tokenize(value: str | None) -> list[str]:
    normalized = _normalize_text(value)
    return [match.group(0) for match in _TOKEN_RE.finditer(normalized)]


def _build_prefix_tokens(value: str | None) -> set[str]:
    tokens: set[str] = set()
    for token in _tokenize(value):
        for index in range(1, len(token) + 1):
            tokens.add(token[:index])
    return tokens


def _parse_datetime(value: str | datetime | None) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    try:
        return _parse_timestamp(value)
    except OverflowError:
        return None


def _isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _time_bound(value: str | None, name: str) -> datetime | None:
    parsed = _parse_datetime(value)
    if value is not None and parsed is None:
        raise ValueError(f"Invalid '{name}' timestamp. Use an ISO 8601 datetime.")
    return parsed


def _compare_iso(left: str | None, right: str | None, *, latest: bool) -> str | None:
    left_dt = _parse_datetime(left)
    right_dt = _parse_datetime(right)
    if left_dt is None:
        return _isoformat(right_dt)
    if right_dt is None:
        return _isoformat(left_dt)
    return _isoformat((max if latest else min)(left_dt, right_dt))


def _later_iso(left: str | None, right: str | None) -> str | None:
    return _compare_iso(left, right, latest=True)


def _earlier_iso(left: str | None, right: str | None) -> str | None:
    return _compare_iso(left, right, latest=False)


def _encode_cursor(payload: dict[str, str]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str) -> dict[str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid cursor.") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid cursor.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Invalid cursor.")
    return {key: value for key, value in payload.items() if isinstance(value, str)}


class StudioTaskSearchDocument(BaseModel):
    service_id: str
    service_name: str
    environment: str
    task_id: str
    correlation_id: str | None = None
    status: str | None = None
    stage: str | None = None
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    latest_event_type: str | None = None
    latest_event_at: str | None = None
    latest_ingested_at: str | None = None
    detail_path: str
    expires_at: str | None = None
    source: Literal["loki_fallback"] | None = None

    @property
    def document_id(self) -> str:
        return _task_document_id(self.service_id, self.task_id)


class StudioTaskSearchResponse(BaseModel):
    count: int
    items: list[StudioTaskSearchDocument] = Field(default_factory=list)
    next_cursor: str | None = None


class StudioTaskSearchQuery(BaseModel):
    service_id: str | None = None
    task_id: str | None = None
    correlation_id: str | None = None
    status: str | None = None
    stage: str | None = None
    from_timestamp: str | None = None
    to_timestamp: str | None = None
    limit: int = 50
    cursor: str | None = None


class StudioServiceSearchDocument(BaseModel):
    service_id: str
    name: str
    environment: str
    tags: list[str] = Field(default_factory=list)
    status: str
    health_status: str | None = None
    base_url: str
    auth_mode: str
    last_seen_at: str | None = None


class StudioServiceSearchItem(StudioServiceSearchDocument):
    matched_fields: list[str] = Field(default_factory=list)


class StudioServiceSearchResponse(BaseModel):
    count: int
    items: list[StudioServiceSearchItem] = Field(default_factory=list)
    next_cursor: str | None = None


class StudioServiceSearchQuery(BaseModel):
    query: str | None = None
    environment: str | None = None
    status: str | None = None
    health: str | None = None
    tag: str | None = None
    limit: int = 50
    cursor: str | None = None


class StudioSearchIndexer(Protocol):
    async def upsert_service_document(self, service: ServiceRecord, *, health_status: str | None = None) -> None: ...

    async def delete_service_document(self, service_id: str) -> None: ...

    async def delete_task_documents_for_service(self, service_id: str) -> None: ...

    async def upsert_task_document(self, service: ServiceRecord, event: StudioControlPlaneEvent) -> None: ...


class StudioSearchStore(Protocol):
    async def task_index_is_empty(self) -> bool: ...

    async def get_task_document(self, document_id: str) -> StudioTaskSearchDocument | None: ...

    async def get_task_documents(self, document_ids: list[str]) -> dict[str, StudioTaskSearchDocument]: ...

    async def set_task_document(self, document: StudioTaskSearchDocument) -> None: ...

    async def delete_task_document(self, document_id: str) -> None: ...

    async def delete_task_documents(self, document_ids: list[str], *, expired_only: bool = False) -> int: ...

    async def list_task_document_ids(self) -> set[str]: ...

    async def list_task_document_ids_for_service(self, service_id: str) -> set[str]: ...

    async def list_task_document_ids_for_filter(self, field: str, value: str) -> set[str]: ...

    async def get_service_document(self, service_id: str) -> StudioServiceSearchDocument | None: ...

    async def get_service_documents(self, service_ids: list[str]) -> dict[str, StudioServiceSearchDocument]: ...

    async def set_service_document(self, document: StudioServiceSearchDocument) -> None: ...

    async def delete_service_document(self, service_id: str) -> None: ...

    async def list_service_document_ids(self) -> set[str]: ...

    async def list_service_document_ids_for_filter(self, field: str, value: str) -> set[str]: ...

    async def list_service_document_ids_for_token(self, token: str) -> set[str]: ...


class StudioTaskSearchLogQuery(Protocol):
    async def query_service_logs(self, service_id: str, query: StudioLogQuery) -> StudioLogListResponse: ...


class RedisStudioSearchStore:
    def __init__(self, redis: Any, *, prefix: str = "studio:search") -> None:
        self._redis = redis
        self._prefix = prefix

    async def task_index_is_empty(self) -> bool:
        return not bool(await self.list_task_document_ids())

    async def get_task_document(self, document_id: str) -> StudioTaskSearchDocument | None:
        payload = await cast(Awaitable[str | bytes | None], self._redis.get(self._task_doc_key(document_id)))
        if payload is None:
            return None
        return StudioTaskSearchDocument.model_validate_json(payload)

    async def get_task_documents(self, document_ids: list[str]) -> dict[str, StudioTaskSearchDocument]:
        if not document_ids:
            return {}
        payloads = await self._redis.mget([self._task_doc_key(document_id) for document_id in document_ids])
        return {
            document_id: StudioTaskSearchDocument.model_validate_json(payload)
            for document_id, payload in zip(document_ids, payloads, strict=True)
            if payload is not None
        }

    async def set_task_document(self, document: StudioTaskSearchDocument) -> None:
        document_id = document.document_id
        previous = await self.get_task_document(document_id)
        if previous is not None:
            for key in self._task_index_keys(previous):
                await self._redis.srem(key, document_id)
        await self._redis.set(self._task_doc_key(document_id), document.model_dump_json())
        await self._redis.sadd(self._task_all_key(), document_id)
        for key in self._task_index_keys(document):
            await self._redis.sadd(key, document_id)

    async def _update_task_service_metadata(self, document: StudioTaskSearchDocument, changes: dict[str, str]) -> None:
        # None of these fields participate in task indexes. Watch the document so a
        # concurrent event or retention pass cannot be undone by the batch snapshot.
        key = self._task_doc_key(document.document_id)

        async def update_metadata(pipe: Any) -> None:
            payload = await pipe.get(key)
            if payload is None:
                return
            current = StudioTaskSearchDocument.model_validate_json(payload)
            if current.document_id != document.document_id:
                return
            updated = current.model_copy(update=changes)
            pipe.multi()
            pipe.set(key, updated.model_dump_json(), keepttl=True)

        await self._redis.transaction(update_metadata, key)

    async def delete_task_document(self, document_id: str) -> None:
        await self.delete_task_documents([document_id])

    async def delete_task_documents(self, document_ids: list[str], *, expired_only: bool = False) -> int:
        removed = 0
        for document_id in document_ids:
            removed += await self._delete_task_document(document_id, expired_only=expired_only)
        return removed

    async def _delete_task_document(self, document_id: str, *, expired_only: bool) -> bool:
        key = self._task_doc_key(document_id)

        async def remove(pipe: Any) -> None:
            # WATCH retries the expiry check if ingestion replaces the candidate before EXEC.
            payload = await pipe.get(key)
            current = StudioTaskSearchDocument.model_validate_json(payload) if payload is not None else None
            if expired_only and current is not None and not _document_expired(current):
                return
            pipe.multi()
            if current is not None:
                for index in self._task_index_keys(current):
                    pipe.srem(index, document_id)
            pipe.delete(key)
            pipe.srem(self._task_all_key(), document_id)

        # DEL and SREM each report whether they removed anything.
        return any(await self._redis.transaction(remove, key))

    async def list_task_document_ids(self) -> set[str]:
        return _decode_members(await self._redis.smembers(self._task_all_key()))

    async def list_task_document_ids_for_service(self, service_id: str) -> set[str]:
        return _decode_members(await self._redis.smembers(self._task_service_members_key(service_id)))

    async def list_task_document_ids_for_filter(self, field: str, value: str) -> set[str]:
        return _decode_members(await self._redis.smembers(self._task_filter_key(field, value)))

    async def get_service_document(self, service_id: str) -> StudioServiceSearchDocument | None:
        payload = await cast(Awaitable[str | bytes | None], self._redis.get(self._service_doc_key(service_id)))
        if payload is None:
            return None
        return StudioServiceSearchDocument.model_validate_json(payload)

    async def get_service_documents(self, service_ids: list[str]) -> dict[str, StudioServiceSearchDocument]:
        if not service_ids:
            return {}
        payloads = await self._redis.mget([self._service_doc_key(service_id) for service_id in service_ids])
        return {
            service_id: StudioServiceSearchDocument.model_validate_json(payload)
            for service_id, payload in zip(service_ids, payloads, strict=True)
            if payload is not None
        }

    async def set_service_document(self, document: StudioServiceSearchDocument) -> None:
        previous = await self.get_service_document(document.service_id)
        if previous is not None:
            await self._remove_service_indexes(previous)
        await self._redis.set(self._service_doc_key(document.service_id), document.model_dump_json())
        await self._redis.sadd(self._service_all_key(), document.service_id)
        await self._redis.sadd(self._service_filter_key("environment", document.environment), document.service_id)
        await self._redis.sadd(self._service_filter_key("status", document.status), document.service_id)
        if document.health_status:
            await self._redis.sadd(self._service_filter_key("health", document.health_status), document.service_id)
        for tag in document.tags:
            await self._redis.sadd(self._service_filter_key("tag", tag), document.service_id)
        for token in _service_tokens(document):
            await self._redis.sadd(self._service_token_key(token), document.service_id)

    async def delete_service_document(self, service_id: str) -> None:
        existing = await self.get_service_document(service_id)
        if existing is not None:
            await self._remove_service_indexes(existing)
        await self._redis.delete(self._service_doc_key(service_id))
        await self._redis.srem(self._service_all_key(), service_id)

    async def list_service_document_ids(self) -> set[str]:
        return _decode_members(await self._redis.smembers(self._service_all_key()))

    async def list_service_document_ids_for_filter(self, field: str, value: str) -> set[str]:
        return _decode_members(await self._redis.smembers(self._service_filter_key(field, value)))

    async def list_service_document_ids_for_token(self, token: str) -> set[str]:
        return _decode_members(await self._redis.smembers(self._service_token_key(token)))

    def _task_index_keys(self, document: StudioTaskSearchDocument) -> Iterable[str]:
        yield self._task_service_members_key(document.service_id)
        for field_name in ("service_id", "task_id", "correlation_id", "status", "stage"):
            value = getattr(document, field_name)
            if value:
                yield self._task_filter_key(field_name, value)

    async def _remove_service_indexes(self, document: StudioServiceSearchDocument) -> None:
        await self._redis.srem(self._service_filter_key("environment", document.environment), document.service_id)
        await self._redis.srem(self._service_filter_key("status", document.status), document.service_id)
        if document.health_status:
            await self._redis.srem(self._service_filter_key("health", document.health_status), document.service_id)
        for tag in document.tags:
            await self._redis.srem(self._service_filter_key("tag", tag), document.service_id)
        for token in _service_tokens(document):
            await self._redis.srem(self._service_token_key(token), document.service_id)

    def _task_doc_key(self, document_id: str) -> str:
        return f"{self._prefix}:task:doc:{document_id}"

    def _task_all_key(self) -> str:
        return f"{self._prefix}:task:all"

    def _task_filter_key(self, field: str, value: str) -> str:
        return f"{self._prefix}:task:filter:{field}:{value}"

    def _task_service_members_key(self, service_id: str) -> str:
        return f"{self._prefix}:task:service:{service_id}"

    def _service_doc_key(self, service_id: str) -> str:
        return f"{self._prefix}:service:doc:{service_id}"

    def _service_all_key(self) -> str:
        return f"{self._prefix}:service:all"

    def _service_filter_key(self, field: str, value: str) -> str:
        return f"{self._prefix}:service:filter:{field}:{value}"

    def _service_token_key(self, token: str) -> str:
        return f"{self._prefix}:service:token:{token}"


@dataclass(slots=True)
class StudioSearchService(StudioSearchIndexer):
    registry_service: ServiceRegistryService
    event_store: StudioEventStore
    store: StudioSearchStore
    task_index_ttl_seconds: int = 86400
    backfill_event_limit: int = 5000
    log_query_service: StudioTaskSearchLogQuery | None = None

    async def initialize(self) -> None:
        if not await self.store.task_index_is_empty():
            return
        services = await self.registry_service.list_services()
        for service in services:
            history = await self.event_store.list_service_events(service.service_id, limit=self.backfill_event_limit)
            items = sorted(
                history.items,
                key=lambda item: (
                    _parse_datetime(item.timestamp) or datetime.min.replace(tzinfo=UTC),
                    item.ingested_at,
                ),
            )
            for event in items:
                await self.upsert_task_document(service, event)
            await self.upsert_service_document(service)

    async def prune_expired_task_documents(self) -> int:
        database_prune = getattr(self.store, "_prune_expired_task_documents", None)
        if callable(database_prune):
            return await database_prune()
        removed = 0
        for document_id in await self.store.list_task_document_ids():
            document = await self.store.get_task_document(document_id)
            if document is None or _document_expired(document):
                removed += await self.store.delete_task_documents([document_id], expired_only=True)
        return removed

    async def upsert_service_document(self, service: ServiceRecord, *, health_status: str | None = None) -> None:
        existing = await self.store.get_service_document(service.service_id)
        document = StudioServiceSearchDocument(
            service_id=service.service_id,
            name=service.name,
            environment=service.environment,
            tags=list(service.tags),
            status=service.status.value if hasattr(service.status, "value") else str(service.status),
            health_status=health_status
            if health_status is not None
            else (
                existing.health_status
                if existing and (existing.base_url, existing.environment, existing.auth_mode) == service._binding
                else None
            ),
            base_url=service.base_url,
            auth_mode=service.auth_mode,
            last_seen_at=_isoformat(service.last_seen_at),
        )
        await self.store.set_service_document(document)
        await self._refresh_task_service_metadata(service)

    async def delete_service_document(self, service_id: str) -> None:
        await self.store.delete_service_document(service_id)

    async def delete_task_documents_for_service(self, service_id: str) -> None:
        for document_id in await self.store.list_task_document_ids_for_service(service_id):
            await self.store.delete_task_document(document_id)

    async def upsert_task_document(self, service: ServiceRecord, event: StudioControlPlaneEvent) -> None:
        document_id = _task_document_id(service.service_id, event.task_id)
        existing = await self.store.get_task_document(document_id)
        detail_path = _task_detail_path(service.service_id, event.task_id)
        current = existing or StudioTaskSearchDocument(
            service_id=service.service_id,
            service_name=service.name,
            environment=service.environment,
            task_id=event.task_id,
            correlation_id=event.correlation_id,
            latest_event_type=event.event_type,
            latest_event_at=event.timestamp,
            detail_path=detail_path,
        )
        status_value = _normalize_optional_string(event.payload.get("status"))
        stage_value = _normalize_optional_string(event.payload.get("stage"))
        next_timestamp = event.timestamp or event.ingested_at
        first_seen_at = _earlier_iso(current.first_seen_at, next_timestamp)
        last_seen_at = _later_iso(current.last_seen_at, next_timestamp)
        latest_event_at = current.latest_event_at
        latest_event_type = current.latest_event_type
        use_event_as_latest = _is_not_earlier(next_timestamp, current.latest_event_at)
        if use_event_as_latest:
            latest_event_at = _isoformat(_parse_datetime(next_timestamp))
            latest_event_type = event.event_type
        document = current.model_copy(
            update={
                "service_name": service.name,
                "environment": service.environment,
                "correlation_id": event.correlation_id or current.correlation_id,
                "status": _project_task_field(current.status, status_value, use_event_as_latest),
                "stage": _project_task_field(current.stage, stage_value, use_event_as_latest),
                "first_seen_at": first_seen_at,
                "last_seen_at": last_seen_at,
                "latest_event_type": latest_event_type,
                "latest_event_at": latest_event_at,
                "latest_ingested_at": _later_iso(current.latest_ingested_at, event.ingested_at),
                "detail_path": detail_path,
                "expires_at": _isoformat(_utcnow() + timedelta(seconds=max(60, self.task_index_ttl_seconds))),
            }
        )
        await self.store.set_task_document(document)

    async def search_tasks(self, query: StudioTaskSearchQuery) -> StudioTaskSearchResponse:
        filters = {
            name: value
            for name in ("service_id", "task_id", "correlation_id", "status", "stage")
            if (value := _normalize_optional_string(getattr(query, name))) is not None
        }
        from_dt = _time_bound(query.from_timestamp, "from")
        to_dt = _time_bound(query.to_timestamp, "to")
        if not filters and from_dt is None and to_dt is None:
            raise ValueError("Provide at least one task search filter or a time range.")

        database_search = getattr(self.store, "_search_task_page", None)
        if callable(database_search):
            page, next_cursor = await database_search(query)
        else:
            filter_sets = [
                await self.store.list_task_document_ids_for_filter(name, value) for name, value in filters.items()
            ]
            candidate_ids = set.intersection(*filter_sets) if filter_sets else await self.store.list_task_document_ids()
            items = await self._load_task_documents(candidate_ids)
            filtered = [
                item
                for item in items
                if _within_range(_parse_datetime(item.last_seen_at), from_dt=from_dt, to_dt=to_dt)
            ]
            filtered.sort(key=_task_sort_key, reverse=True)
            page, next_cursor = _paginate_task_documents(filtered, limit=query.limit, cursor=query.cursor)
        if not page:
            fallback_items = await self._search_task_logs(query)
            if fallback_items:
                page, next_cursor = _paginate_task_documents(fallback_items, limit=query.limit, cursor=query.cursor)
        # Older projections may still contain unescaped links.
        for document in page:
            document.detail_path = _task_detail_path(document.service_id, document.task_id)
        return StudioTaskSearchResponse(count=len(page), items=page, next_cursor=next_cursor)

    async def search_services(self, query: StudioServiceSearchQuery) -> StudioServiceSearchResponse:
        filters = {
            field: value
            for field in ("environment", "status", "health", "tag")
            if (value := _normalize_optional_string(getattr(query, field))) is not None
        }
        query_terms = _tokenize(query.query)
        database_search = getattr(self.store, "_search_service_page", None)
        if not query_terms and callable(database_search):
            documents, next_cursor = await database_search(filters, limit=query.limit, cursor=query.cursor)
            page = [StudioServiceSearchItem(**document.model_dump()) for document in documents]
            return StudioServiceSearchResponse(count=len(page), items=page, next_cursor=next_cursor)

        text_candidates = getattr(self.store, "_service_text_candidates", None)
        # Keep the combined SQL query bounded. Longer queries use the per-token path.
        if 0 < len(query_terms) <= 8 and not query.cursor and callable(text_candidates):
            limit = max(1, query.limit)
            candidates = await text_candidates(filters, query_terms, limit=limit)
            if candidates is not None:
                result = _service_search_response(candidates, query_terms, query)
                # A substring or URL hit may fail Python's same-field prefix
                # check. A full window then cannot prove the next cursor.
                if len(candidates) <= limit or result.next_cursor:
                    return result
            candidates = await text_candidates(filters, query_terms, limit=None)
            return _service_search_response(candidates, query_terms, query)

        filter_sets = [
            await self.store.list_service_document_ids_for_filter(field, value) for field, value in filters.items()
        ]
        if filter_sets:
            candidate_ids = set.intersection(*filter_sets)
        else:
            candidate_ids = await self.store.list_service_document_ids()

        for term in query_terms:
            candidate_ids &= await self.store.list_service_document_ids_for_token(term)

        documents_by_id = await self.store.get_service_documents(sorted(candidate_ids))
        return _service_search_response((documents_by_id.get(key) for key in candidate_ids), query_terms, query)

    async def _load_task_documents(self, document_ids: Iterable[str]) -> list[StudioTaskSearchDocument]:
        items: list[StudioTaskSearchDocument] = []
        expired_ids: list[str] = []
        ordered_ids = sorted(document_ids)
        documents_by_id = await self.store.get_task_documents(ordered_ids)
        for document_id in ordered_ids:
            document = documents_by_id.get(document_id)
            if document is None:
                continue
            if _document_expired(document):
                expired_ids.append(document_id)
                continue
            items.append(document)
        await self.store.delete_task_documents(expired_ids, expired_only=True)
        return items

    async def _search_task_logs(self, query: StudioTaskSearchQuery) -> list[StudioTaskSearchDocument]:
        if self.log_query_service is None or not _eligible_for_loki_fallback(query):
            return []

        service_filter = _normalize_optional_string(query.service_id)
        if service_filter is None:
            services = await self.registry_service.list_services()
        else:
            try:
                services = [await self.registry_service.get_service(service_filter)]
            except ServiceNotFoundError:
                return []

        requested_task_id = _normalize_optional_string(query.task_id)
        requested_correlation_id = _normalize_optional_string(query.correlation_id)
        boundary = _task_cursor_key(query.cursor) if query.cursor else None
        documents_by_id: dict[str, StudioTaskSearchDocument] = {}
        for service in services:
            if service.log_config is None:
                continue
            eligible = 0
            cutoff = None
            async for entry in self._loki_fallback_entries(service, query):
                message_fields = _json_log_fields(entry.message)
                entry_correlation_id = _normalize_optional_string(entry.correlation_id)
                message_correlation_id = _message_field(message_fields, "correlation_id")
                if requested_correlation_id is not None and requested_correlation_id not in {
                    entry_correlation_id,
                    message_correlation_id,
                }:
                    continue
                # A Loki text filter also returns partial matches. Only fall back to
                # the requested ID when neither label nor JSON identifies another task.
                identifiers = (
                    requested_task_id,
                    _normalize_optional_string(entry.task_id),
                    _message_field(message_fields, "task_id"),
                )
                task_ids = {value for value in identifiers if value is not None}
                if len(task_ids) != 1:
                    continue
                task_id = task_ids.pop()
                document_id = _task_document_id(service.service_id, task_id)
                timestamp = entry.timestamp
                existing = documents_by_id.get(document_id)
                correlation_id = (
                    requested_correlation_id
                    or entry_correlation_id
                    or message_correlation_id
                    or (existing.correlation_id if existing is not None else None)
                )
                if existing is None:
                    document = StudioTaskSearchDocument(
                        service_id=service.service_id,
                        service_name=service.name,
                        environment=service.environment,
                        task_id=task_id,
                        correlation_id=correlation_id,
                        first_seen_at=timestamp,
                        last_seen_at=timestamp,
                        latest_event_type="loki.log",
                        latest_event_at=timestamp,
                        detail_path=_task_detail_path(service.service_id, task_id),
                        source="loki_fallback",
                    )
                    documents_by_id[document_id] = document
                    key = _task_sort_key(document)
                    if boundary is None or key < boundary:
                        eligible += 1
                        if eligible == query.limit:
                            cutoff = key[0]
                        elif cutoff is not None and key[0] < cutoff:
                            # Loki orders by time. Finish all ties and keep one older task for lookahead.
                            break
                    continue
                documents_by_id[document_id] = existing.model_copy(
                    update={
                        "correlation_id": correlation_id,
                        "first_seen_at": _earlier_iso(existing.first_seen_at, timestamp),
                        "last_seen_at": _later_iso(existing.last_seen_at, timestamp),
                        "latest_event_at": _later_iso(existing.latest_event_at, timestamp),
                    }
                )

        items = list(documents_by_id.values())
        items.sort(key=_task_sort_key, reverse=True)
        return items

    async def _loki_fallback_entries(
        self, service: ServiceRecord, query: StudioTaskSearchQuery
    ) -> AsyncIterator[StudioLogEntry]:
        before = None
        seen: set[str] = set()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _LOKI_FALLBACK_SCAN_SECONDS
        while loop.time() < deadline:
            try:
                async with asyncio.timeout_at(deadline):
                    logs = await self._query_loki_fallback_logs(service, query, before=before)
            except TimeoutError:
                return
            if logs is None:
                return
            for entry in logs.items:
                yield entry
            before = logs.next_cursor
            # An exact task search can only produce one document per service.
            if not before or before in seen or _normalize_optional_string(query.task_id) is not None:
                return
            seen.add(before)

    async def _query_loki_fallback_logs(
        self, service: ServiceRecord, query: StudioTaskSearchQuery, *, before: str | None = None
    ) -> StudioLogListResponse | None:
        if self.log_query_service is None:
            return None
        try:
            task_id = _normalize_optional_string(query.task_id)
            text_query = (
                task_id
                if task_id is not None
                and service.log_config is not None
                and service.log_config.task_match_mode == "label"
                and service.log_config.task_id_label is None
                else None
            )
            log_query = StudioLogQuery(
                task_id=task_id,
                correlation_id=query.correlation_id,
                query=text_query,
                from_time=_isoformat(_parse_datetime(query.from_timestamp)),
                to_time=_isoformat(_parse_datetime(query.to_timestamp)),
                before=before,
                limit=200 if task_id is None else min(max(1, query.limit), 200),
            )
            return await self.log_query_service.query_service_logs(service.service_id, log_query)
        except (
            StudioLogConfigError,
            StudioLogProviderError,
            StudioLogProviderNotConfiguredError,
            ValueError,
        ):
            return None

    async def _refresh_task_service_metadata(self, service: ServiceRecord) -> None:
        document_ids = await self.store.list_task_document_ids_for_service(service.service_id)
        update_metadata = getattr(self.store, "_update_task_service_metadata", None)
        for batch in batched(document_ids, _TASK_METADATA_BATCH_SIZE):
            documents = await self.store.get_task_documents(list(batch))
            for document_id, existing in documents.items():
                if existing.service_id != service.service_id or existing.document_id != document_id:
                    continue
                detail_path = _task_detail_path(service.service_id, existing.task_id)
                if (
                    existing.service_name == service.name
                    and existing.environment == service.environment
                    and existing.detail_path == detail_path
                ):
                    continue
                changes = {"service_name": service.name, "environment": service.environment, "detail_path": detail_path}
                if callable(update_metadata):
                    await update_metadata(existing, changes)
                else:
                    current = await self.store.get_task_document(document_id)
                    if current is not None:
                        await self.store.set_task_document(current.model_copy(update=changes))


@dataclass(slots=True)
class StudioRetentionWorker:
    search_service: StudioSearchService
    interval_seconds: float = 60.0
    coordinator: Any | None = None
    event_store: Any | None = None
    _stopped: asyncio.Event = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._stopped = asyncio.Event()

    def stop(self) -> None:
        self._stopped.set()

    async def run_forever(self) -> None:
        while not self._stopped.is_set():
            try:
                if self.coordinator is None:
                    await self._prune_once()
                else:
                    async with self.coordinator.try_lock("studio-retention") as acquired:
                        if acquired:
                            await self._prune_once()
            except Exception:
                logging.getLogger(__name__).exception("Studio retention iteration failed.")
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                continue

    async def _prune_once(self) -> None:
        await self.search_service.prune_expired_task_documents()
        prune_events = getattr(self.event_store, "prune_expired", None)
        if callable(prune_events):
            await prune_events()


def create_studio_search_router(
    *,
    search_service: StudioSearchService,
    prefix: str = "/studio",
) -> APIRouter:
    router = APIRouter()

    @router.get(f"{prefix}/tasks/search", response_model=StudioTaskSearchResponse)
    async def search_tasks(
        service_id: str | None = Query(default=None),
        task_id: str | None = Query(default=None),
        correlation_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
        stage: str | None = Query(default=None),
        from_timestamp: str | None = Query(default=None, alias="from"),
        to_timestamp: str | None = Query(default=None, alias="to"),
        limit: int = Query(default=50, ge=1, le=200),
        cursor: str | None = Query(default=None),
    ) -> StudioTaskSearchResponse:
        try:
            return await search_service.search_tasks(
                StudioTaskSearchQuery(
                    service_id=service_id,
                    task_id=task_id,
                    correlation_id=correlation_id,
                    status=status,
                    stage=stage,
                    from_timestamp=from_timestamp,
                    to_timestamp=to_timestamp,
                    limit=limit,
                    cursor=cursor,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get(f"{prefix}/services/search", response_model=StudioServiceSearchResponse)
    async def search_services(
        query: str | None = Query(default=None),
        environment: str | None = Query(default=None),
        status: str | None = Query(default=None),
        health: str | None = Query(default=None),
        tag: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        cursor: str | None = Query(default=None),
    ) -> StudioServiceSearchResponse:
        try:
            return await search_service.search_services(
                StudioServiceSearchQuery(
                    query=query,
                    environment=environment,
                    status=status,
                    health=health,
                    tag=tag,
                    limit=limit,
                    cursor=cursor,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return router


def _task_sort_key(item: StudioTaskSearchDocument) -> tuple[datetime, str, str]:
    return _parse_datetime(item.last_seen_at) or datetime.min.replace(tzinfo=UTC), item.service_id, item.task_id


def _task_cursor_key(cursor: str) -> tuple[datetime, str, str]:
    boundary = _decode_cursor(cursor)
    if set(boundary) != {"last_seen_at", "service_id", "task_id"}:
        raise ValueError("Invalid cursor.")
    timestamp = _parse_datetime(boundary["last_seen_at"]) or datetime.min.replace(tzinfo=UTC)
    return timestamp, boundary["service_id"], boundary["task_id"]


def _paginate_task_documents(
    items: list[StudioTaskSearchDocument],
    *,
    limit: int,
    cursor: str | None,
) -> tuple[list[StudioTaskSearchDocument], str | None]:
    start_index = 0
    if cursor:
        boundary = _task_cursor_key(cursor)
        start_index = next((i for i, item in enumerate(items) if _task_sort_key(item) < boundary), len(items))
    page = items[start_index : start_index + max(1, limit)]
    next_cursor = None
    if start_index + len(page) < len(items) and page:
        last = page[-1]
        next_cursor = _encode_cursor(
            {
                "last_seen_at": last.last_seen_at or "",
                "service_id": last.service_id,
                "task_id": last.task_id,
            }
        )
    return page, next_cursor


def _service_search_response(
    documents: Iterable[StudioServiceSearchDocument | None], query_terms: list[str], query: StudioServiceSearchQuery
) -> StudioServiceSearchResponse:
    items: list[StudioServiceSearchItem] = []
    for document in documents:
        if document is None:
            continue
        matched_fields = _matched_service_fields(document, query_terms) if query_terms else []
        if query_terms and not matched_fields:
            continue
        items.append(StudioServiceSearchItem(**document.model_dump(), matched_fields=matched_fields))
    items.sort(key=lambda item: (item.name.lower(), item.service_id))
    page, next_cursor = _paginate_service_documents(items, limit=query.limit, cursor=query.cursor)
    return StudioServiceSearchResponse(count=len(page), items=page, next_cursor=next_cursor)


def _paginate_service_documents(
    items: list[StudioServiceSearchItem],
    *,
    limit: int,
    cursor: str | None,
) -> tuple[list[StudioServiceSearchItem], str | None]:
    start_index = 0
    if cursor:
        decoded = _decode_cursor(cursor)
        for index, item in enumerate(items):
            if decoded == {"name": item.name.lower(), "service_id": item.service_id}:
                start_index = index + 1
                break
    page = items[start_index : start_index + max(1, limit)]
    next_cursor = None
    if start_index + len(page) < len(items) and page:
        last = page[-1]
        next_cursor = _encode_cursor({"name": last.name.lower(), "service_id": last.service_id})
    return page, next_cursor


def _task_document_id(service_id: str, task_id: str) -> str:
    return _encode_cursor({"service_id": service_id, "task_id": task_id})


def _normalize_optional_string(value: Any) -> str | None:
    return _normalize_string(value)


def _project_task_field(current: str | None, incoming: str | None, is_latest: bool) -> str | None:
    # Late events can fill missing evidence, but cannot replace a known state.
    if is_latest:
        return incoming or current
    return current or incoming


def _is_not_earlier(left: str | None, right: str | None) -> bool:
    left_dt = _parse_datetime(left)
    right_dt = _parse_datetime(right)
    if left_dt is None:
        return False
    if right_dt is None:
        return True
    return left_dt >= right_dt


def _document_expired(document: StudioTaskSearchDocument) -> bool:
    expires_at = _parse_datetime(document.expires_at)
    return expires_at is not None and expires_at <= _utcnow()


def _within_range(value: datetime | None, *, from_dt: datetime | None, to_dt: datetime | None) -> bool:
    if value is None:
        return from_dt is None and to_dt is None
    if from_dt is not None and value < from_dt:
        return False
    if to_dt is not None and value > to_dt:
        return False
    return True


def _json_log_fields(message: str) -> dict[str, Any]:
    try:
        payload = json.loads(message)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _message_field(fields: dict[str, Any], key: str) -> str | None:
    return _normalize_optional_string(fields.get(key))


def _eligible_for_loki_fallback(query: StudioTaskSearchQuery) -> bool:
    has_task_id = _normalize_optional_string(query.task_id) is not None
    has_correlation_id = _normalize_optional_string(query.correlation_id) is not None
    if has_task_id == has_correlation_id:
        return False
    return _normalize_optional_string(query.status) is None and _normalize_optional_string(query.stage) is None


def _service_tokens(document: StudioServiceSearchDocument) -> set[str]:
    tokens: set[str] = set()
    for value in [document.service_id, document.name, document.environment, *document.tags]:
        tokens.update(_build_prefix_tokens(value))
    return tokens


def _matched_service_fields(document: StudioServiceSearchDocument, query_terms: list[str]) -> list[str]:
    matched: list[str] = []
    field_values = {
        "service_id": [document.service_id],
        "name": [document.name],
        "environment": [document.environment],
        "tags": document.tags,
    }
    for field_name, values in field_values.items():
        field_tokens: set[str] = set()
        for value in values:
            field_tokens.update(_build_prefix_tokens(value))
        if all(term in field_tokens for term in query_terms):
            matched.append(field_name)
    return matched


__all__ = [
    "RedisStudioSearchStore",
    "StudioRetentionWorker",
    "StudioSearchIndexer",
    "StudioSearchService",
    "StudioServiceSearchDocument",
    "StudioServiceSearchItem",
    "StudioServiceSearchQuery",
    "StudioServiceSearchResponse",
    "StudioTaskSearchDocument",
    "StudioTaskSearchQuery",
    "StudioTaskSearchResponse",
    "create_studio_search_router",
]
