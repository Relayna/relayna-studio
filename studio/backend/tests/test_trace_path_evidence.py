from unittest.mock import AsyncMock

import httpx
import pytest
from relayna_studio.traces import (
    StudioTraceConfigError,
    StudioTraceProviderError,
    StudioTraceQueryService,
    StudioTraceResponse,
    TempoTraceProvider,
    _build_trace_path_response,
    _parse_iso_timestamp,
)
from test_studio_traces import make_record, tempo_success_response, tempo_trace_config


def _invalid_end_time(value: bytes) -> httpx.Response:
    span = b'{"startTimeUnixNano":1,"endTimeUnixNano":' + value + b"}"
    return httpx.Response(200, content=b'{"batches":[{"scopeSpans":[{"spans":[' + span + b"]}]}]}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(httpx.Response(400), id="rejected"),
        pytest.param(httpx.Response(503), id="unavailable"),
        pytest.param(_invalid_end_time(b'"' + b"9" * 400 + b'"'), id="overflow"),
        pytest.param(_invalid_end_time(b'"' + b"9" * 24 + b'"'), id="out-of-range"),
        pytest.param(_invalid_end_time(b"1e400"), id="nonfinite"),
    ],
)
async def test_trace_path_retains_discovery_and_successful_spans_when_next_trace_fails(failure):
    first, second = "1" * 32, "2" * 32
    base = "https://host.docker.internal.example.test:3200/tempo"
    registry = AsyncMock()
    registry.get_service.return_value = make_record(trace_config=tempo_trace_config(base))

    def handler(request):
        if request.url.path.endswith(first):
            return httpx.Response(200, json=tempo_success_response())
        assert request.url.path.endswith(second)
        return failure

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = StudioTraceQueryService(
            registry_service=registry, providers={"tempo": TempoTraceProvider(http_client=client)}
        )
        service._discover_task_trace_ids = AsyncMock(return_value=([first, second], ["discovery warning"]))
        path = await service.query_task_trace_path("payments-api", "task")
        assert path.summary.trace_ids == [first, second]
        assert [span.trace_id for span in path.spans] == [first]
        assert path.spans[0].backend_url == f"{base}/api/traces/{first}"
        assert "discovery warning" in path.warnings
        assert any("provider spans" in warning for warning in path.warnings)
        if failure.status_code == 400:
            with pytest.raises(StudioTraceConfigError, match="400"):
                await service.query_task_traces("payments-api", "task")
        else:
            with pytest.raises(StudioTraceProviderError, match="paused"):
                await service.query_task_traces("payments-api", "task")
            service._discover_task_trace_ids.assert_awaited_once()


def test_trace_path_preserves_distinct_dead_letter_queues_and_measured_zero():
    items = [
        {"task_id": "task", "queue_name": queue, "dlq_id": queue, "dead_lettered_at": f"2026-02-01T00:00:0{i}Z"}
        for i, queue in enumerate(["alpha", "beta"])
    ]
    path = _build_trace_path_response(
        service=make_record(),
        task_id="task",
        detail_payload={"execution_graph": {"summary": {"duration_ms": 0}}, "dlq_messages": {"items": items}},
        trace_response=StudioTraceResponse(service_id="payments-api", task_id="task"),
        event_items=[],
        warnings=[],
    )
    dlqs = [node for node in path.nodes if node.kind == "dlq_record"]
    assert [(node.queue_name, [e.source_id for e in node.evidence]) for node in dlqs] == [
        ("alpha", ["alpha"]),
        ("beta", ["beta"]),
    ]
    assert {edge.target for edge in path.edges} == {node.id for node in dlqs}
    assert path.summary.duration_ms == 0


def test_unrepresentable_utc_instant_is_missing():
    assert _parse_iso_timestamp("0001-01-01T00:00:00+01:00") is None
