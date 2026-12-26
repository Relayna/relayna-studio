from __future__ import annotations

import fakeredis.aioredis
import httpx
import pytest
from fastapi import FastAPI
from relayna_studio import RedisServiceRegistryStore, ServiceRegistryService
from relayna_studio.events import RedisStudioEventStore
from relayna_studio.federation import StudioFederationService, create_federation_router
from relayna_studio.search import (
    RedisStudioSearchStore,
    StudioSearchService,
    StudioTaskSearchDocument,
    StudioTaskSearchQuery,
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
