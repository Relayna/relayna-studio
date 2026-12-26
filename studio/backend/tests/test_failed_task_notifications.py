from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, call, patch

import httpx
import pytest
import relayna_studio.app as studio_app
from fastapi.testclient import TestClient
from relayna_studio import create_studio_app, failed_task_notifications, get_studio_runtime
from relayna_studio.failed_task_notifications import (
    FailedTaskEmailClient,
    FailedTaskEmailNotificationConfig,
    FailedTaskEmailNotificationError,
    FailedTaskEmailNotificationService,
    FailedTaskEmailNotificationWorker,
    RedisFailedTaskEmailSettingsStore,
    build_failed_task_email_body,
    build_failed_task_email_title,
)
from relayna_studio.federation import StudioFederationService
from relayna_studio.registry import ServiceStatus
from test_studio_federation import FakeRedis as FederationRedis
from test_studio_federation import make_record


class FakeRedis(FederationRedis):
    def lock(self, key: str, *, timeout: float, blocking: bool) -> AsyncMock:
        assert not blocking
        lock = AsyncMock(timeout=timeout)
        lock.acquire.side_effect = lambda: key not in self.values
        return lock


class FakeFederationService:
    def __init__(
        self,
        items: list[dict[str, object]],
        *,
        pages: dict[str | None, dict[str, object]] | None = None,
    ) -> None:
        self.items = items
        self.pages = pages
        self.calls: list[dict[str, object]] = []

    async def list_failed_tasks(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        if self.pages is not None:
            return self.pages[cast(str | None, kwargs.get("cursor"))]
        return {"items": self.items, "errors": [], "scanned_services": ["payments-api"]}


class RecordingEmailClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[dict[str, object]] = []

    async def send(self, *, receivers: tuple[str, ...], title: str, body: str) -> None:
        self.sent.append({"receivers": receivers, "title": title, "body": body})
        if self.fail:
            raise RuntimeError("email service unavailable")


def failed_task_item() -> dict[str, object]:
    return {
        "service_id": "payments-api",
        "service_name": "Payments API",
        "failure_id": "failure-1",
        "task_id": "task-123",
        "correlation_id": "corr-1",
        "queue_name": "payments.created",
        "dlq_name": "payments.created.dlq",
        "status": "DLQ",
        "failed_at": "2026-05-26T23:00:00Z",
        "error_type": "RuntimeError",
        "error_message": "card processor timeout",
        "worker_id": "worker-1",
        "investigation_status": "unreviewed",
        "retry_status": "not_retried",
    }


def make_notification_service(
    *,
    redis: FakeRedis | None = None,
    federation_service: FakeFederationService | None = None,
    receivers: tuple[str, ...] = ("ops@example.com", "oncall@example.com"),
    email_client: RecordingEmailClient | None = None,
    batch_wait_seconds: int = 0,
    enabled: bool = True,
) -> FailedTaskEmailNotificationService:
    resolved_redis = redis or FakeRedis()
    return FailedTaskEmailNotificationService(
        federation_service=cast(Any, federation_service or FakeFederationService([failed_task_item()])),
        redis=resolved_redis,
        email_client=cast(Any, email_client or RecordingEmailClient()),
        config=FailedTaskEmailNotificationConfig(
            service_url="https://email.example.test/send",
            api_key="secret-key",
            receivers=receivers,
            interval_seconds=0.0,
            timeout_seconds=1.0,
            dedupe_ttl_seconds=3600,
            title_prefix="[Relayna] Failed task",
            default_enabled=enabled,
            default_batch_wait_seconds=batch_wait_seconds,
        ),
        settings_store=RedisFailedTaskEmailSettingsStore(
            resolved_redis,
            default_enabled=enabled,
            default_batch_wait_seconds=batch_wait_seconds,
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("refresh", ["reviewed", "denied", "dropped", "disabled", "replaced", "current"])
async def test_notification_delivery_confirms_reused_candidates_once_per_page(refresh) -> None:
    registry = AsyncMock()
    records = [make_record(service_id=sid) for sid in ("a", "b")]
    current = [record.model_copy(deep=True) for record in records]
    if refresh == "disabled":
        current[0].status = ServiceStatus.DISABLED
    if refresh == "replaced":
        current[0].base_url = "https://replacement.example.test"
    registry.list_services.side_effect = lambda: records if registry.list_services.await_count <= 3 else current
    reads = Counter()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["investigation_status"] == "unreviewed"
        host = request.url.host
        reads[host] += 1
        if host == "b.example.test":
            return httpx.Response(200, json={"items": [{"failure_id": "b"}]})
        rows = [{"failure_id": "a1"}, {"failure_id": "a2"}]
        if reads[host] == 2:
            if refresh == "reviewed":
                rows.pop(0)
            if refresh == "denied":
                return httpx.Response(403)
            if refresh == "dropped":
                raise httpx.ReadError("connection lost")
        return httpx.Response(200, json={"items": [dict(row, task_id=f"read-{reads[host]}") for row in rows]})

    email = RecordingEmailClient()
    worker = make_notification_service(email_client=email)
    worker.config = replace(worker.config, scan_limit=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker.federation_service = StudioFederationService(registry, client)
        expected = {"current": ["a1", "a2"], "reviewed": ["a2"]}.get(refresh, [])
        assert await worker.notify_new_failed_tasks() == 1 + len(expected)
        assert [msg["title"].split(" / ")[1] for msg in email.sent] == ["b", *expected]
        assert all("Task ID: read-2" in msg["body"] for msg in email.sent[1:])
        assert reads == {"a.example.test": 1 if refresh in {"disabled", "replaced"} else 2, "b.example.test": 1}
        if refresh in {"denied", "dropped"}:
            assert await worker.notify_new_failed_tasks() == 2
            assert [msg["title"].split(" / ")[1] for msg in email.sent] == ["b", "a1", "a2"]


@pytest.mark.asyncio
async def test_notification_batch_confirms_the_original_upstream_cursor_before_saving() -> None:
    registry = AsyncMock()
    registry.list_services.return_value = [make_record(service_id="a")]
    cursors = []

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("cursor")
        cursors.append(cursor)
        if cursor is None:
            return httpx.Response(200, json={"items": [], "next_cursor": "filtered"})
        rows = [{"failure_id": "first"}, {"failure_id": "second"}]
        if len(cursors) == 3:
            rows[1]["investigation_status"] = "investigated"
        return httpx.Response(200, json={"items": rows})

    worker = make_notification_service(batch_wait_seconds=300)
    worker.config = replace(worker.config, scan_limit=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker.federation_service = StudioFederationService(registry, client)
        assert await worker.notify_new_failed_tasks() == 0
    assert cursors == [None, "filtered", "filtered"]
    pending = await worker._load_pending_batch()
    assert [row["failure_id"] for row in pending["items"]] == ["first"]


@pytest.mark.asyncio
async def test_notification_skips_refresh_for_already_delivered_and_saved_retries() -> None:
    registry = AsyncMock()
    registry.list_services.return_value = [make_record(service_id=sid) for sid in ("a", "b")]
    reads = Counter()

    def handler(request: httpx.Request) -> httpx.Response:
        reads[request.url.host] += 1
        return httpx.Response(200, json={"items": [{"failure_id": "one"}, {"failure_id": "two"}]})

    email = RecordingEmailClient()
    worker = make_notification_service(email_client=email)
    worker.config = replace(worker.config, scan_limit=1)
    await worker._mark_notified("a", "one")
    await worker._mark_notified("b", "two")
    retry = {"service_id": "a", "failure_id": "two", "task_id": "saved"}
    await worker._save_pending_batch({"items": [retry], "started_at": "2020-01-01T00:00:00Z"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker.federation_service = StudioFederationService(registry, client)
        assert await worker.notify_new_failed_tasks() == 2
        assert "Task ID: saved" in email.sent[0]["body"]
        assert reads == {"a.example.test": 1, "b.example.test": 1}
        assert await worker.notify_new_failed_tasks() == 0
        assert reads == {"a.example.test": 2, "b.example.test": 2}


@pytest.mark.asyncio
async def test_notification_scan_respects_federation_overrides_and_spec_mocks() -> None:
    class RestrictedFederation(StudioFederationService):
        async def list_failed_tasks(self, **kwargs):
            raise PermissionError("denied")

    worker = make_notification_service()
    worker.federation_service = RestrictedFederation(AsyncMock(), AsyncMock())
    with pytest.raises(PermissionError, match="denied"):
        await worker._list_unreviewed_failed_task_items()

    federation = AsyncMock(spec=StudioFederationService)
    federation.list_failed_tasks.return_value = {"items": [failed_task_item()]}
    federation._list_failed_task_page.side_effect = AssertionError("bypassed public filtering")
    worker.federation_service = federation
    assert await worker._list_unreviewed_failed_task_items() == [failed_task_item()]
    federation.list_failed_tasks.assert_awaited_once_with(investigation_status="unreviewed", cursor=None, limit=200)


@pytest.mark.asyncio
async def test_notification_scan_refreshes_old_pages_even_after_a_cache_hit() -> None:
    registry = AsyncMock()
    registry.list_services.return_value = [make_record(service_id="a")]
    reads = []

    def handler(request: httpx.Request) -> httpx.Response:
        ids = ["first", "second", "since-reviewed"] if not reads else ["first", "second", "still-unreviewed"]
        reads.append(request.url)
        return httpx.Response(200, json={"items": [{"failure_id": value} for value in ids]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker = make_notification_service()
        worker.config = replace(worker.config, scan_limit=1)
        worker.federation_service = StudioFederationService(registry, client)
        # Five seconds per merge. A hit on the second merge must not extend the first read's lifetime.
        with patch("relayna_studio.federation.monotonic", side_effect=lambda: registry.list_services.await_count * 5):
            items = await worker._list_unreviewed_failed_task_items()
    assert [item["failure_id"] for item in items] == ["first", "second", "still-unreviewed"]
    assert len(reads) == 2


@pytest.mark.asyncio
async def test_notification_scan_reads_each_page_once_and_refreshes_next_scan() -> None:
    registry = AsyncMock()
    registry.list_services.return_value = [make_record(service_id=sid) for sid in ("a", "b")]
    reads = []
    generation = 1

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["investigation_status"] == "unreviewed"
        cursor = request.url.params.get("cursor")
        reads.append((request.url.host, cursor))
        rows = [3, 2] if cursor is None else [1]
        return httpx.Response(
            200,
            json={
                "items": [{"failure_id": f"{generation}-{i}", "failed_at": str(i)} for i in rows],
                "next_cursor": "next" if cursor is None else None,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker = make_notification_service()
        worker.config = replace(worker.config, scan_limit=1)
        worker.federation_service = StudioFederationService(registry, client)
        for generation in (1, 2):
            reads.clear()
            items = await worker._list_unreviewed_failed_task_items()
            assert [(item["service_id"], item["failure_id"]) for item in items] == [
                (sid, f"{generation}-{i}") for i in (3, 2, 1) for sid in ("b", "a")
            ]
            assert Counter(reads) == Counter(
                (f"{sid}.example.test", cursor) for sid in ("a", "b") for cursor in (None, "next")
            )


@pytest.mark.asyncio
async def test_notification_scan_rechecks_registration_and_retries_failed_reads() -> None:
    registry = AsyncMock()
    records = [make_record(service_id=sid) for sid in ("a", "b", "c", "d", "e")]
    updated = [record.model_copy(deep=True) for record in records]
    updated[0].status = ServiceStatus.DISABLED
    updated[1].base_url = "https://replacement.example.test"
    updated[2] = records[2]
    registry.list_services.side_effect = [records, updated, updated, updated]
    reads = Counter()

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        reads[host] += 1
        if host == "d.example.test" and reads[host] == 1:
            raise httpx.ReadError("dropped")
        if host == "c.example.test":
            if reads[host] > 1:
                return httpx.Response(403)
            # Simulate the registry changing this same object while the first request is in flight.
            records[2]._revision = "new"
        return httpx.Response(200, json={"items": [{"failure_id": host}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        worker = make_notification_service()
        worker.config = replace(worker.config, scan_limit=1)
        worker.federation_service = StudioFederationService(registry, client)
        items = await worker._list_unreviewed_failed_task_items()
    assert [item["failure_id"] for item in items] == [
        "e.example.test",
        "d.example.test",
        "replacement.example.test",
    ]
    assert reads["a.example.test"] == 1
    assert reads["d.example.test"] == 2
    assert reads["c.example.test"] == 3
    assert reads["replacement.example.test"] == 1


@pytest.mark.asyncio
async def test_failed_task_notification_sends_email_and_records_dedupe_marker() -> None:
    redis = FakeRedis()
    email_client = RecordingEmailClient()
    service = make_notification_service(redis=redis, email_client=email_client)

    sent = await service.notify_new_failed_tasks()

    assert sent == 1
    assert len(email_client.sent) == 1
    message = email_client.sent[0]
    assert message["receivers"] == ("ops@example.com", "oncall@example.com")
    assert message["title"] == "[Relayna] Failed task: Payments API / failure-1"
    assert "Task ID: task-123" in str(message["body"])
    assert redis.values["studio:failed_task_email:notified:payments-api:failure-1"]


@pytest.mark.asyncio
async def test_failed_task_notification_deduplicates_repeated_scans() -> None:
    redis = FakeRedis()
    email_client = RecordingEmailClient()
    service = make_notification_service(redis=redis, email_client=email_client)

    assert await service.notify_new_failed_tasks() == 1
    assert await service.notify_new_failed_tasks() == 0

    assert len(email_client.sent) == 1


@pytest.mark.asyncio
async def test_pending_batch_keeps_distinct_pairs_with_the_same_colon_joined_id() -> None:
    first = {"service_id": "team:payments", "failure_id": "failure:2"}
    second = {"service_id": "team", "failure_id": "payments:failure:2"}
    history = AsyncMock()
    history.load_pending.return_value = {"started_at": "2020-01-01T00:00:00Z", "items": [first]}
    history.is_notified.return_value = False
    service = make_notification_service(batch_wait_seconds=30)
    service.history_store = history
    service.federation_service = cast(Any, FakeFederationService([first, second, second]))

    assert await service.notify_new_failed_tasks() == 2
    assert history.mark_notified.await_args_list == [
        call("team:payments", "failure:2", first),
        call("team", "payments:failure:2", second),
    ]


@pytest.mark.asyncio
async def test_redis_markers_preserve_simple_ids_and_never_suppress_a_colliding_pair() -> None:
    redis = FakeRedis()
    redis.values["studio:failed_task_email:notified:payments-api:failure-1"] = "retained"
    redis.values["studio:failed_task_email:notified:a:b:c"] = "ambiguous"
    service = make_notification_service(redis=redis)
    first = {"service_id": "a:b", "failure_id": "c"}
    second = {"service_id": "a", "failure_id": "b:c"}
    federation = FakeFederationService([failed_task_item(), first])
    service.federation_service = cast(Any, federation)

    assert await service.notify_new_failed_tasks() == 1
    federation.items.append(second)
    assert await service.notify_new_failed_tasks() == 1
    assert await service.notify_new_failed_tasks() == 0
    assert redis.values["studio:failed_task_email:notified:a:b:c"] == "ambiguous"
    assert redis.values['studio:failed_task_email:notified-v2:["a:b","c"]']
    assert redis.values['studio:failed_task_email:notified-v2:["a","b:c"]']


@pytest.mark.asyncio
async def test_failed_task_notification_indexes_pending_once_and_keeps_first_seen_order() -> None:
    pending = failed_task_item()
    second = {**pending, "failure_id": "failure-2"}
    other_service = {**pending, "service_id": "orders-api"}
    history = AsyncMock()
    history.load_pending.return_value = {"started_at": "", "items": [pending]}
    history.is_notified.side_effect = [False, False, True, False]
    service = make_notification_service(batch_wait_seconds=300)
    service.history_store = history
    service.federation_service = cast(
        Any,
        FakeFederationService(
            [],
            pages={
                None: {"items": [second, {**pending, "task_id": "newer"}], "next_cursor": "next"},
                "next": {
                    "items": [
                        {"service_id": "orders-api", "failure_id": "sent"},
                        other_service,
                        {**second, "failure_id": " failure-2 ", "task_id": "duplicate"},
                    ]
                },
            },
        ),
    )

    with patch.object(failed_task_notifications, "_item_key", wraps=failed_task_notifications._item_key) as key:
        assert await service.notify_new_failed_tasks() == 0

    assert history.is_notified.await_args_list == [
        call("payments-api", "failure-1"),
        call("payments-api", "failure-2"),
        call("orders-api", "sent"),
        call("orders-api", "failure-1"),
    ]
    history.save_pending.assert_awaited_once()
    assert history.save_pending.await_args.args[0]["items"] == [pending, second, other_service]
    assert key.call_count <= 6  # One pending item and five candidates across both pages.


@pytest.mark.asyncio
async def test_failed_task_notification_pages_beyond_notified_first_page() -> None:
    redis = FakeRedis()
    email_client = RecordingEmailClient()
    item_two = {**failed_task_item(), "failure_id": "failure-2", "task_id": "task-456"}
    federation_service = FakeFederationService(
        [],
        pages={
            None: {"items": [failed_task_item()], "next_cursor": "cursor-2"},
            "cursor-2": {"items": [item_two], "next_cursor": None},
        },
    )
    service = make_notification_service(
        redis=redis,
        email_client=email_client,
        receivers=("ops@example.com",),
        federation_service=federation_service,
    )
    await service._mark_notified("payments-api", "failure-1")

    assert await service.notify_new_failed_tasks() == 1

    assert [call.get("cursor") for call in federation_service.calls] == [None, "cursor-2"]
    assert len(email_client.sent) == 1
    assert email_client.sent[0]["title"] == "[Relayna] Failed task: Payments API / failure-2"


@pytest.mark.asyncio
async def test_failed_task_notification_retries_when_email_send_fails() -> None:
    redis = FakeRedis()
    failing_client = RecordingEmailClient(fail=True)
    service = make_notification_service(redis=redis, email_client=failing_client)

    assert await service.notify_new_failed_tasks() == 0
    assert "studio:failed_task_email:notified:payments-api:failure-1" not in redis.values
    assert json.loads(redis.values["studio:failed_task_email:pending"])["items"] == [failed_task_item()]

    service.email_client = cast(Any, RecordingEmailClient())

    assert await service.notify_new_failed_tasks() == 1
    assert "studio:failed_task_email:pending" not in redis.values
    assert await service.notify_new_failed_tasks() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("wait", [0, 60])
async def test_restart_retries_only_unmarked_items_even_if_missing_from_scan(wait: int) -> None:
    client = RecordingEmailClient()
    service = make_notification_service(email_client=client, batch_wait_seconds=wait)
    sent = failed_task_item()
    retry = {**sent, "failure_id": "retry"}
    await service._save_pending_batch({"started_at": "2000-01-01T00:00:00Z", "items": [sent, retry]})
    await service._mark_notified("payments-api", "failure-1")

    assert await service.notify_new_failed_tasks() == 1
    assert len(client.sent) == 1
    assert "Failure ID: retry" in str(client.sent[0]["body"])
    assert "Failure ID: failure-1" not in str(client.sent[0]["body"])
    assert await service._is_notified("payments-api", "retry")
    assert (await service._load_pending_batch())["items"] == []


@pytest.mark.asyncio
async def test_repaired_batch_start_survives_poll_until_deadline() -> None:
    service = make_notification_service(batch_wait_seconds=60)
    await service._save_pending_batch({"started_at": "bad", "items": [failed_task_item()]})
    start = datetime(2026, 1, 1, tzinfo=UTC)
    with patch.object(failed_task_notifications, "datetime", wraps=datetime) as clock:
        clock.now.return_value = start
        assert await service.notify_new_failed_tasks() == 0
        assert (await service._load_pending_batch())["started_at"] == start.isoformat()
        clock.now.return_value = start + timedelta(seconds=59)
        assert await service.notify_new_failed_tasks() == 0
        clock.now.return_value = start + timedelta(seconds=60)
        assert await service.notify_new_failed_tasks() == 1


@pytest.mark.asyncio
async def test_failed_task_notification_skips_when_lock_is_held() -> None:
    redis = FakeRedis()
    await redis.set("studio:failed_task_email:batch:lock", "locked")
    email_client = RecordingEmailClient()
    service = make_notification_service(redis=redis, email_client=email_client)

    assert await service.notify_new_failed_tasks() == 0
    assert email_client.sent == []


@pytest.mark.asyncio
async def test_failed_task_notification_batches_until_wait_period_expires() -> None:
    redis = FakeRedis()
    email_client = RecordingEmailClient()
    service = make_notification_service(redis=redis, email_client=email_client, batch_wait_seconds=60)

    assert await service.notify_new_failed_tasks() == 0
    assert email_client.sent == []
    assert "studio:failed_task_email:pending" in redis.values

    pending = {
        "started_at": "2000-01-01T00:00:00+00:00",
        "items": [failed_task_item()],
    }
    await redis.set("studio:failed_task_email:pending", json.dumps(pending))

    assert await service.notify_new_failed_tasks() == 1
    assert len(email_client.sent) == 1
    assert email_client.sent[0]["title"] == "[Relayna] Failed task: Payments API / failure-1"
    assert "studio:failed_task_email:pending" not in redis.values


@pytest.mark.asyncio
async def test_failed_task_notification_batches_multiple_failures_in_one_email() -> None:
    redis = FakeRedis()
    email_client = RecordingEmailClient()
    item_two = {**failed_task_item(), "failure_id": "failure-2", "task_id": "task-456"}
    service = make_notification_service(
        redis=redis,
        email_client=email_client,
        receivers=("ops@example.com",),
        federation_service=FakeFederationService([failed_task_item(), item_two]),
        batch_wait_seconds=1,
    )
    await redis.set(
        "studio:failed_task_email:pending",
        json.dumps({"started_at": "2000-01-01T00:00:00+00:00", "items": []}),
    )

    assert await service.notify_new_failed_tasks() == 2

    assert len(email_client.sent) == 1
    assert email_client.sent[0]["title"] == "[Relayna] Failed task: 2 failed tasks"
    assert "Task ID: task-123" in str(email_client.sent[0]["body"])
    assert "Task ID: task-456" in str(email_client.sent[0]["body"])


@pytest.mark.asyncio
async def test_failed_task_notification_respects_runtime_disabled_setting() -> None:
    email_client = RecordingEmailClient()
    service = make_notification_service(email_client=email_client, enabled=False)

    assert await service.notify_new_failed_tasks() == 0
    assert email_client.sent == []


@pytest.mark.asyncio
async def test_failed_task_email_client_posts_expected_payload_and_rejects_non_success() -> None:
    requests: list[httpx.Request] = []
    status = 202

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        email_client = FailedTaskEmailClient(
            http_client=client,
            service_url="https://email.example.test/send",
            api_key="secret-key",
            timeout_seconds=1.0,
        )
        await email_client.send(receivers=("ops@example.com",), title="Failure", body="Body")

        for status in (500, 503):
            with pytest.raises(FailedTaskEmailNotificationError, match=f"HTTP {status}"):
                await email_client.send(receivers=("ops@example.com",), title="Failure", body="Body")

    assert requests[0].url == "https://email.example.test/send"
    assert requests[0].headers["X-API-Key"] == "secret-key"
    assert requests[0].read() == b'{"receivers":["ops@example.com"],"title":"Failure","body":"Body"}'


def test_failed_task_email_content_uses_failed_task_fields() -> None:
    item = failed_task_item()

    assert build_failed_task_email_title(item, title_prefix="[Relayna] Failed task") == (
        "[Relayna] Failed task: Payments API / failure-1"
    )
    body = build_failed_task_email_body(item)
    assert "Service: Payments API" in body
    assert "Error Message: card processor timeout" in body


@pytest.mark.asyncio
async def test_failed_task_email_worker_logs_and_continues_after_failure(caplog: pytest.LogCaptureFixture) -> None:
    class FlakyNotificationService:
        def __init__(self) -> None:
            self.calls = 0
            self.worker: FailedTaskEmailNotificationWorker | None = None

        async def notify_new_failed_tasks(self) -> int:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary notification failure")
            assert self.worker is not None
            self.worker.stop()
            return 0

    notification_service = FlakyNotificationService()
    worker = FailedTaskEmailNotificationWorker(
        notification_service=cast(Any, notification_service),
        interval_seconds=0.0,
    )
    notification_service.worker = worker

    with caplog.at_level("ERROR"):
        await asyncio.wait_for(worker.run_forever(), timeout=1.0)

    assert notification_service.calls == 2
    assert "Failed-task email notification iteration failed." in caplog.text


def make_email_app(monkeypatch: pytest.MonkeyPatch, **overrides):
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    return create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        health_refresh_interval_seconds=None,
        retention_prune_interval_seconds=None,
        failed_task_email_service_url="https://email.example.test/send",
        failed_task_email_api_key="secret-key",
        failed_task_email_receivers=("ops@example.com",),
        failed_task_email_interval_seconds=60.0,
        **overrides,
    )


def test_studio_runtime_builds_failed_task_email_worker_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_email_app(monkeypatch, failed_task_email_enabled=True)
    with TestClient(app):
        runtime = get_studio_runtime(app)
        assert runtime.failed_task_email_worker is not None


def test_failed_task_email_settings_routes_read_and_update_runtime_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_email_app(monkeypatch)
    with TestClient(app) as client:
        get_response = client.get("/studio/failed-task-email-settings")
        assert get_response.status_code == 200
        assert get_response.json() == {
            "configured": True,
            "enabled": False,
            "batch_wait_seconds": 0,
            "max_batch_wait_seconds": 604800,
            "receivers": ["ops@example.com"],
        }

        patch_response = client.patch(
            "/studio/failed-task-email-settings",
            json={"enabled": True, "batch_wait_seconds": 3600},
        )
        assert patch_response.status_code == 200
        assert patch_response.json()["enabled"] is True
        assert patch_response.json()["batch_wait_seconds"] == 3600
