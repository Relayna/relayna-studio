"""Regression tests using the real registry and health stores on disposable instances."""

import asyncio
import os
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from postgres_reset import reset_database
from redis.asyncio import Redis
from relayna_studio.database import (
    PostgresServiceRegistryStore,
    PostgresStudioHealthStore,
    PostgresStudioSearchStore,
    StudioDatabase,
)
from relayna_studio.events import RedisStudioEventStore, StudioServiceActivitySnapshot
from relayna_studio.health import RedisStudioHealthStore, StudioHealthRefreshService, create_studio_health_router
from relayna_studio.registry import (
    RedisServiceRegistryStore,
    ServiceRegistryService,
    create_service_registry_router,
)
from relayna_studio.search import RedisStudioSearchStore, StudioSearchService
from test_studio_registry import FakeCapabilityFetcher, make_capability_document, make_record

DATABASE_URL = os.getenv("RELAYNA_STUDIO_TEST_DATABASE_URL")
REDIS_URL = os.getenv("RELAYNA_STUDIO_TEST_REDIS_URL")
pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(not DATABASE_URL or not REDIS_URL, reason="Requires test stores")]
PATH = "/studio/services/payments-api"


@pytest_asyncio.fixture(params=["redis", "postgres"])
async def api(request):
    redis = Redis.from_url(REDIS_URL)
    database = StudioDatabase(DATABASE_URL)
    try:
        if request.param == "postgres":
            await reset_database(database)
            store = PostgresServiceRegistryStore(database)
            health_store = PostgresStudioHealthStore(database)
            search_store = PostgresStudioSearchStore(database)
        else:
            await redis.flushdb()
            store = RedisServiceRegistryStore(redis)
            health_store = RedisStudioHealthStore(redis)
            search_store = RedisStudioSearchStore(redis)
        await store.create(make_record())
        fetcher = FakeCapabilityFetcher(make_capability_document())
        registry = ServiceRegistryService(store=store, capability_fetcher=fetcher)
        events = RedisStudioEventStore(redis)
        search = None
        if request.param == "redis":
            search = StudioSearchService(registry_service=registry, store=search_store, event_store=events)
            registry.set_search_indexer(search)

        class Activity:
            timestamp = datetime.now(UTC).isoformat()

            async def get_service_activity_snapshot(self, service_id):
                return StudioServiceActivitySnapshot(service_id=service_id, latest_status_event_at=self.timestamp)

        app = FastAPI()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://studio") as client:
            health = StudioHealthRefreshService(registry, health_store, Activity(), client, search_indexer=search)
            app.include_router(create_service_registry_router(service_registry=registry, health_service=health))
            app.include_router(create_studio_health_router(health_service=health))
            yield client, fetcher, health_store, search_store
    finally:
        await redis.aclose()
        await database.dispose()


@pytest.mark.parametrize("field,extra", [("log_config", {}), ("metrics_config", {"namespace": "orders"})])
async def test_selectors_required_before_write(api, field, extra):
    client, *_ = api
    config = {"base_url": "https://provider.test", **extra}
    for invalid in [config, dict(config, service_selector_labels={}), dict(config, profile_id="shared")]:
        payload = make_record(service_id="new", base_url="https://new.test").model_dump(mode="json")
        assert (await client.post("/studio/services", json=payload | {field: invalid})).status_code == 422
        response = await client.patch(PATH, json={field: invalid})
        assert response.status_code == 422
        assert (await client.get("/studio/services")).json()["services"][0][field] is None
    config["service_selector_labels"] = {"app": "payments"}
    assert (await client.patch(PATH, json={field: config})).status_code == 200
    assert (await client.get(PATH)).json()[field]["service_selector_labels"] == {"app": "payments"}


async def test_concurrent_updates_have_one_owner(api, monkeypatch):
    client, *_ = api
    other = make_record(service_id="orders", base_url="https://orders.test")
    assert (await client.post("/studio/services", json=other.model_dump(mode="json"))).status_code == 201
    target = "https://new.test"
    # Force both Redis writers to observe the unowned URL before either can commit.
    owner = RedisServiceRegistryStore._get_env_url_owner
    barrier = asyncio.Barrier(2)

    async def read_owner(self, environment, base_url, **kwargs):
        result = await owner(self, environment, base_url, **kwargs)
        if base_url == target and result is None:
            await asyncio.wait_for(barrier.wait(), timeout=30)
        return result

    monkeypatch.setattr(RedisServiceRegistryStore, "_get_env_url_owner", read_owner)
    paths = [PATH, "/studio/services/orders"]
    results = await asyncio.gather(*(client.patch(path, json={"base_url": target}) for path in paths))
    monkeypatch.setattr(RedisServiceRegistryStore, "_get_env_url_owner", owner)
    assert sorted(r.status_code for r in results) == [200, 409]
    winner = next(i for i, response in enumerate(results) if response.status_code == 200)
    loser = 1 - winner
    assert (await client.get(paths[loser])).json()["base_url"] == [make_record().base_url, other.base_url][loser]
    assert (await client.delete(paths[winner])).status_code == 204
    assert (await client.patch(paths[loser], json={"base_url": target})).status_code == 200


@pytest.mark.parametrize("change", [{"base_url": "https://new.test"}, {"environment": "stage"}, {"auth_mode": "none"}])
async def test_binding_change_invalidates_evidence(api, change):
    client, _, health_store, search = api
    before = (await client.post(PATH + "/refresh")).json()
    assert before["health"]["overall_status"] == "healthy"
    assert "_revision" not in before
    renamed = (await client.patch(PATH, json={"name": "New", "base_url": "https://PAYMENTS.example.test/"})).json()
    assert renamed["last_seen_at"] == before["last_seen_at"]
    assert renamed["health"]["overall_status"] == "healthy"
    changed = (await client.patch(PATH, json=change)).json()
    assert changed["status"] == "registered"
    assert changed["capabilities"] is changed["last_seen_at"] is None
    assert changed["health"]["http_status"]["state"] == "unknown"
    assert changed["health"]["capability_status"]["state"] == "missing"
    assert await health_store.get_health("payments-api") is None
    assert (await search.get_service_document("payments-api")).health_status is None
    assert (await client.post(PATH + "/refresh")).json()["health"]["overall_status"] == "healthy"
    await client.patch(PATH, json={"status": "disabled"})
    disabled = (await client.patch(PATH, json={"base_url": "https://third.test"})).json()
    assert disabled["status"] == "disabled"
    assert disabled["capabilities"] is None


@pytest.mark.parametrize("route", ["/refresh", "/health/refresh"])
async def test_late_capabilities_cannot_replace_newer_evidence(api, route):
    client, fetcher, *_ = api
    started, release = asyncio.Event(), asyncio.Event()

    async def fetch(base_url):
        if base_url == make_record().base_url:
            started.set()
            await release.wait()
            return make_capability_document(service_title="Old")
        return make_capability_document(service_title="New")

    fetcher.fetch = fetch
    async with asyncio.timeout(60):
        pending = asyncio.create_task(client.post(PATH + route))
        await started.wait()
        assert (await client.patch(PATH, json={"base_url": "https://new.test"})).status_code == 200
        fresh = (await client.post(PATH + "/refresh")).json()
        assert fresh["capabilities"]["service_metadata"]["service_title"] == "New"
        release.set()
        assert (await pending).status_code == 409
    assert (await client.get(PATH)).json() == fresh


async def test_late_health_write_cannot_repopulate_cleared_cache(api, monkeypatch):
    client, _, health_store, search = api
    write = health_store.set_health

    async def rebind_then_write(*args, **kwargs):
        assert (await client.patch(PATH, json={"base_url": "https://new.test"})).status_code == 200
        return await write(*args, **kwargs)

    monkeypatch.setattr(health_store, "set_health", rebind_then_write)
    assert (await client.post(PATH + "/refresh")).status_code == 409
    assert await health_store.get_health("payments-api") is None
    projection = await search.get_service_document("payments-api")
    assert projection.base_url == "https://new.test"
    assert projection.health_status is None
