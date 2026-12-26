"""Exercise Studio authorization, portable delegation and durable cross-request exclusion."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from relayna_studio._operator_auth import _MEMBER
from relayna_studio._portable import _read_capabilities
from relayna_studio._task_actions import _approval, _task_action_router
from relayna_studio.audit_context import reset_actor_user_id, set_actor_user_id
from relayna_studio.auth import StudioRole
from relayna_studio.database import StudioDatabase, audit_log
from relayna_studio.federation import StudioFederationService
from relayna_studio.registry import ServiceRegistryService
from sqlalchemy import select
from test_service_reads import BASE, ENV, stub
from test_studio_federation import make_capability_document, make_record

SETTING = "RELAYNA_STUDIO_TASK_ACTIONS"
URL = "/studio/tasks/reports/t/actions"
CONFIRM = {"confirm_task_id": "t", "action": "approve", "event_id": "e1", "question_id": "q", "revision": 0}


def descriptor():
    schema = {"type": "object", "properties": {"approved": {"type": "boolean"}}, "required": ["approved"]}
    shared = {"version": "1.0", "title": "Reports", "input_schema": {"type": "object"}, "description": "Review"}
    return make_capability_document(supported_routes=["status.latest", "status.history"]) | {
        "topology_kind": "rabbitmq_redis",
        "feature_flags": [
            "relayna.service.v1",
            "relayna.task_history.v1",
            "relayna.interactions.v1",
            "relayna.cancel.v1",
        ],
        "service_profile": shared
        | {
            "mode": "interactive",
            "side_effects": "external",
            "output": "text",
            "backend": "rabbitmq_redis",
            "cancellation": True,
        },
        "interaction": shared | {"actions": [{"name": "approve", "input_schema": schema}]},
    }


def event():
    question = {"id": "q", "prompt": "Proceed?", "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()}
    return {
        "event_id": "e1",
        "task_id": "t",
        "status": "waiting_for_approval",
        "meta": {"interaction": {"revision": 0, "allowed_actions": ["approve"], "question": question}},
    }


def test_require_live_boolean_approval_and_valid_deadline():
    doc = _read_capabilities(descriptor())
    assert _approval(doc, event()) == ("q", 0)
    assert not _approval(doc, {})
    stale = event()
    stale["meta"]["interaction"]["question"]["expires_at"] = "2000-01-01T00:00:00Z"
    assert not _approval(doc, stale)
    doc.interaction["actions"][0]["input_schema"]["properties"] = {}
    assert not _approval(doc, event())
    doc.interaction["actions"] = []
    assert not _approval(doc, event())
    doc.interaction = None
    assert not _approval(doc, event())


def test_malformed_bindings_fail_closed(monkeypatch):
    monkeypatch.setenv(SETTING, '{"reports":{"token":"private"}}')
    with pytest.raises(ValueError, match="^Invalid RELAYNA_STUDIO_TASK_ACTIONS configuration$"):
        _task_action_router(None, None)


@pytest_asyncio.fixture
async def actions(monkeypatch):
    url = os.getenv("RELAYNA_STUDIO_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires disposable PostgreSQL")
    db = StudioDatabase(url)
    task = "t" + uuid4().hex
    doc = descriptor()
    record = make_record(
        service_id="reports", base_url=BASE, capabilities=_read_capabilities(doc).model_dump(mode="json")
    )
    binding = {"base_url": BASE, "environment": "prod"}
    monkeypatch.setenv(
        SETTING, json.dumps({"reports": binding | {"token": "write-only", "actions": ["approve", "deny", "cancel"]}})
    )
    monkeypatch.setenv(ENV, json.dumps({"reports": binding | {"token": "read-only"}}))
    state = SimpleNamespace(
        doc=doc,
        record=record,
        event=event() | {"task_id": task},
        member=_MEMBER,
        sent=[],
        code=202,
        task=task,
        path=URL.replace("/t/", "/" + task + "/"),
        body=CONFIRM | {"confirm_task_id": task},
    )

    def respond(request):
        if request.method == "GET":
            assert request.headers["authorization"] == "Bearer read-only"
            if request.url.path.endswith("/relayna/capabilities"):
                return httpx.Response(200, json=state.doc)
            return httpx.Response(200, json={"task_id": task, "event": state.event})
        assert request.headers["authorization"] == "Bearer write-only"
        assert request.method == "POST"
        payload = json.loads(request.content)
        state.sent.append((str(request.url), payload))
        if state.code == 0:
            raise httpx.ReadTimeout("private")
        return httpx.Response(
            state.code,
            json={
                "task_id": task,
                "interaction_id": payload.get("interaction_id"),
                "status": "received",
                "detail": "private",
            },
        )

    stub(monkeypatch, respond)
    async with httpx.AsyncClient() as client:
        registry = ServiceRegistryService(store=SimpleNamespace(get=AsyncMock(return_value=record)))
        federation = StudioFederationService(registry, client)
        app = FastAPI()

        @app.middleware("http")
        async def identity(request: Request, call_next):
            request.state.studio_member = state.member
            token = set_actor_user_id("shared-operator")
            try:
                return await call_next(request)
            finally:
                reset_actor_user_id(token)

        app.include_router(_task_action_router(federation, db))
        app.include_router(_task_action_router(federation, None), prefix="/no-db")
        for prefix, override in (
            ("same", {"token": "read-only"}),
            ("other", {"environment": "staging"}),
            ("cancel", {}),
        ):
            entry = binding | {"token": "write-only", "actions": ["cancel"]} | override
            monkeypatch.setenv(SETTING, json.dumps({"reports": entry}))
            app.include_router(_task_action_router(federation, db), prefix="/" + prefix)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://studio") as api:
            state.api = api
            state.db = db
            yield state
    await db.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["approve", "deny", "cancel"])
async def test_at_most_one_audited_dispatch(actions, action):
    a = actions
    preview = (await a.api.get(a.path)).json()
    assert preview == {"actions": ["approve", "cancel", "deny"], "event_id": "e1", "question_id": "q", "revision": 0}
    body = a.body | {"action": action}
    results = await asyncio.gather(*(a.api.post(a.path, json=body) for _ in range(2)))
    assert sorted(r.status_code for r in results) == [202, 409]
    assert (await a.api.get(a.path)).json() == {"attempted": True}
    assert len(a.sent) == 1
    url, payload = a.sent[0]
    if action == "cancel":
        assert url.endswith("/cancel") and payload == {"mode": "graceful"}
    else:
        assert url.endswith("/interactions") and payload == {
            "action": "approve",
            "expected_revision": 0,
            "question_id": "q",
            "input": {"approved": action == "approve"},
            "interaction_id": next(r.json()["operation_id"] for r in results if r.status_code == 202),
        }
    async with a.db.sessions() as session:
        rows = (
            await session.execute(select(audit_log).where(audit_log.c.target_id == json.dumps(["reports", a.task])))
        ).all()
    assert {r.action for r in rows} == {"task_action.reserved", "task_action.received", "task_action.denied"}
    assert {r.actor_user_id for r in rows} == {"shared-operator"}
    assert "write-only" not in str(rows) and "private" not in str(rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["approve", "deny"])
async def test_changed_prompt_blocks_reviewed_decision_before_reservation(actions, action):
    a = actions
    preview = (await a.api.get(a.path + "?include_prompt=true")).json()
    assert preview["question_prompt"] == "Proceed?"
    body = a.body | {"action": action, "question_prompt": preview["question_prompt"]}
    question = a.event["meta"]["interaction"]["question"]
    question["prompt"] = "Delete the report?"
    assert (await a.api.post(a.path, json=body)).status_code == 409
    assert not a.sent
    assert (await a.api.post(a.path, json=body | {"question_prompt": question["prompt"]})).status_code == 202
    assert len(a.sent) == 1
    assert "Delete the report?" not in str(a.sent)
    async with a.db.sessions() as session:
        rows = (
            await session.execute(select(audit_log).where(audit_log.c.target_id == json.dumps(["reports", a.task])))
        ).all()
    assert "Proceed?" not in str(rows) and "Delete the report?" not in str(rows)


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "expected"), [(403, 403), (409, 409), (500, 502), (0, 502)])
async def test_denied_or_unknown_action_never_repeated(actions, status, expected):
    a = actions
    a.code = status
    res = await a.api.post(a.path, json=a.body)
    assert res.status_code == expected and "private" not in res.text
    assert (await a.api.post(a.path, json=a.body)).status_code == 409
    assert len(a.sent) == 1


@pytest.mark.asyncio
async def test_deny_without_role_grant_audit_or_fresh_evidence(actions):
    a = actions
    for member in [None, _MEMBER.model_copy(update={"role": StudioRole.READONLY})]:
        a.member = member
        assert (await a.api.get(a.path)).status_code == 403
        assert (await a.api.post(a.path, json=a.body)).status_code == 403
    a.member = _MEMBER
    assert "question_prompt" not in (await a.api.get("/cancel" + a.path + "?include_prompt=true")).json()
    assert (await a.api.get("/same" + a.path)).status_code == 403
    assert (await a.api.get("/other" + a.path)).status_code == 403
    assert (await a.api.post("/same" + a.path, json=a.body)).status_code == 403
    assert (await a.api.post("/no-db" + a.path, json=a.body)).status_code == 503
    other = a.path.replace("/reports/", "/other/")
    assert (await a.api.get(other)).json() == {}
    assert (await a.api.post(other, json=a.body)).status_code == 403
    for patch in ({"confirm_task_id": "wrong"}, {"event_id": "old"}, {"revision": 1}, {"question_id": "wrong"}):
        assert (await a.api.post(a.path, json=a.body | patch)).status_code == 409
    a.event["status"] = "completed"
    assert (await a.api.get(a.path)).json() == {}
    a.event["event_id"] = None
    assert (await a.api.get(a.path)).json() == {}
    a.doc["relayna_version"] = "1.99.0"
    assert (await a.api.get(a.path)).json() == {}
    a.doc.clear()
    assert (await a.api.get(a.path)).status_code == 409
    a.record.environment = "other"
    assert (await a.api.get(a.path)).status_code == 409
    assert not a.sent


@pytest.mark.asyncio
async def test_only_offer_actions_for_confirmable_event_ids(actions):
    a = actions
    a.event["event_id"] = "x" * 513
    assert (await a.api.get(a.path)).json() == {}
    assert (await a.api.post(a.path, json=a.body | {"event_id": a.event["event_id"]})).status_code == 422
    assert (await a.api.post(a.path, json=a.body)).status_code == 409
    assert not a.sent

    a.event["event_id"] = "x" * 512
    preview = (await a.api.get(a.path)).json()
    assert "cancel" in preview["actions"]
    assert (
        await a.api.post(a.path, json=a.body | {"action": "cancel", "event_id": preview["event_id"]})
    ).status_code == 202
    assert len(a.sent) == 1


@pytest.mark.asyncio
async def test_controls_require_both_advertised_capability_and_matching_snapshot(actions):
    a = actions
    a.doc["feature_flags"].remove("relayna.cancel.v1")
    a.doc["service_profile"]["cancellation"] = False
    a.record.capabilities = _read_capabilities(a.doc).model_dump(mode="json")
    assert (await a.api.get(a.path)).json()["actions"] == ["approve", "deny"]
    assert (await a.api.post(a.path, json=a.body | {"action": "cancel"})).status_code == 409
    a.event["meta"]["interaction"]["question"]["expires_at"] = "2020-01-01T00:00:00Z"
    assert (await a.api.get(a.path)).json()["actions"] == []
    assert (await a.api.post(a.path, json=a.body)).status_code == 409
    assert not a.sent
