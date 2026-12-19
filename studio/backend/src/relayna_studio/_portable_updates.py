"""Use portable SSE as an invalidation signal. Task data always comes from federation."""

import asyncio
import re

import httpx

from ._service_reads import _ReadAccess


async def _signal(response: httpx.Response, after: str) -> str:
    if response.status_code == 410:
        return "gap"
    if response.status_code in (401, 403):
        return "denied"
    if (
        response.status_code != 200
        or response.headers.get("content-type", "").split(";")[0].strip().lower() != "text/event-stream"
        or response.headers.get("content-encoding", "identity") != "identity"
    ):
        return "unavailable"

    remaining = 512 * 1024
    buffer = bytearray()
    kind = cursor = b""
    async for chunk in response.aiter_raw():
        remaining -= len(chunk)
        if remaining < 0:
            return "unavailable"
        buffer.extend(chunk)
        lines = buffer.split(b"\n")
        buffer = lines.pop()
        for line in lines:
            line = line.removesuffix(b"\r")
            if not line:
                if kind == b"gap":
                    return "gap"
                if kind == b"error":
                    return "unavailable"
                if kind == b"status" and cursor != after.encode():
                    return "changed"
                kind = cursor = b""
            elif line.startswith(b"event:"):
                kind = line[6:].strip()
            elif line.startswith(b"id:"):
                cursor = line[3:].strip()
    return "unavailable"


async def _wait_for_change(base_url: str, task_id: str, after: str, access: _ReadAccess | None) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._~-]{0,255}", task_id) or not re.fullmatch(r"[!-~]{1,512}", after):
        return "unavailable"
    headers = {"Last-Event-ID": after, "Accept": "text/event-stream", "Accept-Encoding": "identity"}
    if access:
        headers["Authorization"] = f"Bearer {access.token.get_secret_value()}"
    # Bound each subscription so permissions and registration are rechecked on reconnect.
    try:
        async with (
            asyncio.timeout(12),
            httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(15, connect=4)) as client,
            client.stream("GET", f"{base_url}/events/{task_id}", headers=headers) as response,
        ):
            return await _signal(response, after)
    except TimeoutError:
        return "idle"
    except httpx.HTTPError:
        return "unavailable"
