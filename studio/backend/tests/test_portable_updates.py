import json

import httpx
import pytest
import relayna_studio.app as studio_app
from fastapi.testclient import TestClient
from relayna_studio import create_studio_app
from relayna_studio._portable_updates import _wait_for_change
from test_service_reads import BASE, ENV, stub
from test_studio_federation import FakeRedis, install_service, make_capability_document, make_record


def record(*, routes=("status.events", "status.history"), url=BASE):
    capabilities = make_capability_document(supported_routes=list(routes))
    capabilities["feature_flags"] = ["relayna.service.v1", "relayna.task_history.v1"]
    return make_record(service_id="report", base_url=url, capabilities=capabilities)


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    monkeypatch.setenv(ENV, json.dumps({"report": {"base_url": BASE, "environment": "prod", "token": "demo-read"}}))
    return create_studio_app(redis_url="redis://test")


@pytest.mark.parametrize(
    ("status", "body", "state"),
    [
        (
            200,
            b": keepalive\n\nevent: ready\n\nid: old\nevent: status\n\nid: new\nevent: status\r\ndata: private\r\n\r\n",
            "changed",
        ),
        (200, b"event: status\nid: old\n\n", "unavailable"),
        (200, b"event: gap\n\n", "gap"),
        (410, b"", "gap"),
        (403, b"", "denied"),
        (404, b"", "unavailable"),
        (200, b"event: error\n\n", "unavailable"),
        (200, b"x" * 524289, "unavailable"),
    ],
    ids=["change", "duplicate", "gap", "expired", "denied", "unsupported", "error", "oversized"],
)
def test_only_a_change_signal_crosses_the_browser_boundary(app, monkeypatch, status, body, state):
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield body[:5]
            yield body[5:]

    def respond(request):
        assert request.headers["authorization"] == "Bearer demo-read"
        assert request.headers["last-event-id"] == "old"
        assert str(request.url) == BASE + "/events/t"
        return httpx.Response(status, headers={"content-type": "text/event-stream"}, stream=Stream())

    stub(monkeypatch, respond)
    with TestClient(app) as client:
        install_service(app, record())
        assert client.get("/studio/tasks/report/t/changes?after=old").json() == {"state": state}


@pytest.mark.parametrize(
    ("routes", "url", "state"),
    [
        ((), BASE, "unavailable"),
        (("status.events",), BASE + "/changed", "denied"),
        (("status.events",), "https://example.invalid.invalid-x", "upstream_policy_violation"),
    ],
)
def test_require_policy_and_capability(app, monkeypatch, routes, url, state):
    stub(monkeypatch, lambda _: pytest.fail("unexpected call"))
    with TestClient(app) as client:
        install_service(app, record(routes=routes, url=url))
        assert state in client.get("/studio/tasks/report/t/changes?after=old").text


@pytest.mark.asyncio
async def test_wait_handles_bad_ids_and_disconnects(monkeypatch):
    def disconnect(request):
        assert "authorization" not in request.headers
        if request.headers["last-event-id"] == "timeout":
            raise TimeoutError
        raise httpx.ReadError("disconnected")

    stub(monkeypatch, disconnect)
    assert await _wait_for_change(BASE, "..", "unsafe", None) == "unavailable"
    assert await _wait_for_change(BASE, "t", "bad\nheader", None) == "unavailable"
    assert await _wait_for_change(BASE, "t", "timeout", None) == "idle"
    assert await _wait_for_change(BASE, "t", "old", None) == "unavailable"


def test_stream_replay_allows_overlapping_pages_and_all_deltas(app, monkeypatch):
    events = [{"event_id": str(i), "meta": {"bridge": {"phase": "streaming", "sequence": i}}} for i in range(1, 1025)]

    def respond(request):
        after = int(request.url.params.get("after", "0"))
        rows = events[max(0, after - 1) : after + 63] if after < len(events) else []
        return httpx.Response(200, json={"events": rows})

    stub(monkeypatch, respond)
    with TestClient(app) as client:
        install_service(app, record())
        url = "/studio/services/report/history?task_id=t"
        assert client.get(url).json()["count"] == 1024
        assert client.get(url + "&max_scan=15").json()["count"] == 15
        stub(monkeypatch, lambda _: httpx.Response(200, json={"events": [events[0], {"event_id": "1"}]}))
        assert client.get(url).json()["code"] == "history_cursor_gap"
