from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from ipaddress import ip_address, ip_network
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import SplitResult, unquote, urlsplit, urlunsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Response, status
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, PrivateAttr, ValidationError, field_validator, model_validator
from starlette.routing import Match
from starlette.types import Scope

from relayna.api import CapabilityDocument, build_legacy_fallback_capability_document

from ._portable import _read_capabilities
from ._service_reads import _ReadAccess, _ReadDenied, _ServiceReads

if TYPE_CHECKING:
    from ._observability_profiles import _ProfileStore
    from .health import StudioHealthRefreshService
    from .search import StudioSearchIndexer


class ServiceStatus(StrEnum):
    REGISTERED = "registered"
    HEALTHY = "healthy"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"


def _normalize_optional_string(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("value must be a string")
    normalized = value.strip()
    return normalized or None


_UNSUPPORTED_METRIC_SELECTOR_LABELS = {"task_id", "correlation_id", "request_id", "worker_id"}


def _required_string(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("value must be a string")
    normalized = value.strip()
    if not normalized:
        raise ValueError("value must not be empty")
    return normalized


def _normalize_selector_labels(value: Any, *, metrics: bool) -> dict[str, str]:
    if value is None:
        raise ValueError("service_selector_labels must not be empty")
    if not isinstance(value, dict):
        raise ValueError("service_selector_labels must be an object")
    normalized: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        key = _normalize_optional_string(raw_key)
        field_value = _normalize_optional_string(raw_value)
        if key is None or field_value is None:
            raise ValueError("service_selector_labels must contain non-empty string keys and values")
        if metrics and key in _UNSUPPORTED_METRIC_SELECTOR_LABELS:
            raise ValueError(f"metrics_config must not use high-cardinality selector label '{key}'")
        normalized[key] = field_value
    if not normalized:
        raise ValueError("service_selector_labels must not be empty")
    return normalized


class LokiLogConfig(BaseModel):
    _profile_revision: int | None = PrivateAttr(default=None)
    profile_id: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    provider: Literal["loki"] = "loki"
    base_url: str
    tenant_id: str | None = None
    service_selector_labels: dict[str, str]
    source_label: str | None = None
    pod_label: str = "pod"
    pod_match_mode: Literal["exact", "regex"] = "exact"
    pod_value_template: str = "{pod}"
    task_id_label: str | None = None
    correlation_id_label: str | None = None
    level_label: str | None = None
    task_match_mode: Literal["label", "contains", "regex", "structured_metadata"] = "label"
    task_match_template: str | None = None

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, value: Any) -> str:
        return normalize_base_url(value)

    @field_validator("pod_label", "pod_value_template", mode="before")
    @classmethod
    def _normalize_required_strings(cls, value: Any) -> str:
        return _required_string(value)

    @field_validator(
        "tenant_id",
        "source_label",
        "task_id_label",
        "correlation_id_label",
        "level_label",
        "task_match_template",
        mode="before",
    )
    @classmethod
    def _normalize_optional_strings(cls, value: Any) -> str | None:
        return _normalize_optional_string(value)

    @field_validator("service_selector_labels", mode="before")
    @classmethod
    def _normalize_service_selector_labels(cls, value: Any) -> dict[str, str]:
        return _normalize_selector_labels(value, metrics=False)


class PrometheusMetricsConfig(BaseModel):
    _profile_revision: int | None = PrivateAttr(default=None)
    profile_id: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    provider: Literal["prometheus"] = "prometheus"
    base_url: str
    namespace: str
    service_selector_labels: dict[str, str]
    runtime_service_label_value: str | None = None
    namespace_label: str = "namespace"
    pod_label: str = "pod"
    container_label: str = "container"
    step_seconds: int = Field(default=30, ge=5, le=3600)
    task_window_padding_seconds: int = Field(default=120, ge=0, le=3600)

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, value: Any) -> str:
        return normalize_base_url(value)

    @field_validator("namespace", "namespace_label", "pod_label", "container_label", mode="before")
    @classmethod
    def _normalize_required_string(cls, value: Any) -> str:
        normalized = _required_string(value)
        if normalized in _UNSUPPORTED_METRIC_SELECTOR_LABELS:
            raise ValueError(f"metrics_config must not use high-cardinality selector label '{normalized}'")
        return normalized

    @field_validator("runtime_service_label_value", mode="before")
    @classmethod
    def _normalize_runtime_service_label_value(cls, value: Any) -> str | None:
        return _normalize_optional_string(value)

    @field_validator("service_selector_labels", mode="before")
    @classmethod
    def _normalize_service_selector_labels(cls, value: Any) -> dict[str, str]:
        return _normalize_selector_labels(value, metrics=True)


class TempoTraceConfig(BaseModel):
    _profile_revision: int | None = PrivateAttr(default=None)
    profile_id: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    provider: Literal["tempo"] = "tempo"
    base_url: str
    public_base_url: str | None = None
    tenant_id: str | None = None
    query_path: str = "/api/traces/{trace_id}"

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, value: Any) -> str:
        return normalize_base_url(value)

    @field_validator("public_base_url", mode="before")
    @classmethod
    def _normalize_public_base_url(cls, value: Any) -> str | None:
        normalized = _normalize_optional_string(value)
        if normalized is None:
            return None
        return normalize_base_url(normalized)

    @field_validator("tenant_id", mode="before")
    @classmethod
    def _normalize_optional_strings(cls, value: Any) -> str | None:
        return _normalize_optional_string(value)

    @field_validator("query_path", mode="before")
    @classmethod
    def _normalize_query_path(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("query_path must be a string")
        normalized = value.strip() or "/api/traces/{trace_id}"
        if "{trace_id}" not in normalized:
            raise ValueError("query_path must contain {trace_id}")
        if not normalized.startswith("/"):
            normalized = f"/{normalized}"
        return normalized


class ServiceRecord(BaseModel):
    # Internal optimistic concurrency token, never accepted from API input.
    _revision: datetime | str | None = PrivateAttr(default=None)

    service_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    base_url: str
    environment: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    auth_mode: str = Field(min_length=1)
    status: ServiceStatus = ServiceStatus.REGISTERED
    capabilities: dict[str, Any] | None = None
    last_seen_at: datetime | None = None
    log_config: LokiLogConfig | None = None
    metrics_config: PrometheusMetricsConfig | None = None
    trace_config: TempoTraceConfig | None = None
    health: dict[str, Any] | None = None

    @property
    def _binding(self) -> tuple[str, str, str]:
        return self.base_url, self.environment, self.auth_mode

    def _check_revision(self, revision: datetime | str | None, binding: tuple[str, str, str]) -> None:
        # Legacy Redis payloads have no revision. Always verify the target too.
        if self._revision != revision or self._binding != binding:
            raise _ServiceChangedError("The service changed during this request. Reload and retry.")

    @field_validator("service_id", "name", "environment", "auth_mode", mode="before")
    @classmethod
    def _strip_required_strings(cls, value: Any) -> str:
        return _required_string(value)

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, value: Any) -> str:
        return normalize_base_url(value)

    @field_validator("tags", mode="before")
    @classmethod
    def _normalize_tags(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("tags must be a list")
        normalized: list[str] = []
        seen: set[str] = set()
        for item in value:
            if not isinstance(item, str):
                raise ValueError("tags must contain strings")
            stripped = item.strip()
            if not stripped or stripped in seen:
                continue
            seen.add(stripped)
            normalized.append(stripped)
        return normalized

    def _parse_capabilities(self) -> CapabilityDocument | None:
        if not self.capabilities:
            return None
        try:
            return CapabilityDocument.model_validate(self.capabilities)
        except ValidationError:
            return None


class CreateServiceRequest(BaseModel):
    service_id: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=255)
    base_url: str
    environment: str = Field(min_length=1, max_length=128)
    tags: list[str] = Field(default_factory=list)
    auth_mode: str = Field(min_length=1, max_length=64)
    log_config: LokiLogConfig | None = None
    metrics_config: PrometheusMetricsConfig | None = None
    trace_config: TempoTraceConfig | None = None

    @field_validator("service_id", "name", "environment", "auth_mode", mode="before")
    @classmethod
    def _strip_required_strings(cls, value: Any) -> str:
        return ServiceRecord._strip_required_strings(value)

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, value: Any) -> str:
        return ServiceRecord._normalize_base_url(value)

    @field_validator("tags", mode="before")
    @classmethod
    def _normalize_tags(cls, value: Any) -> list[str]:
        return ServiceRecord._normalize_tags(value)

    def to_record(self) -> ServiceRecord:
        return ServiceRecord(
            **self.model_dump(),
            status=ServiceStatus.REGISTERED,
            capabilities=None,
            last_seen_at=None,
        )


class UpdateServiceRequest(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    base_url: str | None = None
    environment: str | None = Field(default=None, max_length=128)
    tags: list[str] | None = None
    auth_mode: str | None = Field(default=None, max_length=64)
    status: ServiceStatus | None = None
    log_config: LokiLogConfig | None = None
    metrics_config: PrometheusMetricsConfig | None = None
    trace_config: TempoTraceConfig | None = None

    @field_validator("name", "environment", "auth_mode", mode="before")
    @classmethod
    def _strip_optional_strings(cls, value: Any) -> str | None:
        if value is None:
            return None
        return ServiceRecord._strip_required_strings(value)

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalize_base_url(cls, value: Any) -> str | None:
        if value is None:
            return None
        return ServiceRecord._normalize_base_url(value)

    @field_validator("tags", mode="before")
    @classmethod
    def _normalize_tags(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return ServiceRecord._normalize_tags(value)

    @model_validator(mode="after")
    def _require_change(self) -> UpdateServiceRequest:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class ServiceListResponse(BaseModel):
    count: int
    services: list[ServiceRecord] = Field(default_factory=list)


class GatewayServiceExport(BaseModel):
    studio_service_id: str
    name: str
    display_name: str
    base_url: str
    environment: str
    tags: list[str] = Field(default_factory=list)
    auth_mode: str
    status: str
    capabilities: dict[str, Any] = Field(default_factory=dict)
    default_route_pattern: str


class GatewayServiceExportResponse(BaseModel):
    count: int
    services: list[GatewayServiceExport] = Field(default_factory=list)


def _gateway_safe_service_name(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.strip().lower())
    normalized = normalized.strip("-")
    return normalized


def _gateway_service_name_fingerprint(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()[:8]


def _gateway_unique_service_names(records: list[ServiceRecord]) -> dict[str, str]:
    slugs = {record.service_id: _gateway_safe_service_name(record.service_id) for record in records}
    counts = Counter(slug or "service" for slug in slugs.values())
    # Reserve unambiguous slugs first, even when they look like generated names.
    names = {key: slug for key, slug in slugs.items() if slug and counts[slug] == 1}
    used = set(names.values())
    for service_id in sorted(slugs.keys() - names.keys()):
        candidate = f"{slugs[service_id] or 'service'}-{_gateway_service_name_fingerprint(service_id)}"
        name = candidate
        suffix = 2
        while name in used:
            name = f"{candidate}-{suffix}"
            suffix += 1
        names[service_id] = name
        used.add(name)
    return names


def _gateway_service_status(record: ServiceRecord) -> str:
    health = record.health
    if isinstance(health, dict):
        overall_status = health.get("overall_status")
        if isinstance(overall_status, str) and overall_status.strip():
            return overall_status.strip()
    return str(record.status)


def gateway_service_export_from_record(
    record: ServiceRecord, *, gateway_name: str | None = None
) -> GatewayServiceExport:
    gateway_name = (
        gateway_name
        or _gateway_safe_service_name(record.service_id)
        or (f"service-{_gateway_service_name_fingerprint(record.service_id)}")
    )
    return GatewayServiceExport(
        studio_service_id=record.service_id,
        name=gateway_name,
        display_name=record.name,
        base_url=record.base_url,
        environment=record.environment,
        tags=list(record.tags),
        auth_mode=record.auth_mode,
        status=_gateway_service_status(record),
        capabilities=dict(record.capabilities or {}),
        default_route_pattern=f"/services/{gateway_name}/*",
    )


def gateway_service_exports_from_records(records: list[ServiceRecord]) -> list[GatewayServiceExport]:
    unique_names = _gateway_unique_service_names(records)
    return [
        gateway_service_export_from_record(record, gateway_name=unique_names[record.service_id]) for record in records
    ]


def normalize_base_url(url: str) -> str:
    if not isinstance(url, str):
        raise ValueError("base_url must be a string")
    stripped = url.strip()
    if not stripped:
        raise ValueError("base_url must not be empty")
    parts = urlsplit(stripped)
    if parts.scheme.lower() not in {"http", "https"}:
        raise ValueError("base_url must use http or https")
    if not parts.netloc:
        raise ValueError("base_url must include a hostname")
    if parts.query or parts.fragment:
        raise ValueError("base_url must not include a query string or fragment")
    if parts.username or parts.password:
        raise ValueError("base_url must not include user info")
    hostname = parts.hostname
    if hostname is None:
        raise ValueError("base_url must include a hostname")
    normalized_host = hostname.lower()
    if ":" in normalized_host and not normalized_host.startswith("["):
        normalized_host = f"[{normalized_host}]"
    netloc = normalized_host
    if parts.port is not None:
        netloc = f"{netloc}:{parts.port}"
    path = parts.path.rstrip("/")
    normalized = SplitResult(
        scheme=parts.scheme.lower(),
        netloc=netloc,
        path=path,
        query="",
        fragment="",
    )
    return urlunsplit(normalized)


class DuplicateServiceError(Exception):
    pass


class _ServiceChangedError(Exception):
    pass


class ServiceNotFoundError(Exception):
    pass


class CapabilityRefreshError(Exception):
    pass


class OutboundUrlPolicyError(ValueError):
    pass


class CapabilityFetcher(Protocol):
    async def fetch(self, base_url: str) -> CapabilityDocument: ...


def _default_async_client_factory(timeout_seconds: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout_seconds)


DEFAULT_CAPABILITY_REFRESH_ALLOWED_HOSTS = (
    ".svc.local",
    ".cluster.local",
    ".example.com",
    ".example.net",
    ".example.org",
    ".invalid",
    ".test",
)


class StudioOutboundUrlPolicy:
    def __init__(
        self,
        *,
        allowed_hosts: Collection[str] | None = None,
        allowed_networks: Collection[str] | None = None,
    ) -> None:
        trusted_hosts = DEFAULT_CAPABILITY_REFRESH_ALLOWED_HOSTS if allowed_hosts is None else allowed_hosts
        self._allowed_host_patterns = tuple(self._normalize_host_pattern(item) for item in trusted_hosts)
        self._allowed_networks = tuple(ip_network(item.strip(), strict=False) for item in (allowed_networks or ()))

    def validate_url(self, url: str, *, label: str = "outbound request target") -> None:
        hostname = urlsplit(url).hostname
        if hostname is None:
            raise OutboundUrlPolicyError(f"{label} '{url}' is missing a hostname.")

        normalized_host = hostname.lower()
        try:
            parsed_ip = ip_address(normalized_host)
        except ValueError:
            parsed_ip = None

        if parsed_ip is not None:
            if any(parsed_ip in network for network in self._allowed_networks):
                return
            raise OutboundUrlPolicyError(f"{label} '{url}' is not in the trusted host/network allowlist.")

        if self._is_allowed_hostname(normalized_host):
            return

        raise OutboundUrlPolicyError(f"{label} '{url}' is not in the trusted host/network allowlist.")

    def _is_allowed_hostname(self, hostname: str) -> bool:
        return any(self._matches_host_pattern(hostname, pattern) for pattern in self._allowed_host_patterns)

    @staticmethod
    def _normalize_host_pattern(pattern: str) -> str:
        normalized = pattern.strip().lower()
        if not normalized:
            raise ValueError("allowed_hosts entries must not be empty")
        if normalized.startswith("*."):
            return normalized[1:]
        return normalized

    @staticmethod
    def _matches_host_pattern(hostname: str, pattern: str) -> bool:
        if pattern.startswith("."):
            return hostname.endswith(pattern)
        return hostname == pattern


def _validate_service_url(service: ServiceRecord, policy: StudioOutboundUrlPolicy) -> None:
    try:
        policy.validate_url(service.base_url, label=f"Service '{service.service_id}' base_url")
    except OutboundUrlPolicyError as exc:
        raise RuntimeError(str(exc)) from exc


class HttpCapabilityFetcher:
    def __init__(
        self,
        *,
        capability_path: str = "/relayna/capabilities",
        timeout_seconds: float = 5.0,
        client_factory: Callable[[float], httpx.AsyncClient] = _default_async_client_factory,
        allowed_hosts: Collection[str] | None = None,
        allowed_networks: Collection[str] | None = None,
    ) -> None:
        normalized_path = capability_path.strip() or "/relayna/capabilities"
        if not normalized_path.startswith("/"):
            normalized_path = f"/{normalized_path}"
        self._capability_path = normalized_path
        self._timeout_seconds = timeout_seconds
        self._client_factory = client_factory
        self._outbound_policy = StudioOutboundUrlPolicy(
            allowed_hosts=allowed_hosts,
            allowed_networks=allowed_networks,
        )

    async def fetch(self, base_url: str) -> CapabilityDocument:
        return await self._fetch(base_url, None)

    async def _fetch(self, base_url: str, access: _ReadAccess | None) -> CapabilityDocument:
        self._validate_base_url(base_url)
        url = f"{base_url.rstrip('/')}{self._capability_path}"
        try:
            if access:
                response = await access.get(self._capability_path, timeout=self._timeout_seconds)
            else:
                async with self._client_factory(self._timeout_seconds) as client:
                    response = await client.get(url)
        except httpx.TimeoutException as exc:
            raise CapabilityRefreshError(f"Capability refresh timed out for '{base_url}'.") from exc
        except httpx.HTTPError as exc:
            raise CapabilityRefreshError(f"Capability refresh failed for '{base_url}'.") from exc

        if not access and response.status_code in {404, 405, 501}:
            return build_legacy_fallback_capability_document(capability_path=self._capability_path)
        if response.status_code != 200:
            raise CapabilityRefreshError(
                f"Capability endpoint for '{base_url}' returned unexpected status {response.status_code}."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise CapabilityRefreshError(f"Capability endpoint for '{base_url}' returned invalid JSON.") from exc

        try:
            return _read_capabilities(payload)
        except ValidationError as exc:
            raise CapabilityRefreshError(
                f"Capability endpoint for '{base_url}' returned an invalid capability document."
            ) from exc

    def _validate_base_url(self, base_url: str) -> None:
        try:
            self._outbound_policy.validate_url(base_url, label="Capability refresh target")
        except OutboundUrlPolicyError as exc:
            raise CapabilityRefreshError(str(exc)) from exc


class ServiceRegistryStore(Protocol):
    async def create(self, record: ServiceRecord) -> ServiceRecord: ...

    async def list_records(self) -> list[ServiceRecord]: ...

    async def get(self, service_id: str) -> ServiceRecord | None: ...

    async def update(
        self, service_id: str, record: ServiceRecord, *, expected: ServiceRecord | None = None
    ) -> ServiceRecord: ...

    async def delete(self, service_id: str) -> None: ...


def _decode_members(values: set[Any]) -> set[str]:
    return {value.decode() if isinstance(value, bytes) else str(value) for value in values}


class RedisServiceRegistryStore:
    def __init__(self, redis: Any, *, prefix: str = "studio:services", health_prefix: str = "studio:health") -> None:
        self._redis = redis
        self._prefix = prefix
        self._health_prefix = health_prefix

    @staticmethod
    def _decode_record(raw: str | bytes) -> ServiceRecord:
        payload = json.loads(raw)
        record = ServiceRecord.model_validate(payload)
        record._revision = payload.get("_revision")
        return record

    async def create(self, record: ServiceRecord) -> ServiceRecord:
        return await self._write_record(record.service_id, record, create=True)

    async def list_records(self) -> list[ServiceRecord]:
        service_ids = sorted(_decode_members(await self._redis.smembers(self._all_key())))
        if not service_ids:
            return []
        payloads = await self._redis.mget([self._record_key(service_id) for service_id in service_ids])
        items = [self._decode_record(payload) for payload in payloads if payload is not None]
        items.sort(key=lambda item: (item.environment, item.name.lower(), item.service_id))
        return items

    async def get(self, service_id: str) -> ServiceRecord | None:
        raw = await self._redis.get(self._record_key(service_id))
        return self._decode_record(raw) if raw is not None else None

    async def update(
        self, service_id: str, record: ServiceRecord, *, expected: ServiceRecord | None = None
    ) -> ServiceRecord:
        return await self._write_record(service_id, record, create=False, expected=expected)

    async def _write_record(
        self, service_id: str, record: ServiceRecord, *, create: bool, expected: ServiceRecord | None = None
    ) -> ServiceRecord:
        key = self._record_key(service_id)
        owner_key = self._env_url_key(record.environment, record.base_url)
        revision = uuid4().hex
        payload = json.dumps(record.model_dump(mode="json") | {"_revision": revision})

        async def write(pipe: Any) -> None:
            raw = await pipe.get(key)
            if create and raw is not None:
                raise DuplicateServiceError(f"Service '{service_id}' is already registered.")
            if not create and raw is None:
                raise ServiceNotFoundError(f"Service '{service_id}' was not found.")
            existing = self._decode_record(raw) if raw is not None else None
            if expected is not None and existing is not None:
                expected._check_revision(existing._revision, existing._binding)
            owner = await self._get_env_url_owner(record.environment, record.base_url, pipe=pipe)
            if owner is not None and owner != service_id:
                raise DuplicateServiceError(
                    "A service is already registered for "
                    f"environment '{record.environment}' and base_url '{record.base_url}'."
                )

            previous_key = None
            if existing is not None:
                previous_key = await self._owned_key(pipe, existing, except_key=owner_key)
            pipe.multi()
            pipe.set(key, payload)
            pipe.sadd(self._all_key(), service_id)
            pipe.set(owner_key, service_id)
            if previous_key:
                pipe.delete(previous_key)
            if existing is None or existing._binding != record._binding:
                pipe.delete(f"{self._health_prefix}:{service_id}")

        # WATCH retries the checks if a competing writer claims either key.
        await self._redis.transaction(write, key, owner_key)
        record._revision = revision
        return record

    async def delete(self, service_id: str) -> None:
        key = self._record_key(service_id)

        async def remove(pipe: Any) -> None:
            raw = await pipe.get(key)
            if raw is None:
                raise ServiceNotFoundError(f"Service '{service_id}' was not found.")
            owner_key = await self._owned_key(pipe, self._decode_record(raw))
            pipe.multi()
            pipe.delete(key, f"{self._health_prefix}:{service_id}")
            if owner_key:
                pipe.delete(owner_key)
            pipe.srem(self._all_key(), service_id)

        await self._redis.transaction(remove, key)

    async def _owned_key(self, pipe: Any, existing: ServiceRecord, *, except_key: str | None = None) -> str | None:
        key = self._env_url_key(existing.environment, existing.base_url)
        if key == except_key:
            return None
        await pipe.watch(key)
        owner = await self._get_env_url_owner(existing.environment, existing.base_url, pipe=pipe)
        return key if owner == existing.service_id else None

    async def _get_env_url_owner(self, environment: str, normalized_base_url: str, *, pipe: Any = None) -> str | None:
        client = self._redis if pipe is None else pipe
        raw = await client.get(self._env_url_key(environment, normalized_base_url))
        if raw is None:
            return None
        return raw.decode() if isinstance(raw, bytes) else str(raw)

    def _record_key(self, service_id: str) -> str:
        return f"{self._prefix}:by-id:{service_id}"

    def _all_key(self) -> str:
        return f"{self._prefix}:all"

    def _env_url_key(self, environment: str, normalized_base_url: str) -> str:
        return f"{self._prefix}:by-env-url:{environment}:{normalized_base_url}"


class ServiceRegistryService:
    def __init__(
        self,
        *,
        store: ServiceRegistryStore,
        capability_fetcher: CapabilityFetcher | None = None,
        search_indexer: StudioSearchIndexer | None = None,
        outbound_policy: StudioOutboundUrlPolicy | None = None,
        profile_store: _ProfileStore | None = None,
    ) -> None:
        self._profile_store = profile_store
        self._store = store
        self._reads = _ServiceReads()
        self._capability_fetcher = capability_fetcher or HttpCapabilityFetcher()
        self._search_indexer = search_indexer
        self._outbound_policy = outbound_policy or StudioOutboundUrlPolicy()

    def set_search_indexer(self, search_indexer: StudioSearchIndexer | None) -> None:
        self._search_indexer = search_indexer

    async def create_service(self, request: CreateServiceRequest) -> ServiceRecord:
        record = request.to_record()
        if self._profile_store is not None:
            record = await self._profile_store.record(record, strict=True)
        self._validate_record_outbound_urls(record)
        created = await self._store.create(record)
        if self._search_indexer is not None:
            await self._search_indexer.upsert_service_document(created)
        return created

    async def list_services(self) -> list[ServiceRecord]:
        records = await self._store.list_records()
        return await self._profile_store._records(records) if self._profile_store else records

    async def get_service(self, service_id: str) -> ServiceRecord:
        normalized_service_id = service_id.strip()
        record = await self._store.get(normalized_service_id)
        if record is None:
            raise ServiceNotFoundError(f"Service '{service_id}' was not found.")
        return await self._profile_store.record(record) if self._profile_store else record

    async def update_service(self, service_id: str, request: UpdateServiceRequest) -> ServiceRecord:
        normalized_service_id = service_id.strip()
        existing = await self.get_service(normalized_service_id)
        changes = request.model_dump(exclude_unset=True)
        next_status = changes.pop("status", None)
        if next_status == ServiceStatus.HEALTHY:
            raise ValueError("Service status 'healthy' can only be set by refresh.")

        data = existing.model_dump()
        data.update(changes)
        updated = ServiceRecord.model_validate(data)
        if updated._binding != existing._binding:
            updated.capabilities = None
            updated.last_seen_at = None
            updated.health = None
            if existing.status != ServiceStatus.DISABLED:
                updated.status = ServiceStatus.REGISTERED
        if next_status is not None:
            updated.status = next_status
        if self._profile_store is not None:
            updated = await self._profile_store.record(updated, strict=True)
        self._validate_record_outbound_urls(updated)
        saved = await self._store.update(normalized_service_id, updated, expected=existing)
        if self._search_indexer is not None:
            await self._search_indexer.upsert_service_document(saved)
        return saved

    def _validate_record_outbound_urls(self, record: ServiceRecord) -> None:
        self._outbound_policy.validate_url(record.base_url, label="Service base_url")
        if record.log_config is not None:
            self._outbound_policy.validate_url(record.log_config.base_url, label="Loki log_config.base_url")
        if record.metrics_config is not None:
            self._outbound_policy.validate_url(
                record.metrics_config.base_url,
                label="Prometheus metrics_config.base_url",
            )
        if record.trace_config is not None:
            self._outbound_policy.validate_url(record.trace_config.base_url, label="Tempo trace_config.base_url")

    async def delete_service(self, service_id: str) -> None:
        normalized_service_id = service_id.strip()
        await self.get_service(normalized_service_id)
        await self._store.delete(normalized_service_id)
        if self._search_indexer is not None:
            await self._search_indexer.delete_task_documents_for_service(normalized_service_id)
            await self._search_indexer.delete_service_document(normalized_service_id)

    async def refresh_service(self, service_id: str) -> ServiceRecord:
        existing, capability_document = await self.fetch_capability_document(service_id)
        return await self.store_capability_document(existing, capability_document, mark_healthy=True)

    async def fetch_capability_document(self, service_id: str) -> tuple[ServiceRecord, CapabilityDocument]:
        normalized_service_id = service_id.strip()
        existing = await self.get_service(normalized_service_id)
        return existing, await self._fetch_for_record(existing)

    async def _fetch_for_record(self, existing: ServiceRecord) -> CapabilityDocument:
        try:
            access = self._reads.for_record(existing)
            if access:
                if not isinstance(self._capability_fetcher, HttpCapabilityFetcher):
                    raise _ReadDenied
                capability_document = await self._capability_fetcher._fetch(existing.base_url, access)
            else:
                capability_document = await self._capability_fetcher.fetch(existing.base_url)
        except _ReadDenied:
            raise CapabilityRefreshError("Protected capability read denied. Check the service binding.") from None
        return capability_document

    async def store_capability_document(
        self,
        existing: ServiceRecord,
        capability_document: CapabilityDocument,
        *,
        mark_healthy: bool,
    ) -> ServiceRecord:
        refreshed = existing.model_copy(
            update={
                "capabilities": capability_document.model_dump(mode="json"),
                "last_seen_at": datetime.now(UTC),
                "status": (
                    ServiceStatus.DISABLED if existing.status == ServiceStatus.DISABLED else ServiceStatus.HEALTHY
                )
                if mark_healthy
                else existing.status,
            }
        )
        saved = await self._store.update(existing.service_id, refreshed, expected=existing)
        if self._search_indexer is not None:
            await self._search_indexer.upsert_service_document(saved)
        return saved


class _RegistryRoute(APIRoute):
    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        # ASGI decodes %2F before routing. Match the original segments so a
        # service like "orders/health" stays distinct from the health endpoint.
        raw_path = scope.get("raw_path")
        if not raw_path or b"%2f" not in raw_path.lower():
            return super().matches(scope)
        match, child = super().matches({**scope, "path": raw_path.decode("utf-8", errors="replace")})
        if match != Match.NONE and "service_id" in child["path_params"]:
            child["path_params"]["service_id"] = unquote(child["path_params"]["service_id"])
        return match, child


def create_service_registry_router(
    *,
    service_registry: ServiceRegistryService,
    health_service: StudioHealthRefreshService | None = None,
    prefix: str = "/studio/services",
) -> APIRouter:
    router = APIRouter(route_class=_RegistryRoute)

    async def attach_health(record: ServiceRecord) -> ServiceRecord:
        if health_service is None:
            return record
        return await health_service.build_service_record(record)

    @router.post(prefix, response_model=ServiceRecord, status_code=status.HTTP_201_CREATED)
    async def create_service(request: CreateServiceRequest) -> ServiceRecord:
        try:
            created = await service_registry.create_service(request)
            return await attach_health(created)
        except DuplicateServiceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    async def list_with_health() -> list[ServiceRecord]:
        services = await service_registry.list_services()
        return await health_service.build_service_records(services) if health_service is not None else services

    @router.get(prefix, response_model=ServiceListResponse)
    async def list_services() -> ServiceListResponse:
        services = await list_with_health()
        return ServiceListResponse(count=len(services), services=services)

    @router.get("/studio/gateway/services", response_model=GatewayServiceExportResponse)
    async def list_gateway_services() -> GatewayServiceExportResponse:
        services = await list_with_health()
        exports = gateway_service_exports_from_records(services)
        return GatewayServiceExportResponse(count=len(exports), services=exports)

    @router.get(f"{prefix}" + "/{service_id}/record", response_model=ServiceRecord)
    @router.get(f"{prefix}" + "/{service_id}", response_model=ServiceRecord)
    async def get_service(service_id: str) -> ServiceRecord:
        try:
            record = await service_registry.get_service(service_id)
            return await attach_health(record)
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.patch(f"{prefix}" + "/{service_id}", response_model=ServiceRecord)
    async def update_service(service_id: str, request: UpdateServiceRequest) -> ServiceRecord:
        try:
            updated = await service_registry.update_service(service_id, request)
            return await attach_health(updated)
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (DuplicateServiceError, _ServiceChangedError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete(f"{prefix}" + "/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_service(service_id: str) -> Response:
        try:
            await service_registry.delete_service(service_id)
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post(f"{prefix}" + "/{service_id}/refresh", response_model=ServiceRecord)
    async def refresh_service(service_id: str) -> ServiceRecord:
        try:
            refreshed = await service_registry.refresh_service(service_id)
            if health_service is not None:
                await health_service.refresh_health(service_id, refreshed=refreshed)
                refreshed = await health_service.build_service_record(refreshed)
            return refreshed
        except ServiceNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except _ServiceChangedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except CapabilityRefreshError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return router


def service_record_from_mapping(data: Mapping[str, Any]) -> ServiceRecord:
    payload = json.loads(json.dumps(dict(data)))
    return ServiceRecord.model_validate(payload)


__all__ = [
    "CapabilityFetcher",
    "CapabilityRefreshError",
    "CreateServiceRequest",
    "DuplicateServiceError",
    "GatewayServiceExport",
    "GatewayServiceExportResponse",
    "HttpCapabilityFetcher",
    "LokiLogConfig",
    "OutboundUrlPolicyError",
    "PrometheusMetricsConfig",
    "RedisServiceRegistryStore",
    "ServiceListResponse",
    "ServiceNotFoundError",
    "ServiceRecord",
    "ServiceRegistryService",
    "ServiceRegistryStore",
    "ServiceStatus",
    "StudioOutboundUrlPolicy",
    "TempoTraceConfig",
    "UpdateServiceRequest",
    "create_service_registry_router",
    "gateway_service_export_from_record",
    "normalize_base_url",
    "service_record_from_mapping",
]
