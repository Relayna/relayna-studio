import asyncio
from collections.abc import Callable

import httpx
from fastapi import FastAPI
from relayna_studio import ServiceRecord, create_studio_app, get_studio_runtime


def make_provider_app(handler: Callable[[httpx.Request], httpx.Response]) -> FastAPI:
    return create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        federation_client_factory=lambda timeout: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), timeout=timeout
        ),
    )


def install_service(app: FastAPI, record: ServiceRecord) -> None:
    runtime = get_studio_runtime(app)
    asyncio.run(runtime.registry_store.create(record))
