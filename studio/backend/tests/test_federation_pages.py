from __future__ import annotations

import base64
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from relayna_studio.federation import JoinMode, StudioFederationError, StudioFederationService
from test_studio_federation import make_capability_document, make_record


def _service(name: str, *routes: str, flags: tuple[str, ...] = ()):
    return make_record(
        service_id=name,
        base_url=f"https://{name}.example.test",
        capabilities=make_capability_document(supported_routes=list(routes)) | {"feature_flags": list(flags)},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("position", [{"cursor": None}, {"skip": True}, {"skip": 0, "done": "false"}])
async def test_invalid_position_is_rejected_before_fanout(position):
    cursor = base64.urlsafe_b64encode(json.dumps({"version": 2, "positions": {"a": position}}).encode()).decode()
    registry = AsyncMock()
    registry.list_services.return_value = [_service("a", "failed_tasks.list")]
    service = StudioFederationService(registry, AsyncMock())
    with pytest.raises(StudioFederationError) as error:
        await service.list_failed_tasks(cursor=cursor)
    assert (error.value.status_code, error.value.code) == (400, "invalid_cursor")
    registry.list_services.assert_not_awaited()


@pytest.mark.asyncio
async def test_global_order_survives_empty_upstream_pages_and_resume():
    registry = AsyncMock()
    registry.list_services.return_value = [_service(name, "failed_tasks.list") for name in ("a", "b")]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "b.example.test":
            return httpx.Response(200, json={"items": [{"failure_id": "older", "failed_at": "09:00"}]})
        cursor = int(request.url.params.get("cursor", "0"))
        items = [] if cursor < 2 else [{"failure_id": "newer", "failed_at": "10:00"}]
        return httpx.Response(200, json={"items": items, "next_cursor": str(cursor + 1) if not items else None})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = StudioFederationService(registry, client)
        first = await service.list_failed_tasks(limit=1)
        assert [item["failure_id"] for item in first["items"]] == ["newer"]
        assert first["next_cursor"]
        second = await service.list_failed_tasks(limit=1, cursor=first["next_cursor"])
        assert [item["failure_id"] for item in second["items"]] == ["older"]
        assert second["next_cursor"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "broken",
    [{}, {"items": None}, {"items": {}}, {"items": [], "next_cursor": 1}, {"items": [], "next_cursor": "loop"}],
)
async def test_malformed_failure_page_is_isolated(broken):
    registry = AsyncMock()
    registry.list_services.return_value = [_service(name, "failed_tasks.list") for name in ("a", "b")]

    def handler(request: httpx.Request) -> httpx.Response:
        data = broken if request.url.host == "a.example.test" else {"items": [{"failure_id": "valid"}]}
        return httpx.Response(200, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        page = await StudioFederationService(registry, client).list_failed_tasks()
    assert [item["failure_id"] for item in page["items"]] == ["valid"]
    assert [(error["service_id"], error["code"]) for error in page["errors"]] == [("a", "invalid_response_shape")]
    assert page["next_cursor"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("feature", ["spooltail.task_history.v1", "relayna.task_history.v1"])
async def test_portable_history_only_peer_contributes_latest_status_and_detail_join(feature):
    registry = AsyncMock()
    source = _service("source", "status.latest")
    peer = _service("peer", "status.history", flags=(feature,))
    registry.get_service.return_value = source
    registry.list_services.return_value = [source, peer]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "source.example.test":
            if request.url.path != "/status/root":
                return httpx.Response(404)
            return httpx.Response(200, json={"task_id": "root", "event": {"correlation_id": "peer-task"}})
        assert request.url.path == "/history/peer-task"
        after = request.url.params.get("after")
        events = {None: [{"event_id": "1", "status": "running"}], "1": [{"event_id": "2", "status": "done"}], "2": []}
        return httpx.Response(200, json={"task_id": "peer-task", "events": events[after]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = StudioFederationService(registry, client)
        detail = await service.get_task_detail("source", "root", join=JoinMode.CORRELATION)
        search = await service.search_tasks("peer-task")
    assert [ref.task_ref.service_id for ref in detail.joined_refs] == ["peer"]
    assert [item.latest_status["event"]["status"] for item in search.items] == ["done"]
