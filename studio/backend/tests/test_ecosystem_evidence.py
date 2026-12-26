from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import NoPermissionError
from relayna_studio._ecosystem_evidence import _GatewayUsage, _SpooltailEvidence
from relayna_studio.database import PostgresStudioEventStore
from relayna_studio.events import RedisStudioEventStore, StudioEventListResponse, StudioEventStore
from relayna_studio.registry import StudioOutboundUrlPolicy
from test_studio_federation import FakePipeline, FakeRedis, make_record


def test_gateway_usage_can_be_disabled_with_an_empty_token(monkeypatch):
    monkeypatch.setenv("RELAYNA_STUDIO_GATEWAY_URL", "https://gateway.example.test")
    monkeypatch.setenv("RELAYNA_STUDIO_GATEWAY_USAGE_TOKEN", "")
    assert _GatewayUsage.from_environment() is None


@pytest.mark.parametrize("mapping", ["not-json", "[]", "{}", '{"sdk":5}', '{"sdk":""}'])
def test_gateway_usage_requires_an_explicit_valid_service_map(monkeypatch, mapping):
    monkeypatch.setenv("RELAYNA_STUDIO_GATEWAY_URL", "https://gateway.example.test")
    monkeypatch.setenv("RELAYNA_STUDIO_GATEWAY_USAGE_TOKEN", "local-test")
    monkeypatch.setenv("RELAYNA_STUDIO_GATEWAY_SERVICE_MAP", mapping)
    with pytest.raises(ValueError):
        _GatewayUsage.from_environment()


@pytest.mark.asyncio
async def test_unavailable_or_invalid_observations_do_not_inflate_totals():
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"broker": "spooltail", "payload_reads": -1}))
    async with httpx.AsyncClient(transport=transport) as client:
        policy = StudioOutboundUrlPolicy(allowed_hosts=["sdk.example.test"])
        projection = _SpooltailEvidence(AsyncMock(spec=StudioEventStore), client, policy)
        assert await projection._broker("https://sdk.example.test") is None
        assert await projection._usage("sdk", "task-1") is None
    invalid_row = {"event_type": "gateway.usage", "payload": {"total_tokens": 100}}
    usage = projection._summarize_usage([invalid_row], source_available=False)
    assert usage["observations"] == usage["total_tokens"] == 0


async def _replay(store, *seconds):
    service = make_record(service_id="sdk", base_url="https://sdk.example.test")
    events = [
        {"event_id": f"{i}-0", "task_id": "task", "timestamp": f"2026-11-27T00:00:{i % 60:02}Z", "status": "processing"}
        for i in seconds
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(404))) as client:
        projection = _SpooltailEvidence(store, client, StudioOutboundUrlPolicy(allowed_hosts=["sdk.example.test"]))
        return await projection.enrich(service, "task", {"events": events}, None, broker_available=False)


@pytest.mark.asyncio
async def test_saved_history_uses_bounded_key_checks_without_insert_or_ttl_refresh(mocker):
    redis = FakeRedis()
    store = RedisStudioEventStore(redis)
    expected = await _replay(store, *range(257))
    insert = mocker.spy(store, "insert_event")
    check = mocker.spy(FakePipeline, "pttl")
    execute = mocker.spy(FakePipeline, "execute")
    assert await _replay(store, *range(257)) == expected
    assert check.call_count == 257
    assert execute.await_count == 3
    insert.assert_not_awaited()


@pytest.mark.asyncio
async def test_mixed_replay_keeps_order_and_skips_only_live_duplicates(mocker):
    redis = FakeRedis()
    store = RedisStudioEventStore(redis)
    await _replay(store, 1, 2)
    insert = mocker.spy(store, "insert_event")
    await _replay(store, 1, 4, 2, 3)
    assert [call.args[0].event.cursor for call in insert.await_args_list] == ["4-0", "3-0"]
    saved = await store.list_task_events("sdk", "task")
    assert [item.out_of_order for item in saved.items] == [False, True, False, False]


@pytest.mark.asyncio
async def test_potentially_expired_duplicate_still_uses_nx(mocker):
    redis = FakeRedis()
    store = RedisStudioEventStore(redis, ttl_seconds=60)
    await _replay(store, 1, 2)
    write = mocker.spy(redis, "set")
    # Only the second key could have expired while the batch was in flight.
    mocker.patch.object(FakePipeline, "execute", return_value=[60000, 1])
    mocker.patch("relayna_studio.events.monotonic", side_effect=[0, 0.01, 0.01])
    await _replay(store, 1, 2)
    write.assert_awaited_once()
    assert write.await_args.kwargs == {"nx": True, "ex": 60}
    assert write.spy_return is False


@pytest.mark.asyncio
async def test_duplicate_check_propagates_disconnect(mocker):
    store = RedisStudioEventStore(FakeRedis())
    mocker.patch.object(FakePipeline, "execute", side_effect=RedisConnectionError())
    with pytest.raises(RedisConnectionError):
        await _replay(store, 1, 2)


@pytest.mark.asyncio
async def test_denied_ttl_read_uses_original_writes_and_respects_write_denial(mocker):
    redis = FakeRedis()
    store = RedisStudioEventStore(redis)
    await _replay(store, 1, 2)
    mocker.patch.object(FakePipeline, "execute", side_effect=NoPermissionError())
    insert = mocker.spy(store, "insert_event")
    await _replay(store, 1, 2)
    assert insert.await_count == 2
    mocker.patch.object(redis, "set", side_effect=NoPermissionError("write denied"))
    with pytest.raises(NoPermissionError, match="write denied"):
        await _replay(store, 1, 2)


@pytest.mark.asyncio
async def test_postgres_replay_still_inserts_sequentially():
    store = AsyncMock(spec=PostgresStudioEventStore)
    store.list_task_events.return_value = StudioEventListResponse(count=0, items=[])
    await _replay(store, 2, 1)
    assert [call.args[0].event.cursor for call in store.insert_event.await_args_list] == ["2-0", "1-0"]
