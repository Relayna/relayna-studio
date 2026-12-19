import json
import secrets

import httpx
import pytest
import relayna_studio.app as studio_app
from fastapi.testclient import TestClient
from relayna_studio import create_studio_app
from relayna_studio._service_reads import _ServiceReads
from test_studio_federation import FakeRedis, install_service, make_capability_document, make_record

BASE = "https://reports.example.test/november"
ENV = "RELAYNA_STUDIO_SERVICE_READS"


@pytest.fixture
def protected(monkeypatch):
    token = secrets.token_urlsafe()
    monkeypatch.setattr(studio_app, "Redis", FakeRedis)
    monkeypatch.setenv(ENV, json.dumps({"report": {"base_url": BASE, "environment": "prod", "token": token}}))
    return token


def stub(monkeypatch, respond):
    async def send(self, request):
        return respond(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)


def test_scoped_reads_paginate_and_never_export_credentials(monkeypatch, protected, caplog):
    calls = []
    document = make_capability_document(supported_routes=["status.latest", "status.history", "workflow.topology"])
    document["feature_flags"] = ["relayna.task_history.v1"]
    event = {"task_id": "t~1", "event_id": "1", "status": "completed", "result": {"text": "Safe"}}

    def respond(request):
        assert request.method == "GET"
        assert "cookie" not in request.headers
        if request.url.path.endswith("/workflow/topology"):
            assert "authorization" not in request.headers
            return httpx.Response(403)
        assert request.headers["authorization"] == "Bearer " + protected
        calls.append(str(request.url))
        if request.url.path.endswith("/relayna/capabilities"):
            return httpx.Response(200, json=document)
        if request.url.path.endswith("/status/t~1"):
            return httpx.Response(200, json={"task_id": "t~1", "event": event})
        return httpx.Response(
            200,
            headers={"Set-Cookie": "session=private"},
            json={
                "task_id": "t~1",
                "events": [] if request.url.query else [event],
            },
        )

    stub(monkeypatch, respond)
    app = create_studio_app(redis_url="redis://test")
    with TestClient(app) as client:
        install_service(app, make_record(service_id="report", base_url=BASE + "/"))
        refresh = client.post("/studio/services/report/refresh", headers={"Authorization": "Bearer browser"})
        assert refresh.status_code == 200
        detail = client.get("/studio/tasks/report/t~1")
        assert detail.json()["latest_status"]["event"] == event
        assert [item["event_id"] for item in detail.json()["history"]["events"]] == ["1"]
        assert set(calls) == {
            BASE + path for path in ("/relayna/capabilities", "/status/t~1", "/history/t~1", "/history/t~1?after=1")
        }
        assert client.get("/studio/services/report/workflow/topology").status_code == 502
        for result in [refresh, detail, client.get("/studio/services"), client.get("/studio/gateway/services")]:
            assert protected not in result.text
    assert protected not in caplog.text


@pytest.mark.parametrize("url", ["https://other.example.test/november", BASE + "/other", "http://reports.example.test"])
def test_registration_edits_cannot_retarget_credential(monkeypatch, protected, url):
    stub(monkeypatch, lambda request: pytest.fail("unexpected request"))
    app = create_studio_app(redis_url="redis://test")
    with TestClient(app) as client:
        install_service(app, make_record(service_id="report", base_url=url))
        assert client.post("/studio/services/report/refresh").status_code == 502
        assert client.get("/studio/services/report/status/t").status_code == 502


@pytest.mark.parametrize("status", [401, 403, 404, 302, 422, 200])
def test_no_redirect_or_reflection_even_in_success(monkeypatch, protected, caplog, status):
    calls = []

    def respond(request):
        calls.append(str(request.url))
        assert request.headers["authorization"] == "Bearer " + protected
        return httpx.Response(
            status,
            headers={"location": BASE + "/redirect"},
            json={"detail": protected, "event": {"result": {"text": protected}}},
        )

    stub(monkeypatch, respond)
    app = create_studio_app(redis_url="redis://test")
    with TestClient(app) as client:
        install_service(app, make_record(service_id="report", base_url=BASE))
        for result in [client.post("/studio/services/report/refresh"), client.get("/studio/services/report/status/t")]:
            assert result.status_code in {404, 501, 502}
            assert protected not in result.text
        assert calls == [BASE + "/relayna/capabilities", BASE + "/status/t"]
        assert protected not in caplog.text


def test_missing_binding_policy_and_invalid_task(monkeypatch, protected):
    def respond(request):
        assert "authorization" not in request.headers
        return httpx.Response(403)

    stub(monkeypatch, respond)
    app = create_studio_app(redis_url="redis://test")
    with TestClient(app) as client:
        install_service(app, make_record(service_id="other", base_url=BASE).model_copy(update={"environment": "dev"}))
        assert client.post("/studio/services/other/refresh").status_code == 502
        assert client.get("/studio/services/other/status/t").status_code == 502
        install_service(app, make_record(service_id="report", base_url=BASE))
        assert client.get("/studio/services/report/status/t%20a").status_code == 502
        stub(monkeypatch, lambda request: httpx.Response(200, text=protected))
        assert client.post("/studio/services/report/refresh").status_code == 502

    stub(monkeypatch, lambda request: pytest.fail("unexpected request"))
    app = create_studio_app(redis_url="redis://test", capability_refresh_allowed_hosts=())
    with TestClient(app) as client:
        install_service(app, make_record(service_id="report", base_url=BASE))
        assert client.post("/studio/services/report/refresh").status_code == 502
        assert client.get("/studio/services/report/status/t").status_code == 502


@pytest.mark.parametrize(
    "patch",
    [
        {"token": "bad\nheader"},
        {"base_url": "http://reports.example.test"},
        {"base_url": BASE + "?query"},
        {"extra": True},
    ],
)
def test_invalid_bindings_fail_closed_without_secrets(monkeypatch, protected, patch):
    entry = {"base_url": BASE, "environment": "prod", "token": protected} | patch
    monkeypatch.setenv(ENV, json.dumps({"report": entry}))
    with pytest.raises(ValueError) as exc:
        _ServiceReads()
    assert str(exc.value) == "Invalid RELAYNA_STUDIO_SERVICE_READS configuration"
