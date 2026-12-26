"""Exercise the public query contract and the Prometheus availability gate together."""

from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from relayna_studio.metrics import PrometheusMetricsProvider, StudioMetricsQueryService, create_studio_metrics_router
from test_studio_metrics import make_metrics_config, make_record, prometheus_success_response


@pytest.fixture
def prometheus():
    handler = Mock(side_effect=lambda request: httpx.Response(200, json=prometheus_success_response()))
    registry = AsyncMock()
    registry.get_service.return_value = make_record(metrics_config=make_metrics_config())
    provider = PrometheusMetricsProvider(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    service = StudioMetricsQueryService(registry_service=registry, providers={"prometheus": provider})
    app = FastAPI()
    app.include_router(create_studio_metrics_router(metrics_query_service=service))
    with TestClient(app) as client:
        yield client, handler


@pytest.mark.parametrize("path", ["/studio/tasks/payments-api/task/metrics", "/studio/services/payments-api/metrics"])
def test_metrics_routes_validate_bounds_and_repeated_groups_before_querying(prometheus, path):
    client, handler = prometheus
    for params in [
        {"group": ["readiness", "bad"]},
        {"step": 4},
        {"step": 3601},
        {"to": "0001-01-01T00:00:00Z"},
        {"from": "2999-01-01T00:00:00Z"},
        {"from": "2025-01-01", "to": "2024-01-01"},
    ]:
        assert client.get(path, params=params).status_code == 422
    handler.assert_not_called()
    result = client.get(path, params={"to": "2024-04-10T21:00:00Z", "group": ["readiness", "restarts"], "step": 5})
    assert result.status_code == 200
    assert result.json()["from"] == "2024-04-10T20:00:00Z"
    assert [s["metric"] for s in result.json()["series"]] == ["readiness", "restarts"]
    assert handler.call_count == 2
    for call in handler.call_args_list:
        request = call.args[0]
        assert request.url.params["start"] == "1712779200.0"
        assert request.url.params["end"] == "1712782800.0"
        assert request.url.params["step"] == "5"


@pytest.mark.parametrize(
    ("route", "payload"),
    [
        ("pods", b"null"),
        ("metrics?group=readiness", b"[]"),
        (
            "metrics?group=readiness",
            b'{"status":"success","data":{"resultType":"matrix","result":[{"metric":{},"values":[["Infinity","1"]]}]}}',
        ),
    ],
)
def test_malformed_success_pauses_prometheus_requests(prometheus, route, payload):
    client, handler = prometheus
    handler.side_effect = lambda request: httpx.Response(200, content=payload)
    path = f"/studio/services/payments-api/{route}"
    assert client.get(path).status_code == 502
    assert "paused" in client.get(path).json()["detail"]
    handler.assert_called_once()
