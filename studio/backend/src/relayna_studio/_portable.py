"""Read-only discovery for service profiles newer than the pinned Studio SDK."""

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from relayna.api import CapabilityDocument


class _Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["1.0"]
    backend: Literal["spooltail", "rabbitmq_redis"]
    mode: Literal["standard", "interactive", "conversational"]
    side_effects: Literal["read_only", "external"]
    output: Literal["text", "sources"]
    cancellation: StrictBool
    # The registry needs no form content, arbitrary defaults or submission data.
    title: str = Field(exclude=True)
    description: str = Field(exclude=True)
    input_schema: dict[str, Any] = Field(exclude=True)


class _Conversation(BaseModel):
    version: Literal["1.0"]
    strategy: Literal["live", "reexecute", "incremental", "postprocess", "clarify", "read_only"]
    side_effects: Literal["read_only", "external"]
    output: Literal["text", "sources"]
    natural_language: StrictBool
    streaming: StrictBool
    revisions: StrictBool


class _PortableCapabilities(CapabilityDocument):
    service_profile: _Profile
    interaction: dict[str, Any] | None = Field(default=None, exclude=True)
    conversation: _Conversation | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def _check_discovery(self) -> Self:
        profile = self.service_profile
        flags = self.feature_flags
        if profile.backend != self.topology_kind or profile.input_schema.get("type") != "object":
            raise ValueError("Invalid service profile")
        if profile.backend == "rabbitmq_redis" and any(flag.startswith("spooltail.") for flag in flags):
            raise ValueError("Unexpected Spooltail capability")
        interactive = profile.mode != "standard"
        conversational = profile.mode == "conversational"
        if (
            interactive != ("relayna.interactions.v1" in flags)
            or interactive != (self.interaction is not None)
            or conversational != ("relayna.conversation.v1" in flags)
            or conversational != (self.conversation is not None)
            or profile.cancellation != ("relayna.cancel.v1" in flags)
        ):
            raise ValueError("Capability flags disagree with service profile")
        if self.interaction is not None and (
            self.interaction.get("version") != "1.0"
            or self.interaction.get("title") != profile.title
            or self.interaction.get("input_schema") != profile.input_schema
            or not isinstance(self.interaction.get("actions"), list)
            or (not conversational and not self.interaction["actions"])
        ):
            raise ValueError("Inconsistent interaction descriptor")
        if self.conversation and (
            self.conversation.output != profile.output or self.conversation.side_effects != profile.side_effects
        ):
            raise ValueError("Inconsistent conversation descriptor")
        return self


def _read_capabilities(payload: Any) -> CapabilityDocument:
    document = CapabilityDocument.model_validate(payload)
    if "relayna.service.v1" in document.feature_flags:
        return _PortableCapabilities.model_validate(payload)
    return document
