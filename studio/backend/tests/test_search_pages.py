from __future__ import annotations

from unittest.mock import AsyncMock

import fakeredis.aioredis
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from relayna_studio import RedisServiceRegistryStore, ServiceRegistryService
from relayna_studio.events import RedisStudioEventStore
from relayna_studio.federation import StudioFederationService, create_federation_router
from relayna_studio.search import (
    RedisStudioSearchStore,
    StudioSearchService,
    StudioTaskSearchDocument,
    StudioTaskSearchQuery,
    create_studio_search_router,
)
from test_studio_search import _create_service


def _search() -> StudioSearchService:
    redis = fakeredis.aioredis.FakeRedis()
    return StudioSearchService(
        ServiceRegistryService(store=RedisServiceRegistryStore(redis)),
        RedisStudioEventStore(redis),
        RedisStudioSearchStore(redis),
    )


def _document(task_id: str) -> StudioTaskSearchDocument:
    return StudioTaskSearchDocument(
        service_id="payments-api",
        service_name="Payments",
        environment="prod",
        task_id=task_id,
        last_seen_at="2026-04-10T09:00:00Z",
        detail_path=f"/studio/tasks/payments-api/{task_id}",
    )


@pytest.mark.parametrize("params", [{"status": "  "}, {"service_id": " ", "stage": " "}, {"from": "bad"}, {"to": "no"}])
def test_invalid_redis_search_does_not_enumerate_documents(params):
    search = _search()
    search.store.list_task_document_ids = AsyncMock(return_value=set())
    app = FastAPI()
    app.include_router(create_studio_search_router(search_service=search))
    with TestClient(app) as client:
        response = client.get("/studio/tasks/search", params=params)
    assert response.status_code == 422
    search.store.list_task_document_ids.assert_not_awaited()


@pytest.mark.asyncio
async def test_redis_search_continues_after_deleted_boundary_with_tied_times():
    search = _search()
    for task_id in "abcd":
        await search.store.set_task_document(_document(task_id))
    query = StudioTaskSearchQuery(service_id="payments-api", limit=2)
    first = await search.search_tasks(query)
    assert [item.task_id for item in first.items] == ["d", "c"]
    assert first.next_cursor
    await search.store.delete_task_document(first.items[-1].document_id)
    second = await search.search_tasks(query.model_copy(update={"cursor": first.next_cursor}))
    assert [item.task_id for item in second.items] == ["b", "a"]
    assert second.next_cursor is None


@pytest.mark.asyncio
@pytest.mark.parametrize("task_id", ["task#2?x=%3F", "group/actions"])
async def test_retained_search_links_resolve_exact_task_without_shadowing_subroutes(task_id):
    search = _search()
    await _create_service(search.registry_service, "payments-api")
    await search.store.set_task_document(_document(task_id))
    result = await search.search_tasks(StudioTaskSearchQuery(task_id=task_id))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/status/"):
            assert request.url.path == f"/status/{task_id}"
            return httpx.Response(200, json={"task_id": task_id, "event": {"status": "running"}})
        return httpx.Response(404)

    app = FastAPI()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        app.include_router(
            create_federation_router(federation_service=StudioFederationService(search.registry_service, client))
        )

        @app.get("/studio/tasks/{service_id}/{task_id}/actions")
        def actions():
            return ["actions"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://studio.example.test"
        ) as ui:
            detail = await ui.get(result.items[0].detail_path)
            assert detail.status_code == 200
            assert detail.json()["task_id"] == task_id
            assert detail.json()["latest_status"]["event"]["status"] == "running"
            assert (await ui.get("/studio/tasks/payments-api/group/actions")).json() == ["actions"]
