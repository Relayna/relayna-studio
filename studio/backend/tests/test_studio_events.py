from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest
import redis_test_support
import relayna_studio.app as studio_app
from fastapi.testclient import TestClient
from redis_transaction import RedisTransactions
from relayna_studio import ServiceRecord, ServiceStatus, create_studio_app, get_studio_runtime
from relayna_studio.events import (
    RedisStudioEventStore,
    StudioEventEnvelope,
    StudioEventIngestService,
    StudioEventStream,
    StudioPullSyncWorker,
)
from test_studio_federation import install_service, make_capability_document, make_record

from relayna.observability import RelaynaServiceEvent, ServiceEventSourceKind, StudioEventIngestMethod


class FakePubSub:
    def __init__(self, redis: FakeRedis) -> None:
        self._redis = redis
        self._channels: set[str] = set()
        self._messages: list[dict[str, object]] = []
        self.closed = False

    async def subscribe(self, *channels: str) -> None:
        self._messages[:0] = [{"type": "subscribe", "channel": channel.encode()} for channel in channels]
        self._channels.update(channels)
        self._redis.pubsubs.append(self)

    async def unsubscribe(self, *channels: str) -> None:
        self._channels.difference_update(channels)

    async def close(self) -> None:
        self.closed = True

    async def get_message(self, timeout: float | None = None) -> dict[str, object] | None:
        del timeout
        if self._messages:
            return self._messages.pop(0)
        await asyncio.sleep(0)
        return None

    async def listen(self) -> AsyncIterator[dict[str, object]]:
        while True:
            message = await self.get_message()
            if message is not None:
                yield message
            await asyncio.sleep(0)

    def push(self, channel: str, payload: str) -> None:
        if channel in self._channels:
            self._messages.append({"type": "message", "data": payload})


class FakePipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self._redis = redis
        self._ops: list[tuple[str, tuple[object, ...]]] = []

    def lpush(self, key: str, payload: str) -> None:
        self._ops.append(("lpush", (key, payload)))

    def ltrim(self, key: str, start: int, stop: int) -> None:
        self._ops.append(("ltrim", (key, start, stop)))

    def expire(self, key: str, ttl: int) -> None:
        self._ops.append(("expire", (key, ttl)))

    def publish(self, channel: str, payload: str) -> None:
        self._ops.append(("publish", (channel, payload)))

    def set(self, key: str, value: str) -> None:
        self._ops.append(("set", (key, value)))

    async def execute(self) -> list[object]:
        results: list[object] = []
        for op, args in self._ops:
            if op == "lpush":
                key, payload = args
                self._redis.lists.setdefault(str(key), []).insert(0, str(payload))
                results.append(1)
            elif op == "ltrim":
                key, start, stop = args
                items = self._redis.lists.get(str(key), [])
                self._redis.lists[str(key)] = items[int(start) : int(stop) + 1]
                results.append(True)
            elif op == "expire":
                key, ttl = args
                self._redis.expirations[str(key)] = int(ttl)
                results.append(True)
            elif op == "publish":
                channel, payload = args
                for pubsub in self._redis.pubsubs:
                    pubsub.push(str(channel), str(payload))
                results.append(1)
            elif op == "set":
                key, value = args
                self._redis.values[str(key)] = str(value)
                results.append(True)
        return results


class FakeRedis(RedisTransactions):
    instances: list[FakeRedis] = []

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.lists: dict[str, list[str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.expirations: dict[str, int] = {}
        self.pubsubs: list[FakePubSub] = []
        self.get_calls = 0
        self.mget_calls: list[list[str]] = []

    @classmethod
    def from_url(cls, url: str) -> FakeRedis:
        return cls()

    async def get(self, key: str) -> str | None:
        self.get_calls += 1
        return self.values.get(key)

    async def mget(self, keys: list[str]) -> list[str | None]:
        self.mget_calls.append(list(keys))
        return [self.values.get(key) for key in keys]

    async def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.values:
            return False
        self.values[key] = value
        if ex is not None:
            self.expirations[key] = ex
        return True

    delete = redis_test_support.delete
    sadd = redis_test_support.sadd
    srem = redis_test_support.srem
    smembers = redis_test_support.smembers

    async def lrange(self, key: str, start: int, stop: int) -> list[str]:
        items = self.lists.get(key, [])
        return items[int(start) : int(stop) + 1]

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)

    def pubsub(self) -> FakePubSub:
        return FakePubSub(self)

    async def aclose(self) -> None:
        pass


def test_studio_ingest_route_dedupes_and_marks_out_of_order(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    app = create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        push_ingest_enabled=True,
    )

    with TestClient(app) as client:
        install_service(app, make_record(service_id="payments-api"))

        completed = {
            "service_id": "payments-api",
            "ingest_method": "push",
            "event": {
                "cursor": "evt-2",
                "task_id": "task-123",
                "event_type": "status.completed",
                "source_kind": "status",
                "component": "status",
                "timestamp": "2026-04-10T01:00:00Z",
                "event_id": "evt-2",
                "payload": {"status": "completed"},
            },
        }
        received = {
            "service_id": "payments-api",
            "ingest_method": "push",
            "event": {
                "cursor": "obs-1",
                "task_id": "task-123",
                "event_type": "TaskMessageReceived",
                "source_kind": "observation",
                "component": "consumer",
                "timestamp": "2026-04-10T00:30:00Z",
                "event_id": "obs-1",
                "payload": {"detail": "received"},
            },
        }
        response = client.post(
            "/studio/ingest/events",
            json={"events": [completed, received, completed]},
        )

        assert response.status_code == 200
        assert response.json() == {"inserted": 2, "duplicate": 1, "invalid": 0}

        task_events = client.get("/studio/tasks/payments-api/task-123/events")
        assert task_events.status_code == 200
        assert task_events.json()["count"] == 2
        assert task_events.json()["items"][0]["event_type"] == "status.completed"
        assert task_events.json()["items"][1]["event_type"] == "TaskMessageReceived"
        assert task_events.json()["items"][1]["out_of_order"] is True

        service_events = client.get("/studio/services/payments-api/events", params={"source_kind": "observation"})
        assert service_events.status_code == 200
        assert service_events.json()["count"] == 1
        assert service_events.json()["items"][0]["source_kind"] == "observation"

        ranged_service_events = client.get(
            "/studio/services/payments-api/events",
            params={"from": "2026-04-10T00:45:00Z", "to": "2026-04-10T01:15:00Z"},
        )
        assert ranged_service_events.status_code == 200
        assert ranged_service_events.json()["count"] == 1
        assert ranged_service_events.json()["items"][0]["event_type"] == "status.completed"


def test_studio_ingest_route_is_disabled_by_default(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    app = create_studio_app(redis_url="redis://studio-test/0", pull_sync_interval_seconds=None)

    with TestClient(app) as client:
        response = client.post("/studio/ingest/events", json={"events": []})

    assert response.status_code == 403
    assert response.json()["detail"] == "Push event ingest is disabled."


@pytest.mark.parametrize(
    ("first_timestamp", "expected_latest"),
    [
        pytest.param("2026-04-10T01:00:00+02:00", "2026-04-09T23:30:00Z", id="chronological"),
        pytest.param("2026-04-10T01:30:00+02:00", "2026-04-10T01:30:00+02:00", id="equal-instants"),
    ],
)
@pytest.mark.asyncio
async def test_event_store_compares_mixed_offsets(first_timestamp: str, expected_latest: str) -> None:
    store = RedisStudioEventStore(FakeRedis(), prefix="studio-events", ttl_seconds=60, history_maxlen=10)

    first = StudioEventEnvelope(
        service_id="payments-api",
        ingest_method=StudioEventIngestMethod.PUSH,
        event=RelaynaServiceEvent(
            cursor="evt-1",
            task_id="task-123",
            event_type="status.processing",
            source_kind=ServiceEventSourceKind.STATUS,
            component="status",
            timestamp=first_timestamp,
            event_id="evt-1",
            payload={"status": "processing"},
        ),
    )
    second = StudioEventEnvelope(
        service_id="payments-api",
        ingest_method=StudioEventIngestMethod.PUSH,
        event=RelaynaServiceEvent(
            cursor="evt-2",
            task_id="task-123",
            event_type="status.completed",
            source_kind=ServiceEventSourceKind.STATUS,
            component="status",
            timestamp="2026-04-09T23:30:00Z",
            event_id="evt-2",
            payload={"status": "completed"},
        ),
    )

    assert await store.insert_event(first) is True
    assert await store.insert_event(second) is True

    snapshot = await store.get_service_activity_snapshot("payments-api")
    events = await store.list_task_events("payments-api", "task-123")

    assert snapshot.latest_status_event_at == expected_latest
    assert events.items[0].event_id == "evt-2"
    assert events.items[0].out_of_order is False
    assert events.items[1].event_id == "evt-1"


PROCESSING_EVENT = {
    "cursor": "evt-1",
    "task_id": "task-123",
    "event_type": "status.processing",
    "source_kind": "status",
    "component": "status",
    "timestamp": "2026-04-10T01:00:00Z",
    "event_id": "evt-1",
    "payload": {"status": "processing"},
}
COMPLETED_EVENT = {
    "cursor": "evt-2",
    "task_id": "task-123",
    "event_type": "status.completed",
    "source_kind": "status",
    "component": "status",
    "timestamp": "2026-04-10T02:00:00Z",
    "event_id": "evt-2",
    "payload": {"status": "completed"},
}


def feed_page(*items: dict, next_cursor: str | None = None) -> httpx.Response:
    return httpx.Response(200, json={"count": len(items), "items": items, "next_cursor": next_cursor})


def make_pull_app(handler):
    return create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        federation_client_factory=lambda timeout: httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
        ),
    )


def test_studio_pull_sync_ingests_service_feed(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/events/feed"
        assert request.url.params["limit"] == "200"
        return feed_page(PROCESSING_EVENT)

    app = make_pull_app(handler)

    with TestClient(app) as client:
        install_service(
            app,
            make_record(
                service_id="payments-api",
                status=ServiceStatus.HEALTHY,
                capabilities=make_capability_document(supported_routes=["events.feed"]),
            ),
        )
        runtime = get_studio_runtime(app)
        asyncio.run(runtime.event_ingest_service.sync_registered_services())

        response = client.get("/studio/services/payments-api/events")
        assert response.status_code == 200
        assert response.json()["count"] == 1
        assert response.json()["items"][0]["ingest_method"] == "pull"
        assert asyncio.run(runtime.event_store.get_pull_cursor("payments-api")) == "evt-1"


def test_studio_pull_sync_refuses_stored_disallowed_base_url_before_request(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, json={"items": [], "next_cursor": None})

    app = make_pull_app(handler)

    with TestClient(app):
        runtime = get_studio_runtime(app)
        service: ServiceRecord = make_record(
            service_id="unsafe-api",
            base_url="http://10.0.0.10:8000",
            status=ServiceStatus.HEALTHY,
            capabilities=make_capability_document(supported_routes=["events.feed"]),
        )
        with pytest.raises(RuntimeError, match="allowlist"):
            asyncio.run(runtime.event_ingest_service.sync_service(service))

    assert requests == []


def test_studio_pull_sync_advances_existing_cursor(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    request_limits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/events/feed"
        request_limits.append(request.url.params["limit"])
        if len(request_limits) == 1:
            return feed_page(PROCESSING_EVENT)
        if len(request_limits) in {2, 4}:
            return feed_page(COMPLETED_EVENT, next_cursor="evt-2")
        return feed_page(COMPLETED_EVENT, PROCESSING_EVENT)

    app = make_pull_app(handler)

    with TestClient(app) as client:
        install_service(
            app,
            make_record(
                service_id="payments-api",
                status=ServiceStatus.HEALTHY,
                capabilities=make_capability_document(supported_routes=["events.feed"]),
            ),
        )
        runtime = get_studio_runtime(app)
        asyncio.run(runtime.event_ingest_service.sync_registered_services())
        assert asyncio.run(runtime.event_store.get_pull_cursor("payments-api")) == "evt-1"

        asyncio.run(runtime.event_ingest_service.sync_registered_services())

        response = client.get("/studio/services/payments-api/events")
        assert response.status_code == 200
        assert response.json()["count"] == 2
        assert response.json()["items"][0]["event_id"] == "evt-2"
        assert asyncio.run(runtime.event_store.get_pull_cursor("payments-api")) == "evt-2"

        asyncio.run(runtime.event_ingest_service.sync_registered_services())
        unchanged = client.get("/studio/services/payments-api/events")
        assert unchanged.json()["count"] == 2
        assert request_limits == ["200", "1", "200", "1"]


@pytest.mark.asyncio
async def test_pull_sync_bounds_workers_and_continues_past_stalled_and_failed_feeds(monkeypatch) -> None:
    caps = make_capability_document(supported_routes=["events.feed"])
    services = [make_record(service_id=f"feed{i}", capabilities=caps) for i in range(40)]
    registry = AsyncMock()
    registry.list_services.return_value = [
        make_record(service_id="disabled", status=ServiceStatus.DISABLED, capabilities=caps),
        make_record(service_id="unsupported"),
        make_record(service_id="invalid", base_url="https://gateway.test/bad\x01path", capabilities=caps),
        *services,
    ]
    store = RedisStudioEventStore(FakeRedis())
    active = peak = 0

    def track(method):
        async def operation(*args):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0)
                return await method(*args)
            finally:
                active -= 1

        return operation

    for name in ("get_pull_cursor", "insert_event", "set_pull_cursor"):
        monkeypatch.setattr(store, name, track(getattr(store, name)))

    requests = []
    workers = set()
    last_started = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        service_id = request.url.host.split(".")[0]
        requests.append(service_id)
        workers.add(asyncio.current_task())
        if service_id == "feed0":
            await last_started.wait()
        elif service_id == "feed1":
            raise httpx.ReadError("dropped")
        elif service_id == "feed39":
            last_started.set()
        await asyncio.sleep(0)
        return feed_page(PROCESSING_EVENT)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ingest = StudioEventIngestService(registry, store, client, pull_storage_slots=asyncio.Semaphore(2))
        await asyncio.wait_for(ingest.sync_registered_services(), timeout=2)

    assert len(workers) == 16
    assert peak == 2
    assert sorted(requests) == sorted(service.service_id for service in services)
    for service in services:
        expected = None if service.service_id == "feed1" else "evt-1"
        assert await store.get_pull_cursor(service.service_id) == expected


@pytest.mark.asyncio
async def test_pull_sync_serializes_shared_gateway_without_blocking_other_origins() -> None:
    caps = make_capability_document(supported_routes=["events.feed"])
    paths = [f"https://gateway.test{':443' if i % 2 else ''}/svc{i}" for i in range(32)]
    paths.extend(["http://gateway.test/plain", "https://gateway.test:8443/other", "https://independent.test/api"])
    registry = AsyncMock()
    registry.list_services.return_value = [
        make_record(service_id=f"feed{i}", capabilities=caps, base_url=url) for i, url in enumerate(paths)
    ]
    store = RedisStudioEventStore(FakeRedis())
    requests = []
    others = set()
    release = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        url = request.url
        requests.append(url.path)
        if url.path == "/svc0/events/feed":
            await release.wait()
            requests.append("first failed")
            return httpx.Response(429)
        if not url.path.startswith("/svc"):
            others.add(url.path)
            if len(others) == 3:
                release.set()
        return feed_page(PROCESSING_EVENT)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ingest = StudioEventIngestService(registry, store, client)
        await asyncio.wait_for(ingest.sync_registered_services(), timeout=2)

    assert sorted(requests[:4]) == sorted(
        ["/svc0/events/feed", "/plain/events/feed", "/other/events/feed", "/api/events/feed"]
    )
    assert requests[4] == "first failed"
    assert requests[5:] == [f"/svc{i}/events/feed" for i in range(1, 32)]
    assert await store.get_pull_cursor("feed0") is None
    assert await store.get_pull_cursor("feed1") == "evt-1"


@pytest.mark.asyncio
async def test_pull_sync_rotates_ready_origins(monkeypatch) -> None:
    monkeypatch.setattr("relayna_studio.events._PULL_WORKERS", 1)
    caps = make_capability_document(supported_routes=["events.feed"])
    registry = AsyncMock()
    registry.list_services.return_value = [
        make_record(service_id=sid, base_url=f"https://{sid[0]}.test/{sid}", capabilities=caps)
        for sid in ("a1", "a2", "a3", "b1", "b2")
    ]
    order = []

    async def handler(request: httpx.Request) -> httpx.Response:
        order.append(request.url.path.split("/")[1])
        return feed_page()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ingest = StudioEventIngestService(registry, RedisStudioEventStore(FakeRedis()), client)
        await ingest.sync_registered_services()
    assert order == ["a1", "b1", "a2", "b2", "a3"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_feed", [False, True])
async def test_pull_cancellation_drains_workers_before_unlocking(cancel_feed: bool) -> None:
    caps = make_capability_document(supported_routes=["events.feed"])
    registry = AsyncMock()
    registry.list_services.return_value = [make_record(service_id=sid, capabilities=caps) for sid in ("a", "b")]
    registry.list_services.return_value.append(
        make_record(service_id="queued", base_url="https://a.example.test/queued", capabilities=caps)
    )
    started = asyncio.Event()
    actions = []

    class Coordinator:
        @asynccontextmanager
        async def try_lock(self, name):
            try:
                yield True
            finally:
                actions.append("unlock")

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/queued/"):
            actions.append("queued sibling started")
            return feed_page()
        if request.url.host == "a.example.test":
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.01)
                actions.append("drained")
        await started.wait()
        if cancel_feed:
            raise asyncio.CancelledError
        await asyncio.Event().wait()
        return feed_page()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ingest = StudioEventIngestService(registry, RedisStudioEventStore(FakeRedis()), client)
        worker = StudioPullSyncWorker(ingest, coordinator=Coordinator())
        task = asyncio.create_task(worker.run_forever())
        await asyncio.wait_for(started.wait(), timeout=2)
        if not cancel_feed:
            task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)
    assert actions == ["drained", "unlock"]


@pytest.mark.asyncio
async def test_pull_sync_worker_logs_and_continues_after_sync_failure(caplog: pytest.LogCaptureFixture) -> None:
    class FlakyIngestService:
        def __init__(self) -> None:
            self.calls = 0
            self.worker: StudioPullSyncWorker | None = None

        async def sync_registered_services(self) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary sync failure")
            assert self.worker is not None
            self.worker.stop()

    ingest_service = FlakyIngestService()
    worker = StudioPullSyncWorker(ingest_service=ingest_service, interval_seconds=0.0)
    ingest_service.worker = worker

    with caplog.at_level("ERROR"):
        await asyncio.wait_for(worker.run_forever(), timeout=1.0)

    assert ingest_service.calls == 2
    assert "Studio pull-sync iteration failed." in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("task", [True, False])
async def test_studio_event_stream_emits_live_inserted_items(task: bool) -> None:
    store = RedisStudioEventStore(FakeRedis(), prefix="studio-events", ttl_seconds=60, history_maxlen=10)
    stream = StudioEventStream(event_store=store, keepalive_interval_seconds=None)
    envelope = StudioEventEnvelope(
        service_id="payments-api",
        ingest_method=StudioEventIngestMethod.PUSH,
        event=RelaynaServiceEvent(
            cursor="evt-1",
            task_id="task-123",
            event_type="status.completed",
            source_kind=ServiceEventSourceKind.STATUS,
            component="status",
            timestamp="2026-04-10T01:00:00Z",
            event_id="evt-1",
            payload={"status": "completed"},
        ),
    )

    generator = stream.stream_task("payments-api", "task-123") if task else stream.stream_service("payments-api")
    ready = await anext(generator)
    assert ready == b"event: ready\ndata: {}\n\n"

    # The subscriber may pause after ready while a publisher writes the next event.
    assert not store.redis.pubsubs[0]._messages
    await store.insert_event(envelope)
    chunk = await asyncio.wait_for(anext(generator), timeout=1.0)
    await generator.aclose()
    assert store.redis.pubsubs[0].closed

    assert b"status.completed" in chunk
    assert b"task-123" in chunk


@pytest.mark.asyncio
async def test_stream_requires_acknowledgement_of_legacy_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    store = RedisStudioEventStore(FakeRedis())
    pubsub = store.redis.pubsub()
    subscribe = pubsub.subscribe

    async def wrong_confirmation(*channels: str) -> None:
        await subscribe(*channels)
        pubsub._messages[-1]["channel"] = "wrong"

    monkeypatch.setattr(store.redis, "pubsub", lambda: pubsub)
    monkeypatch.setattr(pubsub, "subscribe", wrong_confirmation)
    stream = StudioEventStream(event_store=store).stream_task("team:svc", "task")
    with pytest.raises(RuntimeError, match="did not confirm"):
        await anext(stream)
    assert pubsub.closed


@pytest.mark.asyncio
async def test_replayed_event_after_payload_expiry_does_not_repeat_service_cursor() -> None:
    redis = FakeRedis()
    store = RedisStudioEventStore(redis, ttl_seconds=60)
    latest = StudioEventEnvelope(
        service_id="svc",
        ingest_method="push",
        event=RelaynaServiceEvent(
            cursor="a",
            event_id="a",
            task_id="task",
            event_type="status.changed",
            source_kind="status",
            timestamp="2026-04-10T01:00:00Z",
        ),
    )
    older = latest.model_copy(deep=True)
    older.event.event_id = "b"
    older.event.timestamp = "2026-04-10T00:00:00Z"
    assert await store.insert_event(latest)
    assert await store.insert_event(older)
    await redis.delete(store.event_key("svc:status:a"))
    assert await store.insert_event(latest)

    first = await store.list_service_events("svc", limit=1)
    assert first.next_cursor == "svc:status:a"
    second = await store.list_service_events("svc", limit=1, before=first.next_cursor)
    assert [item.event_id for item in second.items] == ["b"]
    assert second.next_cursor is None


@pytest.mark.asyncio
async def test_event_history_uses_one_batch_read_for_the_retained_window() -> None:
    redis = FakeRedis()
    store = RedisStudioEventStore(redis, prefix="studio-events", ttl_seconds=60, history_maxlen=10)
    assert await store._get_service_activity_snapshots([]) == []
    assert (await store.list_task_events("payments-api", "missing-task")).items == []
    for index in range(3):
        await store.insert_event(
            StudioEventEnvelope(
                service_id="payments-api",
                ingest_method=StudioEventIngestMethod.PUSH,
                event=RelaynaServiceEvent(
                    cursor=f"evt-{index}",
                    task_id="task-123",
                    event_type="status.processing",
                    source_kind=ServiceEventSourceKind.STATUS,
                    component="status",
                    timestamp=f"2026-04-10T01:0{index}:00Z",
                    event_id=f"evt-{index}",
                    payload={"status": "processing"},
                ),
            )
        )

    redis.get_calls = 0
    redis.mget_calls.clear()
    response = await store.list_task_events("payments-api", "task-123")

    assert [item.event_id for item in response.items] == ["evt-2", "evt-1", "evt-0"]
    assert redis.get_calls == 0
    assert len(redis.mget_calls) == 1
    assert len(redis.mget_calls[0]) == 3


@pytest.mark.asyncio
async def test_retained_shared_history_is_filtered_before_paging_and_timestamp_comparison():
    redis = FakeRedis()
    store = RedisStudioEventStore(redis, history_maxlen=3)
    legacy = "studio:events:task:a:b:c"
    assert store.task_history_key("a", "c") == "studio:events:task:a:c:history"
    assert store.task_history_key("a:b", "c") != store.task_history_key("a", "b:c")
    assert store.task_latest_timestamp_key("a:b", "c") != store.task_latest_timestamp_key("a", "b:c")

    def envelope(service_id, task_id, minute):
        return StudioEventEnvelope(
            service_id=service_id,
            ingest_method="push",
            event=RelaynaServiceEvent(
                cursor=str(minute),
                task_id=task_id,
                event_type="status.changed",
                source_kind="status",
                timestamp=f"2026-04-10T01:{minute:02}:00Z",
                event_id=str(minute),
            ),
        )

    # Reconstruct the mixed list and shared high-water mark from v1.18.1.
    for service_id, task_id, minute in [("a:b", "c", 10), ("a", "b:c", 50), ("a:b", "c", 20)]:
        assert await store.insert_event(envelope(service_id, task_id, minute))
        key = store.task_history_key(service_id, task_id)
        redis.lists.setdefault(f"{legacy}:history", []).insert(0, redis.lists.pop(key)[0])
        del redis.values[store.task_latest_timestamp_key(service_id, task_id)]
    redis.values[f"{legacy}:latest-timestamp"] = "2026-04-10T01:50:00Z"
    assert not await store.insert_event(envelope("a:b", "c", 20))
    assert await store.insert_event(envelope("a:b", "c", 30))
    assert await store.insert_event(envelope("a", "b:c", 40))
    page = await store.list_task_events("a:b", "c", limit=1)
    assert page.items[0].event_id == "30" and not page.items[0].out_of_order
    assert page.next_cursor == "a:b:status:30"
    older = await store.list_task_events("a:b", "c", before=page.next_cursor)
    assert [item.event_id for item in older.items] == ["20", "10"]
    other = await store.list_task_events("a", "b:c")
    assert [(item.event_id, item.out_of_order) for item in other.items] == [("50", False), ("40", True)]
    assert await store.insert_event(envelope("a:b", "c", 5))
    assert [item.event_id for item in (await store.list_task_events("a:b", "c")).items] == ["30", "20", "5"]
