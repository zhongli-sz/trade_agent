"""Explicit transport schemas. Never serialize an agent or a full run snapshot."""

from typing import Annotated

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool

from qtrade_agent.observability.models import RunSpan

Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=2**63 - 1)]
NonBlank = Annotated[str, Field(min_length=1, pattern=r"\S")]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class CreateTask(Command):
    agent: NonBlank
    input: NonBlank
    session_id: NonBlank | None = None
    workspace_id: NonBlank | None = None
    input_artifact_ids: tuple[NonBlank, ...] = ()


class Availability(Command):
    enabled: StrictBool


class Approval(Command):
    interrupt_id: NonBlank
    approved: StrictBool


class Receipt(Command):
    operation_id: NonBlank
    output: JsonValue


class AgentInfo(BaseModel):
    name: str
    version: str
    description: str
    provider: str | None
    model: str | None
    tools: list[str]
    subagents: tuple[str, ...]
    entrypoint: bool
    can_start: bool


class RunView(RunSpan):
    output: str | None
    error: str | None
    waiting_payload: dict[str, JsonValue]
    artifact_ids: tuple[str, ...]
    source_run_id: str | None
