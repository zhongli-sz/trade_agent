"""Application identities and persisted lifecycle records. No engine imports."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue


def new_id() -> str:
    return uuid4().hex


def now() -> datetime:
    return datetime.now(UTC)


class TaskStatus(StrEnum):
    CREATED = "created"
    ACTIVE = "active"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    FAILED = "failed"
    SUCCEEDED = "succeeded"


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    RETRYING = "retrying"
    WAITING = "waiting"
    CANCELLED = "cancelled"
    FAILED = "failed"
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"


class AttemptStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


class AttemptReason(StrEnum):
    INITIAL = "initial"
    RETRY = "retry"
    RESUME = "resume"
    RECOVER = "recover"


class StepType(StrEnum):
    LOCAL_DECISION = "local_decision"
    MODEL_CALL = "model_call"
    APPROVAL = "approval"
    TOOL_CALL = "tool_call"
    SKILL_LOAD = "skill_load"
    SUBAGENT = "subagent"


class WaitingReason(StrEnum):
    APPROVAL = "approval"
    RECONCILIATION = "reconciliation"
    SUBAGENT = "subagent"


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False, extra="forbid")
    id: str = Field(default_factory=new_id)
    created_at: datetime = Field(default_factory=now)


class TokenUsage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )


DEFAULT_WORKSPACE = "default"


class Workspace(Record):
    name: str = Field(min_length=1, max_length=200)


class Session(Record):
    workspace_id: str = DEFAULT_WORKSPACE
    title: str = Field(min_length=1, max_length=200)
    archived: bool = False


class Message(Record):
    session_id: str
    agent: str
    task_id: str
    run_id: str | None = None
    role: Literal["user", "assistant"]
    content: str


class MemoryItem(Record):
    workspace_id: str
    agent: str = Field(min_length=1)
    session_id: str | None = None
    key: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=16384)
    tags: tuple[str, ...] = ()
    pinned: bool = False
    revision: int = 1
    updated_at: datetime = Field(default_factory=now)
    expires_at: datetime | None = None


class Artifact(Record):
    workspace_id: str
    task_id: str
    run_id: str
    step_id: str | None = None
    name: str = Field(min_length=1, max_length=255)
    version: int = Field(ge=1)
    media_type: str = Field(min_length=1)
    size: int = Field(ge=0)
    sha256: str

    def reference(self) -> dict[str, JsonValue]:
        return {
            "artifact_id": self.id,
            "name": self.name,
            "version": self.version,
            "media_type": self.media_type,
            "size": self.size,
            "sha256": self.sha256,
        }


class Task(Record):
    evaluation_id: str | None = None
    case_id: str | None = None
    parent_run_id: str | None = None
    parent_step_id: str | None = None
    workspace_id: str = DEFAULT_WORKSPACE
    input_artifact_ids: tuple[str, ...] = ()
    agent: str = Field(min_length=1)
    input: str = Field(min_length=1)
    session_id: str | None = None
    status: TaskStatus = TaskStatus.CREATED
    latest_run_id: str | None = None


class Run(Record):
    parent_run_id: str | None = None
    parent_step_id: str | None = None
    root_run_id: str | None = None
    workspace_id: str = DEFAULT_WORKSPACE
    memory_snapshot: tuple[MemoryItem, ...] = ()
    artifact_ids: tuple[str, ...] = ()
    task_id: str
    run_no: int
    source_run_id: str | None = None
    config_snapshot: dict[str, JsonValue]
    history_run_ids: tuple[str, ...] = ()
    status: RunStatus = RunStatus.QUEUED
    invocation_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    waiting_reason: WaitingReason | None = None
    waiting_payload: dict[str, JsonValue] = Field(default_factory=dict)
    decisions: dict[str, bool] = Field(default_factory=dict)
    output: str | None = None
    error: str | None = None
    usage: TokenUsage | None = None

    @property
    def thread_id(self) -> str:
        return self.id


class Step(Record):
    run_id: str
    sequence: int
    name: str
    type: StepType
    depends_on: list[str]
    input: JsonValue
    operation_id: str | None = None
    status: StepStatus = StepStatus.PENDING
    output: JsonValue = None
    finished_at: datetime | None = None


class Attempt(Record):
    step_id: str
    invocation_id: str
    attempt_no: int
    reason: AttemptReason
    status: AttemptStatus = AttemptStatus.RUNNING
    lg_task_id: str
    lg_node_attempt: int
    lg_checkpoint_id: str
    finished_at: datetime | None = None
    error: str | None = None
    usage: TokenUsage | None = None

    @property
    def duration_ms(self) -> float | None:
        if self.finished_at:
            return (self.finished_at - self.created_at).total_seconds() * 1000
        return None


class AgentEvent(Record):
    sequence: int
    event_type: str
    workspace_id: str = DEFAULT_WORKSPACE
    task_id: str | None = None
    session_id: str | None = None
    run_id: str | None = None
    invocation_id: str | None = None
    step_id: str | None = None
    attempt_id: str | None = None
    payload: dict[str, JsonValue] = Field(default_factory=dict)
