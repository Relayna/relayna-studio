"""Explicitly delegated portable commands. Never retry an uncertain dispatch."""

import json
import os
import re
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt, TypeAdapter, ValidationError
from sqlalchemy import func, select

from ._portable import _PortableCapabilities
from ._service_reads import _ReadDenied, _ServiceBinding
from .auth import StudioMember, StudioMemberStatus, StudioRole
from .database import StudioDatabase, _append_audit, audit_log
from .federation import StudioFederationError, StudioFederationService
from .registry import CapabilityRefreshError, ServiceNotFoundError

_Action = Literal["approve", "deny", "cancel"]
_MAX_EVENT_ID_LENGTH = 512
_ID = r"[A-Za-z0-9][A-Za-z0-9._~-]{0,255}"
_STALE = "Task state changed or the action is unavailable. Reload before deciding."
_UNKNOWN = "Action outcome unknown. Do not repeat it. Check task history and the upstream record."


class _Access(_ServiceBinding):
    actions: frozenset[_Action]


class _Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: _Action
    confirm_task_id: str
    event_id: str = Field(min_length=1, max_length=_MAX_EVENT_ID_LENGTH)
    question_id: str | None = None
    question_prompt: str | None = None
    revision: StrictInt | None = None


def _admin(request: Request) -> StudioMember:
    member = getattr(request.state, "studio_member", None)
    if (
        not isinstance(member, StudioMember)
        or member.role != StudioRole.ADMIN
        or member.status != StudioMemberStatus.ACTIVE
    ):
        raise HTTPException(403, "Active Studio administrator access required.")
    return member


def _approval(document: _PortableCapabilities, event: dict[str, Any]) -> tuple[str, int] | None:
    if document.service_profile.mode != "interactive" or not document.interaction:
        return None
    actions = [a for a in document.interaction["actions"] if isinstance(a, dict) and a.get("name") == "approve"]
    if len(actions) != 1:
        return None
    schema = actions[0].get("input_schema")
    if not (
        isinstance(schema, dict)
        and schema.get("type") == "object"
        and schema.get("required") == ["approved"]
        and schema.get("properties") == {"approved": {"type": "boolean"}}
    ):
        return None
    try:
        state = event["meta"]["interaction"]
        question = state["question"]
        revision = state["revision"]
        if (
            state["allowed_actions"] != ["approve"]
            or type(revision) is not int
            or revision < 0
            or not re.fullmatch(_ID, question["id"])
            or not isinstance(question["prompt"], str)
            or not question["prompt"].strip()
            or datetime.fromisoformat(question["expires_at"]) <= datetime.now(UTC)
        ):
            return None
        return question["id"], revision
    except (KeyError, TypeError, ValueError):
        return None


async def _available(
    federation: StudioFederationService, access: _Access, service_id: str, task_id: str, *, include_prompt: bool = False
) -> dict[str, Any]:
    try:
        service = await federation._get_proxyable_service(service_id)
        federation._validate_service_base_url(service)
        read = federation._reads.for_record(service)
        if not access.matches(service) or (read and read.token == access.token) or not re.fullmatch(_ID, task_id):
            raise HTTPException(403, "Task action binding is unavailable.")
        # Re-discover the live descriptor. Form schemas are deliberately absent from registry exports.
        registered, document = await federation.registry_service.fetch_capability_document(service_id)
        if (
            not isinstance(document, _PortableCapabilities)
            or registered != service
            or document.model_dump(mode="json") != service.capabilities
            or "status.latest" not in document.supported_routes
            or "relayna.task_history.v1" not in document.feature_flags
        ):
            return {}
        event = (await federation._fetch_status(service, task_id))["event"]
    except (_ReadDenied, CapabilityRefreshError, ServiceNotFoundError, StudioFederationError):
        raise HTTPException(409, _STALE) from None
    event_id = event.get("event_id")
    if (
        not isinstance(event_id, str)
        or not 1 <= len(event_id) <= _MAX_EVENT_ID_LENGTH
        or event.get("task_id") != task_id
    ):
        return {}
    status = event.get("status")
    if status not in ("running", "queued", "waiting_for_approval", "waiting_for_input"):
        return {}
    options: dict[str, Any] = {"event_id": event_id}
    allowed = set()
    if document.service_profile.cancellation:
        allowed.add("cancel")
    if status == "waiting_for_approval" and (approval := _approval(document, event)):
        options["question_id"], options["revision"] = approval
        if include_prompt and access.actions.intersection({"approve", "deny"}):
            options["question_prompt"] = event["meta"]["interaction"]["question"]["prompt"]
        allowed.update(("approve", "deny"))
    return options | {"actions": sorted(access.actions & allowed)}


async def _reserve(database: StudioDatabase, target: str, actor: str, details: dict[str, str]) -> None:
    # Serialize concurrent operators across replicas. The append-only reservation survives
    # crashes, an ambiguous network response and a reload with a newer event ID.
    async with database.transaction() as session:
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(target, 0))))
        if await session.scalar(_reserved(target)):
            raise HTTPException(409, "A task action was already attempted. Check history. Do not repeat it.")
        await _append_audit(
            session,
            action="task_action.reserved",
            target_type="portable_task",
            target_id=target,
            actor_user_id=actor,
            details=details,
        )


def _reserved(target: str):
    return (
        select(audit_log.c.id)
        .where(
            audit_log.c.target_type == "portable_task",
            audit_log.c.target_id == target,
            audit_log.c.action == "task_action.reserved",
        )
        .limit(1)
    )


async def _send(access: _Access, task_id: str, command: _Confirmation, operation_id: str) -> None:
    cancel = command.action == "cancel"
    path = "cancel" if cancel else "interactions"
    payload = (
        {"mode": "graceful"}
        if cancel
        else {
            "interaction_id": operation_id,
            "action": "approve",
            "input": {"approved": command.action == "approve"},
            "question_id": command.question_id,
            "expected_revision": command.revision,
        }
    )
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False) as client:
            response = await client.post(
                f"{access.base_url}/tasks/{task_id}/{path}",
                json=payload,
                headers={"Authorization": f"Bearer {access.token.get_secret_value()}"},
            )
        if response.status_code in {401, 403}:
            raise HTTPException(403, "The service denied this action.")
        if response.status_code in {404, 409, 422}:
            raise HTTPException(409, _STALE)
        receipt = response.json()
        if (
            response.status_code == 202
            and isinstance(receipt, dict)
            and receipt.get("task_id") == task_id
            and (cancel or (receipt.get("interaction_id") == operation_id and receipt.get("status") == "received"))
        ):
            return
    except (httpx.HTTPError, ValueError):
        pass
    raise HTTPException(502, _UNKNOWN)


def _task_action_router(federation: StudioFederationService, database: StudioDatabase | None) -> APIRouter:
    router = APIRouter()
    try:
        grants = TypeAdapter(dict[str, _Access]).validate_json(os.getenv("RELAYNA_STUDIO_TASK_ACTIONS", "{}"))
    except ValidationError:
        raise ValueError("Invalid RELAYNA_STUDIO_TASK_ACTIONS configuration") from None

    @router.get("/studio/tasks/{service_id}/{task_id}/actions")
    async def options(
        request: Request, response: Response, service_id: str, task_id: str, include_prompt: bool = False
    ):
        _admin(request)
        response.headers["Cache-Control"] = "no-store"
        access = grants.get(service_id)
        if not database or not access:
            return {}
        async with database.sessions() as session:
            if await session.scalar(_reserved(json.dumps([service_id, task_id]))):
                return {"attempted": True}
        return await _available(federation, access, service_id, task_id, include_prompt=include_prompt)

    @router.post("/studio/tasks/{service_id}/{task_id}/actions", status_code=202)
    async def submit(request: Request, service_id: str, task_id: str, command: _Confirmation):
        actor = _admin(request)
        if not database:
            raise HTTPException(503, "Task actions require durable auditing.")
        target = json.dumps([service_id, task_id])
        operation_id = uuid4().hex
        details = {"operation_id": operation_id, "action": command.action, "service_id": service_id, "task_id": task_id}
        try:
            access = grants.get(service_id)
            if not access or command.action not in access.actions:
                raise HTTPException(403, "Action not delegated for this service.")
            options = await _available(
                federation, access, service_id, task_id, include_prompt=command.question_prompt is not None
            )
            if (
                command.confirm_task_id != task_id
                or command.event_id != options.get("event_id")
                or command.action not in options.get("actions", [])
                or command.question_id != options.get("question_id")
                or command.question_prompt != options.get("question_prompt")
                or command.revision != options.get("revision")
            ):
                raise HTTPException(409, _STALE)
            await _reserve(database, target, actor.user_id, details)
            await _send(access, task_id, command, operation_id)
        except HTTPException as exc:
            await database.append_audit(
                action="task_action.unknown" if exc.status_code == 502 else "task_action.denied",
                target_type="portable_task",
                target_id=target,
                details=details | {"status": exc.status_code},
            )
            raise
        await database.append_audit(
            action="task_action.received", target_type="portable_task", target_id=target, details=details
        )
        return {"status": "received", "operation_id": operation_id}

    return router
