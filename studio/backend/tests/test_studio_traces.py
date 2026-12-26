from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
import relayna_studio.app as studio_app
from fastapi.testclient import TestClient
from relayna_studio import (
    LokiLogProvider,
    RedisServiceRegistryStore,
    ServiceRecord,
    ServiceRegistryService,
    ServiceStatus,
    StudioLogEntry,
    StudioLogListResponse,
    StudioLogQueryService,
    StudioOutboundUrlPolicy,
    StudioTraceQueryService,
    TempoTraceConfig,
    TempoTraceProvider,
    create_studio_app,
    get_studio_runtime,
)
from relayna_studio.traces import (
    StudioTraceResponse,
    StudioTraceSpan,
    _build_trace_path_response,
    _collect_detail_trace_ids,
    _collect_trace_ids,
)
from test_studio_events import FakeRedis
from test_studio_logs import TrackingAsyncClient, make_log_config


def tempo_trace_config(
    base_url: str = "https://tempo.example.test",
    public_base_url: str | None = None,
) -> TempoTraceConfig:
    return TempoTraceConfig(provider="tempo", base_url=base_url, public_base_url=public_base_url, tenant_id="tenant-a")


def make_record(*, trace_config: TempoTraceConfig | None = None) -> ServiceRecord:
    return ServiceRecord(
        service_id="payments-api",
        name="Payments API",
        base_url="https://payments.example.test",
        environment="prod",
        tags=["core"],
        auth_mode="internal_network",
        status=ServiceStatus.HEALTHY,
        capabilities=None,
        last_seen_at=None,
        trace_config=trace_config,
    )


def install_service(app, record: ServiceRecord) -> None:
    runtime = get_studio_runtime(app)
    asyncio.run(runtime.registry_store.create(record))


def tempo_success_response() -> dict[str, object]:
    return {
        "batches": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "payments-worker"}}]},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "EREREREREREREREREREREQ==",
                                "spanId": "IiIiIiIiIiI=",
                                "parentSpanId": "AAAAAAAAAAE=",
                                "name": "handler",
                                "kind": "SPAN_KIND_CONSUMER",
                                "startTimeUnixNano": "1712797200000000000",
                                "endTimeUnixNano": "1712797200500000000",
                                "attributes": [
                                    {"key": "messaging.system", "value": {"stringValue": "rabbitmq"}},
                                ],
                            }
                        ]
                    }
                ],
            }
        ]
    }


def tempo_task_path_response() -> dict[str, object]:
    return {
        "batches": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "payments-worker"}}]},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "EREREREREREREREREREREQ==",
                                "spanId": "IiIiIiIiIiI=",
                                "name": "relayna.consumer.task_message",
                                "kind": "SPAN_KIND_CONSUMER",
                                "startTimeUnixNano": "1712797200000000000",
                                "endTimeUnixNano": "1712797200500000000",
                                "attributes": [
                                    {"key": "messaging.source.name", "value": {"stringValue": "payments.queue"}},
                                    {"key": "relayna.task_id", "value": {"stringValue": "task-123"}},
                                ],
                            }
                        ]
                    }
                ],
            }
        ]
    }


def test_tempo_provider_normalizes_spans_and_uses_tenant_header() -> None:
    observed: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["path"] = request.url.path
        observed["tenant"] = request.headers.get("X-Scope-OrgID", "")
        return httpx.Response(200, json=tempo_success_response())

    async def scenario() -> None:
        provider = TempoTraceProvider(
            http_client=TrackingAsyncClient(transport=httpx.MockTransport(handler), timeout=5.0),
            outbound_policy=StudioOutboundUrlPolicy(allowed_hosts=("tempo.example.test",)),
        )
        spans = await provider.query_trace(
            service=make_record(trace_config=tempo_trace_config()),
            config=tempo_trace_config(),
            trace_id="11111111111111111111111111111111",
        )
        assert spans[0].trace_id == "11111111111111111111111111111111"
        assert spans[0].span_id == "2222222222222222"
        assert spans[0].parent_span_id == "0000000000000001"
        assert spans[0].duration_ms == 500.0
        assert spans[0].service == "payments-worker"
        assert spans[0].backend_url == "https://tempo.example.test/api/traces/11111111111111111111111111111111"

    asyncio.run(scenario())
    assert observed == {"path": "/api/traces/11111111111111111111111111111111", "tenant": "tenant-a"}


def test_tempo_provider_uses_public_base_url_for_browser_links() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith("http://host.docker.internal:3200/")
        return httpx.Response(200, json=tempo_success_response())

    async def scenario() -> None:
        provider = TempoTraceProvider(
            http_client=TrackingAsyncClient(transport=httpx.MockTransport(handler), timeout=5.0),
            outbound_policy=StudioOutboundUrlPolicy(allowed_hosts=("host.docker.internal",)),
        )
        spans = await provider.query_trace(
            service=make_record(
                trace_config=tempo_trace_config(
                    base_url="http://host.docker.internal:3200",
                    public_base_url="http://localhost:3200",
                )
            ),
            config=tempo_trace_config(
                base_url="http://host.docker.internal:3200",
                public_base_url="http://localhost:3200",
            ),
            trace_id="11111111111111111111111111111111",
        )
        assert spans[0].backend_url == "http://localhost:3200/api/traces/11111111111111111111111111111111"

    asyncio.run(scenario())


def test_tempo_provider_normalizes_v2_trace_envelope() -> None:
    observed: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["path"] = request.url.path
        return httpx.Response(200, json={"trace": tempo_success_response()})

    async def scenario() -> None:
        provider = TempoTraceProvider(
            http_client=TrackingAsyncClient(transport=httpx.MockTransport(handler), timeout=5.0),
            outbound_policy=StudioOutboundUrlPolicy(allowed_hosts=("tempo.example.test",)),
        )
        spans = await provider.query_trace(
            service=make_record(trace_config=tempo_trace_config()),
            config=TempoTraceConfig(
                provider="tempo",
                base_url="https://tempo.example.test",
                query_path="/api/v2/traces/{trace_id}",
            ),
            trace_id="11111111111111111111111111111111",
        )
        assert spans[0].trace_id == "11111111111111111111111111111111"
        assert spans[0].span_id == "2222222222222222"
        assert spans[0].name == "handler"

    asyncio.run(scenario())
    assert observed == {"path": "/api/v2/traces/11111111111111111111111111111111"}


def test_trace_query_returns_non_error_empty_state_without_trace_config() -> None:
    async def scenario() -> None:
        store = RedisServiceRegistryStore(FakeRedis())
        registry = ServiceRegistryService(store=store)
        await store.create(make_record(trace_config=None))
        service = StudioTraceQueryService(registry_service=registry, providers={})
        response = await service.query_task_traces("payments-api", "task-123")
        assert response.spans == []
        assert "No trace provider configured" in response.warnings[-1]

    asyncio.run(scenario())


def test_trace_discovery_reads_json_log_message_bodies() -> None:
    trace_ids: set[str] = set()

    _collect_trace_ids(
        {
            "items": [
                {
                    "message": (
                        '{"task_id":"order-1001",'
                        '"trace_id":"33333333333333333333333333333333",'
                        '"span_id":"4444444444444444"}'
                    )
                }
            ]
        },
        trace_ids,
    )

    assert trace_ids == {"33333333333333333333333333333333"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "label", "selector", "message"),
    [
        ("label", None, '{app="payments-api",namespace="prod"} |= "task-1"', {"task_id": "task-1"}),
        ("label", "job", '{app="payments-api",job="task-1",namespace="prod"}', {}),
        ("structured_metadata", None, '{app="payments-api",namespace="prod"} | task_id="task-1"', {}),
        ("contains", None, '{app="payments-api",namespace="prod"} |= "job/task-1"', {"job": "job/task-1"}),
        ("regex", None, '{app="payments-api",namespace="prod"} |~ "job/task-1"', {"job": "job/task-1"}),
    ],
)
async def test_trace_discovery_queries_tempo_only_for_this_tasks_logs(mode, label, selector, message) -> None:
    store = RedisServiceRegistryStore(FakeRedis())
    registry = ServiceRegistryService(store=store)
    record = make_record(trace_config=tempo_trace_config())
    record.log_config = make_log_config(task_match_mode=mode, task_id_label=label, task_match_template="job/{task_id}")
    await store.create(record)
    queries = []
    tempo_paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/loki/api/v1/query_range":
            queries.append(request.url.params["query"])
            labels = {"app": "payments-api", "namespace": "prod"}
            if label:
                labels[label] = "task-1"
            lines = [
                {**message, "trace_id": "1" * 32, "child": {"task_id": "task-10", "trace_id": "2" * 32}},
                {"task_id": "task-10", "job": "job/task-10", "trace_id": "3" * 32},
            ]
            if mode == "label" and not label:
                lines.append({"text": "mentions task-1", "trace_id": "4" * 32})
            values = [[str(1712797200000000000 - i), json.dumps(line)] for i, line in enumerate(lines)]
            result = [{"stream": labels, "values": values}]
            return httpx.Response(200, json={"status": "success", "data": {"resultType": "streams", "result": result}})
        tempo_paths.append(request.url.path)
        return httpx.Response(200, json=tempo_success_response())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        logs = StudioLogQueryService(registry_service=registry, providers={"loki": LokiLogProvider(http_client=client)})
        service = StudioTraceQueryService(
            registry_service=registry,
            providers={"tempo": TempoTraceProvider(http_client=client)},
            log_query_service=logs,
        )
        response = await service.query_task_traces("payments-api", "task-1")

    assert queries == [selector]
    assert tempo_paths == ["/api/traces/" + "1" * 32]
    assert response.trace_ids == ["1" * 32]
    assert not response.warnings


@pytest.mark.asyncio
async def test_trace_discovery_rejects_unscoped_and_other_service_logs_before_tempo() -> None:
    record = make_record(trace_config=tempo_trace_config())
    record.log_config = make_log_config(task_id_label=None)
    store = RedisServiceRegistryStore(FakeRedis())
    await store.create(record)
    logs = AsyncMock(spec=StudioLogQueryService)
    entry = StudioLogEntry(
        service_id=record.service_id,
        source="worker",
        timestamp="2026-04-08T10:00:00Z",
        message="task-1 mentioned",
        fields={"labels": {"trace_id": "1" * 32}},
    )
    foreign = entry.model_copy(update={"service_id": "other", "task_id": "task-1"})
    logs.query_task_logs.return_value = StudioLogListResponse(count=2, items=[entry, foreign])
    tempo = AsyncMock(spec=TempoTraceProvider)
    service = StudioTraceQueryService(
        registry_service=ServiceRegistryService(store=store), providers={"tempo": tempo}, log_query_service=logs
    )
    response = await service.query_task_traces(record.service_id, "task-1")
    assert not response.trace_ids
    assert not response.spans
    assert response.warnings == ["No trace identifiers were found in task events or logs."]
    tempo.query_trace.assert_not_awaited()


@pytest.mark.asyncio
async def test_tempo_orders_whole_seconds_before_fractional_seconds() -> None:
    spans = [
        {"name": "later", "startTimeUnixNano": "1712797200500000000"},
        {"name": "earlier", "startTimeUnixNano": "1712797200000000000"},
    ]
    async with httpx.AsyncClient() as client:
        provider = TempoTraceProvider(http_client=client)
        result = provider._normalize_response(
            payload={"batches": [{"scopeSpans": [{"spans": spans}]}]}, backend_url="https://tempo.example.test"
        )
    assert [span.name for span in result] == ["earlier", "later"]


def test_trace_path_orders_status_and_dlq_by_instant_and_keeps_original_timestamps() -> None:
    start = "2026-04-08T10:00:00Z"
    end = "2026-04-08T10:00:00.500000Z"
    response = _build_trace_path_response(
        service=make_record(),
        task_id="task-123",
        detail_payload={
            "history": {"events": [{"status": "queued", "timestamp": start}, {"status": "failed", "timestamp": end}]},
            "dlq_messages": {"items": [{"dead_lettered_at": "2026-04-08T12:00:00.250+02:00"}]},
        },
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task-123"),
        event_items=[],
        warnings=[],
    )
    assert [node.kind for node in response.nodes] == ["task", "status_event", "dlq_record", "status_event"]
    assert [edge.source for edge in response.edges if edge.kind == "dead_lettered_to"] == ["status:task-123:1"]
    assert response.summary.status == "failed"
    assert response.summary.started_at == start
    assert response.summary.ended_at == end
    assert response.summary.duration_ms == 500


def test_trace_path_keeps_history_order_when_statuses_share_an_instant() -> None:
    events = [{"status": f"step-{i}", "timestamp": "2026-04-08T10:00:00Z"} for i in range(1, 11)]
    response = _build_trace_path_response(
        service=make_record(),
        task_id="task-123",
        detail_payload={"history": {"events": events}},
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task-123"),
        event_items=[],
        warnings=[],
    )
    assert [node.label for node in response.nodes if node.kind == "status_event"] == [e["status"] for e in events]
    assert response.summary.status == "step-10"


def test_status_evidence_matches_history_event_id_then_status_and_instant() -> None:
    start = "2026-04-08T10:00:00Z"
    end = "2026-04-08T10:00:00.500000Z"
    history = [
        {"status": "queued", "event_id": "queued", "timestamp": start},
        {"status": "processing", "timestamp": start},
        {"status": "processing", "timestamp": end},
        {"status": "completed", "event_id": "old", "timestamp": end},
        {"status": "completed", "event_id": "done", "timestamp": end},
    ]
    response = _build_trace_path_response(
        service=make_record(),
        task_id="task-123",
        detail_payload={"history": {"events": history}},
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task-123"),
        event_items=[
            {"event_id": "done", "event_type": "status.completed", "payload": {"trace_id": "1" * 32}},
            {
                "event_type": "status.processing",
                "timestamp": "2026-04-08T12:00:00.5+02:00",
                "payload": {"span_id": "b"},
            },
            {"event_type": "status.processing", "payload": {"trace_id": "2" * 32}},
            {"event_type": "status.failed", "payload": {"trace_id": "3" * 32}},
            {
                "task_id": "other",
                "event_id": "queued",
                "event_type": "status.queued",
                "payload": {"trace_id": "4" * 32},
            },
        ],
        warnings=[],
    )
    statuses = {node.id: node for node in response.nodes if node.kind == "status_event"}
    assert statuses["status:task-123:5"].trace_id == "1" * 32
    assert statuses["status:task-123:3"].span_id == "b"
    assert [node.id for node in statuses.values() if len(node.evidence) > 1] == [
        "status:task-123:3",
        "status:task-123:5",
    ]
    assert response.summary.event_count == 5


def test_trace_path_builder_covers_completed_status_event() -> None:
    response = _build_trace_path_response(
        service=make_record(trace_config=None),
        task_id="task-123",
        detail_payload={
            "task_ref": {"correlation_id": "corr-123"},
            "execution_graph": {
                "summary": {
                    "status": "completed",
                    "started_at": "2026-04-08T10:00:00Z",
                    "ended_at": "2026-04-08T10:00:01Z",
                    "duration_ms": 1000,
                    "graph_completeness": "full",
                    "live_state_counts": {"succeeded": 2},
                },
                "nodes": [
                    {"id": "task:task-123", "kind": "task", "task_id": "task-123", "label": "task-123"},
                    {
                        "id": "status:task-123:1",
                        "kind": "status_event",
                        "task_id": "task-123",
                        "label": "completed",
                        "timestamp": "2026-04-08T10:00:01Z",
                        "state": "succeeded",
                        "annotations": {"status": "completed"},
                    },
                ],
                "edges": [
                    {
                        "source": "task:task-123",
                        "target": "status:task-123:1",
                        "kind": "published_status",
                    }
                ],
            },
        },
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task-123"),
        event_items=[
            {
                "dedupe_key": "evt-completed",
                "task_id": "task-123",
                "event_type": "status.completed",
                "source_kind": "status",
                "timestamp": "2026-04-08T10:00:01Z",
                "payload": {"status": "completed"},
            }
        ],
        warnings=[],
    )

    assert response.summary.status == "completed"
    assert response.summary.event_count == 1
    status_node = next(item for item in response.nodes if item.id == "status:task-123:1")
    assert status_node.state == "succeeded"
    assert any(item.source == "studio_event" for item in status_node.evidence)


def test_trace_path_builder_covers_retry_path() -> None:
    response = _build_trace_path_response(
        service=make_record(trace_config=None),
        task_id="task-123",
        detail_payload={
            "execution_graph": {
                "summary": {
                    "status": "retrying",
                    "started_at": "2026-04-08T10:00:00Z",
                    "ended_at": "2026-04-08T10:00:03Z",
                    "duration_ms": 3000,
                    "graph_completeness": "full",
                },
                "nodes": [
                    {"id": "task:task-123", "kind": "task", "task_id": "task-123", "label": "task-123"},
                    {
                        "id": "attempt:1",
                        "kind": "task_attempt",
                        "task_id": "task-123",
                        "label": "attempt 1",
                        "timestamp": "2026-04-08T10:00:00Z",
                        "state": "retrying",
                        "annotations": {"queue_name": "payments.queue", "retry_attempt": 1},
                    },
                    {
                        "id": "retry:1",
                        "kind": "retry",
                        "task_id": "task-123",
                        "label": "retry 2",
                        "timestamp": "2026-04-08T10:00:02Z",
                        "state": "retrying",
                        "annotations": {"queue_name": "payments.queue.retry", "source_queue_name": "payments.queue"},
                    },
                    {
                        "id": "attempt:2",
                        "kind": "task_attempt",
                        "task_id": "task-123",
                        "label": "attempt 2",
                        "timestamp": "2026-04-08T10:00:03Z",
                        "state": "running",
                        "annotations": {"queue_name": "payments.queue", "retry_attempt": 2},
                    },
                ],
                "edges": [
                    {"source": "task:task-123", "target": "attempt:1", "kind": "received_by"},
                    {"source": "attempt:1", "target": "retry:1", "kind": "retried_as"},
                    {"source": "retry:1", "target": "attempt:2", "kind": "received_by"},
                ],
            }
        },
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task-123"),
        event_items=[
            {
                "dedupe_key": "evt-retry",
                "task_id": "task-123",
                "event_type": "ConsumerRetryScheduled",
                "source_kind": "observation",
                "timestamp": "2026-04-08T10:00:02Z",
                "payload": {"queue_name": "payments.queue.retry"},
            }
        ],
        warnings=[],
    )

    assert response.summary.status == "retrying"
    assert {edge.kind for edge in response.edges} >= {"retried_as", "received_by"}
    retry_node = next(item for item in response.nodes if item.id == "retry:1")
    assert any(item.source == "studio_event" for item in retry_node.evidence)


def test_trace_path_builder_covers_workflow_stage_span() -> None:
    response = _build_trace_path_response(
        service=make_record(trace_config=None),
        task_id="workflow-123",
        detail_payload={
            "execution_graph": {
                "summary": {
                    "status": "running",
                    "started_at": "2026-04-08T10:00:00Z",
                    "ended_at": "2026-04-08T10:00:04Z",
                    "duration_ms": 4000,
                    "graph_completeness": "full",
                },
                "nodes": [
                    {"id": "task:workflow-123", "kind": "task", "task_id": "workflow-123", "label": "workflow-123"},
                    {
                        "id": "workflow-message:msg-1",
                        "kind": "workflow_message",
                        "task_id": "workflow-123",
                        "label": "review",
                        "timestamp": "2026-04-08T10:00:01Z",
                        "annotations": {"stage": "review", "queue_name": "workflow.review"},
                    },
                    {
                        "id": "stage-attempt:workflow-123:review:1",
                        "kind": "stage_attempt",
                        "task_id": "workflow-123",
                        "label": "review attempt 1",
                        "timestamp": "2026-04-08T10:00:02Z",
                        "state": "running",
                        "annotations": {"stage": "review", "queue_name": "workflow.review"},
                    },
                ],
                "edges": [
                    {
                        "source": "workflow-message:msg-1",
                        "target": "stage-attempt:workflow-123:review:1",
                        "kind": "entered_stage",
                    }
                ],
            }
        },
        trace_response=StudioTraceResponse(
            service_id="payments-api",
            task_id="workflow-123",
            trace_ids=["11111111111111111111111111111111"],
            spans=[
                StudioTraceSpan(
                    trace_id="11111111111111111111111111111111",
                    span_id="2222222222222222",
                    name="relayna.consumer.workflow_message",
                    kind="SPAN_KIND_CONSUMER",
                    service="payments-worker",
                    start_time="2026-04-08T10:00:02Z",
                    end_time="2026-04-08T10:00:04Z",
                    duration_ms=2000,
                    attributes={"relayna.task_id": "workflow-123", "relayna.stage": "review"},
                )
            ],
        ),
        event_items=[],
        warnings=[],
    )

    stage_node = next(item for item in response.nodes if item.id == "stage-attempt:workflow-123:review:1")
    assert stage_node.trace_id == "11111111111111111111111111111111"
    assert stage_node.span_id == "2222222222222222"
    assert any(item.source == "span" for item in stage_node.evidence)


def test_span_matches_preserve_first_node_and_consumer_precedence() -> None:
    stage = {"stage": "work", "queue_name": "jobs"}
    nodes = [
        {"id": "other", "task_id": "other", "kind": "stage_attempt", "annotations": stage},
        {"id": "message", "kind": "workflow_message", "annotations": stage},
        {"id": "z-first", "kind": "stage_attempt", "annotations": stage},
        {"id": "a-next", "kind": "stage_attempt", "annotations": stage},
        {"id": "attempt", "kind": "task_attempt"},
    ]
    spans = [
        StudioTraceSpan(trace_id="t", span_id="1", name="work", attributes=stage),
        StudioTraceSpan(trace_id="t", span_id="2", name="job.Consumer", attributes=stage),
        StudioTraceSpan(trace_id="t", span_id="3", name="run", kind="SPAN_KIND_CONSUMER", attributes=stage),
        StudioTraceSpan(trace_id="t", span_id="4", name="consumer", attributes={"queue_name": "jobs"}),
        StudioTraceSpan(trace_id="t", span_id="5", name="consumer"),
        StudioTraceSpan(trace_id="t", span_id="6", name="job.Publish"),
        StudioTraceSpan(trace_id="t", span_id="7", name="send", kind="SPAN_KIND_PRODUCER"),
    ]
    response = _build_trace_path_response(
        service=make_record(),
        task_id="task",
        detail_payload={"execution_graph": {"nodes": nodes}},
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task", spans=spans),
        event_items=[],
        warnings=[],
    )
    assert {node.id: [e.source_id for e in node.evidence if e.source == "span"] for node in response.nodes} == {
        "other": [],
        "message": ["1", "4", "6", "7"],
        "z-first": ["2", "3"],
        "a-next": [],
        "attempt": ["5"],
    }


def test_later_spans_match_appended_nodes_only_within_their_task_without_a_graph() -> None:
    spans = [
        StudioTraceSpan(trace_id="t", span_id="1", name="fetch", attributes={"stage": "work", "queue_name": "jobs"}),
        StudioTraceSpan(trace_id="t", span_id="2", name="fetch", attributes={"task_id": "other", "queue_name": "jobs"}),
        StudioTraceSpan(trace_id="t", span_id="3", name="run", attributes={"stage": "work"}),
        StudioTraceSpan(trace_id="t", span_id="4", name="run", attributes={"queue_name": "jobs"}),
        StudioTraceSpan(trace_id="t", span_id="5", name="child", parent_span_id="4"),
    ]
    response = _build_trace_path_response(
        service=make_record(),
        task_id="task",
        detail_payload={},
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task", spans=spans),
        event_items=[],
        warnings=[],
    )
    assert {node.id: [e.source_id for e in node.evidence] for node in response.nodes} == {
        "task:task": ["task"],
        "span:t:1": ["1", "3", "4"],
        "span:t:2": ["2"],
        "span:t:5": ["5"],
    }
    assert [(edge.source, edge.target, edge.kind) for edge in response.edges] == [
        ("span:t:1", "span:t:5", "span_child")
    ]


def test_trace_path_builder_attaches_dead_letter_event_to_created_dlq_node() -> None:
    response = _build_trace_path_response(
        service=make_record(trace_config=None),
        task_id="task-123",
        detail_payload={
            "execution_graph": {
                "summary": {
                    "status": "failed",
                    "started_at": "2026-04-08T10:00:00Z",
                    "ended_at": "2026-04-08T10:00:03Z",
                    "duration_ms": 3000,
                    "graph_completeness": "partial",
                },
                "nodes": [
                    {"id": "task:task-123", "kind": "task", "task_id": "task-123", "label": "task-123"},
                    {
                        "id": "attempt:task-123:1",
                        "kind": "task_attempt",
                        "task_id": "task-123",
                        "label": "attempt 1",
                        "timestamp": "2026-04-08T10:00:01Z",
                        "state": "failed",
                        "annotations": {"queue_name": "payments.queue"},
                    },
                ],
                "edges": [{"source": "task:task-123", "target": "attempt:task-123:1", "kind": "received_by"}],
            },
            "dlq_messages": {
                "items": [
                    {
                        "dlq_id": "dlq-1",
                        "queue_name": "payments.queue.dlq",
                        "source_queue_name": "payments.queue",
                        "task_id": "task-123",
                        "reason": "handler_failed",
                        "dead_lettered_at": "2026-04-08T10:00:03Z",
                        "state": "dead_lettered",
                    }
                ]
            },
        },
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task-123"),
        event_items=[
            {
                "dedupe_key": "evt-dlq",
                "task_id": "task-123",
                "event_type": "TaskDeadLettered",
                "source_kind": "observation",
                "timestamp": "2026-04-08T10:00:03Z",
                "payload": {"queue_name": "payments.queue.dlq", "reason": "handler_failed"},
            }
        ],
        warnings=[],
    )

    dlq_node = next(item for item in response.nodes if item.kind == "dlq_record")
    assert [item.source for item in dlq_node.evidence] == ["dlq", "studio_event"]
    attempt_node = next(item for item in response.nodes if item.id == "attempt:task-123:1")
    assert not any(item.source == "studio_event" and item.label == "TaskDeadLettered" for item in attempt_node.evidence)


def test_task_trace_route_queries_tempo_from_task_detail_trace_id(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    dlq_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/status/task-123":
            return httpx.Response(200, json={"task_id": "task-123", "event": {"task_id": "task-123"}})
        if request.url.path == "/history":
            return httpx.Response(
                200,
                json={
                    "task_id": "task-123",
                    "count": 1,
                    "events": [
                        {
                            "task_id": "task-123",
                            "status": "completed",
                            "trace_id": "11111111111111111111111111111111",
                        }
                    ],
                },
            )
        if request.url.path == "/dlq/messages":
            dlq_requests.append(request)
            return httpx.Response(200, json={"items": []})
        if request.url.path == "/executions/task-123/graph":
            return httpx.Response(
                200,
                json={"task_id": "task-123", "topology_kind": "shared_tasks", "nodes": [], "edges": []},
            )
        if request.url.path == "/api/traces/11111111111111111111111111111111":
            return httpx.Response(200, json=tempo_success_response())
        return httpx.Response(404, json={"detail": "missing"})

    app = create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        federation_client_factory=lambda timeout: TrackingAsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
        ),
    )

    with TestClient(app) as client:
        install_service(app, make_record(trace_config=tempo_trace_config()))
        response = client.get("/studio/tasks/payments-api/task-123/traces")

    assert response.status_code == 200
    payload = response.json()
    assert len(dlq_requests) == 1
    assert payload["trace_ids"] == ["11111111111111111111111111111111"]
    assert payload["spans"][0]["span_id"] == "2222222222222222"


def test_task_trace_path_route_reuses_task_detail_for_trace_ids(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    path_counts: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path_counts[request.url.path] = path_counts.get(request.url.path, 0) + 1
        if request.url.path == "/status/task-123":
            return httpx.Response(
                200,
                json={
                    "task_id": "task-123",
                    "event": {
                        "task_id": "task-123",
                        "status": "completed",
                        "trace_id": "11111111111111111111111111111111",
                    },
                },
            )
        if request.url.path == "/history":
            return httpx.Response(
                200,
                json={
                    "task_id": "task-123",
                    "count": 1,
                    "events": [
                        {
                            "task_id": "task-123",
                            "status": "completed",
                            "timestamp": "2024-04-10T21:00:02Z",
                            "trace_id": "11111111111111111111111111111111",
                        }
                    ],
                },
            )
        if request.url.path == "/dlq/messages":
            return httpx.Response(200, json={"items": []})
        if request.url.path == "/executions/task-123/graph":
            return httpx.Response(
                200,
                json={
                    "task_id": "task-123",
                    "topology_kind": "shared_tasks",
                    "summary": {"status": "completed"},
                    "nodes": [
                        {
                            "id": "task:task-123",
                            "kind": "task",
                            "task_id": "task-123",
                            "label": "task-123",
                            "annotations": {"trace_id": "11111111111111111111111111111111"},
                        }
                    ],
                    "edges": [],
                },
            )
        if request.url.path == "/api/traces/11111111111111111111111111111111":
            return httpx.Response(200, json=tempo_task_path_response())
        return httpx.Response(404, json={"detail": "missing"})

    app = create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        federation_client_factory=lambda timeout: TrackingAsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
        ),
    )

    with TestClient(app) as client:
        install_service(app, make_record(trace_config=tempo_trace_config()))
        response = client.get("/studio/tasks/payments-api/task-123/trace-path")

    assert response.status_code == 200
    payload = response.json()
    assert payload["warnings"] == []
    assert payload["summary"]["trace_ids"] == ["11111111111111111111111111111111"]
    assert payload["summary"]["span_count"] == 1
    assert path_counts["/status/task-123"] == 1
    assert path_counts["/history"] == 1
    assert path_counts["/dlq/messages"] == 1
    assert path_counts["/executions/task-123/graph"] == 1


def test_task_trace_path_route_merges_graph_spans_logs_and_dlq_evidence(monkeypatch) -> None:
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/status/task-123":
            return httpx.Response(
                200,
                json={
                    "task_id": "task-123",
                    "event": {
                        "task_id": "task-123",
                        "status": "failed",
                        "correlation_id": "corr-123",
                    },
                },
            )
        if request.url.path == "/history":
            return httpx.Response(
                200,
                json={
                    "task_id": "task-123",
                    "count": 2,
                    "events": [
                        {
                            "task_id": "task-123",
                            "status": "queued",
                            "timestamp": "2024-04-10T21:00:00Z",
                            "trace_id": "11111111111111111111111111111111",
                            "correlation_id": "corr-123",
                        },
                        {
                            "task_id": "task-123",
                            "status": "failed",
                            "timestamp": "2024-04-10T21:00:02Z",
                            "trace_id": "11111111111111111111111111111111",
                            "correlation_id": "corr-123",
                        },
                    ],
                },
            )
        if request.url.path == "/dlq/messages":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "dlq_id": "dlq-1",
                            "queue_name": "payments.queue.dlq",
                            "source_queue_name": "payments.queue",
                            "retry_queue_name": "payments.queue.retry",
                            "task_id": "task-123",
                            "reason": "handler_failed",
                            "retry_attempt": 3,
                            "max_retries": 3,
                            "dead_lettered_at": "2024-04-10T21:00:03Z",
                            "state": "stored",
                            "replay_count": 0,
                            "body_encoding": "json",
                        }
                    ]
                },
            )
        if request.url.path == "/executions/task-123/graph":
            return httpx.Response(
                200,
                json={
                    "task_id": "task-123",
                    "topology_kind": "shared_tasks",
                    "summary": {
                        "status": "failed",
                        "started_at": "2024-04-10T21:00:00Z",
                        "ended_at": "2024-04-10T21:00:03Z",
                        "duration_ms": 3000,
                        "graph_completeness": "full",
                        "live_state_counts": {"failed": 1, "dead_lettered": 1},
                    },
                    "nodes": [
                        {"id": "task:task-123", "kind": "task", "task_id": "task-123", "label": "task-123"},
                        {
                            "id": "attempt:task-123:1",
                            "kind": "task_attempt",
                            "task_id": "task-123",
                            "label": "task-123 attempt 1",
                            "timestamp": "2024-04-10T21:00:00Z",
                            "state": "failed",
                            "annotations": {"queue_name": "payments.queue", "retry_attempt": 3},
                        },
                        {
                            "id": "dlq:task-123:1",
                            "kind": "dlq_record",
                            "task_id": "task-123",
                            "label": "handler_failed",
                            "timestamp": "2024-04-10T21:00:03Z",
                            "state": "dead_lettered",
                            "annotations": {"queue_name": "payments.queue.dlq", "source_queue_name": "payments.queue"},
                        },
                    ],
                    "edges": [
                        {"source": "task:task-123", "target": "attempt:task-123:1", "kind": "received_by"},
                        {
                            "source": "attempt:task-123:1",
                            "target": "dlq:task-123:1",
                            "kind": "dead_lettered_to",
                            "timestamp": "2024-04-10T21:00:03Z",
                        },
                    ],
                },
            )
        if request.url.path == "/api/traces/11111111111111111111111111111111":
            return httpx.Response(200, json=tempo_task_path_response())
        return httpx.Response(404, json={"detail": "missing"})

    app = create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        federation_client_factory=lambda timeout: TrackingAsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
        ),
    )

    with TestClient(app) as client:
        install_service(app, make_record(trace_config=tempo_trace_config()))
        response = client.get("/studio/tasks/payments-api/task-123/trace-path")

    assert response.status_code == 200
    payload = response.json()
    assert payload["warnings"] == []
    assert payload["summary"]["status"] == "failed"
    assert payload["summary"]["trace_ids"] == ["11111111111111111111111111111111"]
    assert payload["summary"]["dlq_count"] == 1
    assert payload["log_metadata"]["task_id"] == "task-123"
    attempt_node = next(item for item in payload["nodes"] if item["id"] == "attempt:task-123:1")
    assert attempt_node["trace_id"] == "11111111111111111111111111111111"
    assert any(item["source"] == "span" for item in attempt_node["evidence"])
    dlq_node = next(item for item in payload["nodes"] if item["id"] == "dlq:task-123:1")
    assert any(item["source"] == "dlq" and item["source_id"] == "dlq-1" for item in dlq_node["evidence"])


def test_spooltail_path_uses_scoped_gateway_trace_ids_and_links_attempt_evidence() -> None:
    trace_id = "1" * 32
    detail = {
        "task_id": "task-123",
        "history": {
            "events": [{"status": "completed", "attempt_id": "attempt-one", "result": {"trace_id": "2" * 32}}],
            "component_events": [
                {
                    "component": "gateway",
                    "task_id": "task-123",
                    "event_id": "gateway-1",
                    "event_type": "gateway.usage",
                    "payload": {"trace_id": trace_id, "attempt_id": "attempt-one"},
                },
                {
                    "component": "cell",
                    "task_id": "task-123",
                    "event_id": "cell-1",
                    "event_type": "cell.launcher_report",
                    "payload": {"attempt_id": "attempt-one"},
                },
                {
                    "component": "gateway",
                    "task_id": "other-task",
                    "event_type": "gateway.usage",
                    "payload": {"trace_id": "3" * 32},
                },
            ],
        },
    }
    trace_ids: set[str] = set()
    _collect_detail_trace_ids(detail, trace_ids)
    assert trace_ids == {trace_id}
    result = _build_trace_path_response(
        service=make_record(trace_config=None),
        task_id="task-123",
        detail_payload=detail,
        trace_response=StudioTraceResponse(
            service_id="payments-api",
            task_id="task-123",
            trace_ids=[trace_id],
            spans=[StudioTraceSpan(trace_id=trace_id, span_id="a" * 16, name="Gateway request")],
        ),
        event_items=[],
        warnings=[],
    )
    assert {edge.target for edge in result.edges if edge.source == "status:task-123:1"} == {
        "observation:gateway-1",
        "observation:cell-1",
    }
    assert next(node for node in result.nodes if node.id == "observation:gateway-1").trace_id == trace_id
    assert any(edge.source == "observation:gateway-1" and edge.kind == "observed_trace" for edge in result.edges)


def test_task_history_gap_does_not_fall_back_to_trace_ids_in_user_output() -> None:
    for feature in ("relayna.task_history.v1", "spooltail.task_history.v1"):
        detail = {
            "task_id": "task-123",
            "service": {"capabilities": {"feature_flags": [feature]}},
            "history": None,
            "latest_status": {"event": {"result": {"trace_id": "2" * 32}}},
        }
        trace_ids: set[str] = set()
        _collect_detail_trace_ids(detail, trace_ids)
        assert not trace_ids
