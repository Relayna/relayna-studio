"""Deployment-only authorization for portable reads. Never part of a registry record."""

import json
import os
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, TypeAdapter, ValidationError, field_validator

if TYPE_CHECKING:
    from .registry import ServiceRecord


class _ServiceBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    base_url: str
    environment: str
    token: SecretStr

    @field_validator("token")
    @classmethod
    def _validate_token(cls, token: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token.get_secret_value()):
            raise ValueError("Invalid bearer credential")
        return token

    @field_validator("base_url")
    @classmethod
    def _validate_target(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in {"127.0.0.1", "::1"}):
            raise ValueError("HTTPS required outside loopback")
        if not parts.hostname or parts.username is not None or parts.query or parts.fragment:
            raise ValueError("Invalid service URL")
        return value.rstrip("/")

    def matches(self, record: "ServiceRecord") -> bool:
        return (
            record.base_url == self.base_url
            and record.environment == self.environment
            and record.auth_mode == "internal_network"
        )


class _ReadAccess(_ServiceBinding):
    async def get(
        self, path: str, *, timeout: float | httpx.Timeout, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        if not re.fullmatch(r"/(?:relayna/capabilities|(?:status|history)/[A-Za-z0-9][A-Za-z0-9._~-]{0,255})", path):
            raise _ReadDenied
        token = self.token.get_secret_value()
        # A protected response must never seed cookies for another registration.
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            response = await client.get(
                self.base_url + path, headers={"Authorization": f"Bearer {token}"}, params=params
            )
        if response.status_code != 200:
            # Untrusted error details may echo the credential. Keep only the status.
            return httpx.Response(response.status_code)
        try:
            if token in json.dumps(response.json(), ensure_ascii=False):
                raise _ReadDenied
        except ValueError:
            raise _ReadDenied from None
        return response


class _ReadDenied(Exception):
    pass


class _ServiceReads:
    def __init__(self) -> None:
        raw = os.environ.get("RELAYNA_STUDIO_SERVICE_READS", "{}")
        try:
            self._bindings = TypeAdapter(dict[str, _ReadAccess]).validate_json(raw)
        except ValidationError:
            raise ValueError("Invalid RELAYNA_STUDIO_SERVICE_READS configuration") from None

    def for_record(self, record: "ServiceRecord") -> _ReadAccess | None:
        access = self._bindings.get(record.service_id)
        if access and not access.matches(record):
            raise _ReadDenied
        return access
