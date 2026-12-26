import json
from datetime import datetime
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import studio_mock_services

    return studio_mock_services


def test_investigation_views_agree(demo):
    events = iter(demo.build_ingest_payload()["events"])
    for service in demo.MOCK_SERVICES:
        for task in service.tasks:
            event = next(events)["event"]
            assert event["payload"] == task.latest_event
            assert {"task_id": task.task_id, **task.latest_event} == task.history[-1]
            graph = task.graph
            summary = graph["summary"]
            start, last = task.history[0]["timestamp"], task.latest_event["timestamp"]
            assert summary["started_at"] == start
            assert all(start <= item["timestamp"] <= last for item in graph["nodes"] + graph["edges"])
            if task.latest_event["status"] in {"completed", "failed"}:
                assert summary["ended_at"] == last
                elapsed = datetime.fromisoformat(last) - datetime.fromisoformat(start)
                assert summary["duration_ms"] == elapsed.total_seconds() * 1000
            else:
                assert summary["ended_at"] is summary["duration_ms"] is None


def test_dead_letter_filters(demo):
    with ThreadingHTTPServer(("127.0.0.1", 0), demo.MockServiceHandler) as server:
        worker = Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/mock/payments-api/dlq/messages"
            for query, count in [
                ("queue_name=payments.dlq&source_queue_name=payments.authorizer", 1),
                ("queue_name=elsewhere", 0),
                ("source_queue_name=elsewhere", 0),
            ]:
                with urlopen(f"{url}?limit=1&{query}", timeout=5) as response:
                    page = json.load(response)
                assert len(page["items"]) == count
                assert page["next_cursor"] is None
        finally:
            server.shutdown()
            worker.join()


def test_operator_registration_requires_explicit_consent(demo, monkeypatch, capsys):
    requests = []

    def send(request, timeout):
        requests.append(request)
        if not request.has_header("Authorization"):
            raise HTTPError(request.full_url, 401, "Unauthorized", {}, None)
        if request.get_method() == "POST" and request.full_url.endswith("/services"):
            raise HTTPError(request.full_url, 409, "Conflict", {}, None)
        return BytesIO()

    monkeypatch.setattr(demo, "urlopen", send)
    monkeypatch.setenv("RELAYNA_STUDIO_OPERATOR_TOKEN", "test-only")
    assert demo.main(["register", "--no-seed"]) == 1
    requests.clear()
    assert demo.main(["register", "--use-operator-token"]) == 0
    assert len(requests) == 4 * len(demo.MOCK_SERVICES)
    for req in requests:
        assert req.unredirected_hdrs["Authorization"] == "Bearer test-only"
        if req.get_method() == "PATCH":
            assert "service_id" not in json.loads(req.data)
    assert "test-only" not in "".join(capsys.readouterr())
    requests.clear()
    assert demo.main(["register", "--use-operator-token", "--studio-url", "http://remote.example"]) == 1
    monkeypatch.delenv("RELAYNA_STUDIO_OPERATOR_TOKEN")
    assert demo.main(["register", "--use-operator-token"]) == 1
    assert not requests


@pytest.mark.parametrize("receipt", [None, {}, {"inserted": False, "duplicate": 0, "invalid": 0}])
def test_missing_seed_counts_are_not_zero(demo, monkeypatch, capsys, receipt):
    monkeypatch.setattr(demo, "make_request", lambda *a, **kw: receipt)
    assert demo.main(["register", "--seed", "--no-refresh"]) == 1
    assert "seeded_events" not in capsys.readouterr().out
