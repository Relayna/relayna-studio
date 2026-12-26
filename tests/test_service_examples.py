"""Exercise the documented service wiring against Studio's pinned Relayna SDK."""

import re
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from relayna.contracts import TaskEnvelope
from relayna.topology import SharedTasksSharedStatusTopology

pytestmark = pytest.mark.asyncio
DOCS = Path(__file__).resolve().parents[1] / "docs"


def run_example(page, marker, **inputs):
    path = DOCS / page
    source = path.read_text()
    (match,) = (m for m in re.finditer(r"```python\n(.*?)\n```", source, re.S) if marker in m[1])
    code = "\n" * source.count("\n", 0, match.start(1)) + match[1]
    inputs["topology"] = SharedTasksSharedStatusTopology(
        rabbitmq_url="amqp://localhost",
        tasks_exchange="tasks",
        tasks_queue="tasks",
        tasks_routing_key="orders",
        status_exchange="status",
        status_queue="status",
    )
    exec(compile(code, str(path), "exec"), inputs)
    return inputs


def example_client(example):
    # Skip lifespan startup so neither RabbitMQ nor Redis needs to be running.
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=example["app"]), base_url="http://test")


async def test_orders_api_advertises_a_json_feed_before_the_task_stream(monkeypatch):
    example = run_example("aks-observability.md", "create_events_router", configure_observability=Mock())
    runtime = example["runtime"]
    monkeypatch.setattr(runtime.service_event_store, "get_feed", AsyncMock(return_value={"count": 0, "items": []}))
    monkeypatch.setattr(runtime.sse_stream, "stream", Mock(side_effect=AssertionError("feed routed to task SSE")))
    async with example_client(example) as client:
        capabilities = await client.get("/relayna/capabilities")
        response = await client.get("/events/feed")
    assert set(capabilities.json()["supported_routes"]) == {
        "events.feed",
        "execution.graph",
        "status.latest",
        "status.events",
        "status.history",
    }
    assert response.status_code == 200
    assert response.json()["items"] == []


async def test_orders_worker_logs_envelope_ids():
    logger = Mock()
    example = run_example(
        "aks-observability.md",
        "async def handle_order",
        rabbitmq_client=Mock(),
        configure_observability=lambda **_: logger,
    )
    task = TaskEnvelope(task_id="order-1", correlation_id="checkout-1")
    await example["handle_order"](task, Mock())
    logger.info.assert_called_once_with(
        "order_handler_started", task_id=task.task_id, correlation_id=task.correlation_id, stage="worker"
    )


async def test_broker_example_only_advertises_dlq_routes():
    example = run_example("studio-backend.md", "RabbitMQManagementDLQInspector")
    async with example_client(example) as client:
        capabilities = await client.get("/relayna/capabilities")
        status = await client.get("/status/order-1")
    assert set(capabilities.json()["supported_routes"]) == {
        "broker.dlq.messages",
        "dlq.queues",
        "dlq.messages",
        "dlq.message_detail",
        "dlq.replay",
    }
    assert "/broker/dlq/messages" in example["app"].openapi()["paths"]
    assert status.status_code == 404
