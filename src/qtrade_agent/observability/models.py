from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from qtrade_agent.domain.models import (
    AttemptReason,
    AttemptStatus,
    RunStatus,
    StepStatus,
    StepType,
    TokenUsage,
    WaitingReason,
)


class ModelPrice(BaseModel):
    """USD per million tokens, separately for inputs and outputs."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    input_per_million: Decimal = Field(ge=0)
    output_per_million: Decimal = Field(ge=0)

    def estimate(self, inputs: int, outputs: int) -> Decimal:
        return (inputs * self.input_per_million + outputs * self.output_per_million) / 1_000_000


class Totals(BaseModel):
    calls: int
    missing_usage: int
    input_tokens: int
    output_tokens: int
    known_cost_usd: Decimal
    estimated_cost_usd: Decimal | None


class ModelUsage(Totals):
    provider: str
    model: str
    price: ModelPrice | None


class UsageReport(Totals):
    models: list[ModelUsage]


class Span(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    created_at: datetime
    finished_at: datetime | None

    @computed_field
    @property
    def duration_ms(self) -> float | None:
        if self.finished_at is not None:
            return (self.finished_at - self.created_at).total_seconds() * 1000
        return None


class AttemptSpan(Span):
    has_recording: bool = False
    attempt_no: int
    invocation_id: str
    status: AttemptStatus
    reason: AttemptReason
    usage: TokenUsage | None
    lg_task_id: str
    lg_checkpoint_id: str
    lg_node_attempt: int


class StepSpan(Span):
    sequence: int
    type: StepType
    name: str
    status: StepStatus
    depends_on: list[str]
    attempts: list[AttemptSpan] = Field(default_factory=list)


class RunSpan(Span):
    task_id: str
    parent_run_id: str | None
    parent_step_id: str | None
    root_run_id: str | None
    workspace_id: str
    run_no: int
    status: RunStatus
    invocation_id: str | None
    started_at: datetime | None
    waiting_reason: WaitingReason | None
    usage: TokenUsage | None


class Trace(RunSpan):
    agent: str
    steps: list[StepSpan]
    children: list["Trace"]


class Metrics(BaseModel):
    runs: dict[RunStatus, int]
    waiting: dict[WaitingReason, int]
    attempts: dict[AttemptStatus, int]
    active_drivers: int
    mean_duration_ms: float | None


class Bucket(BaseModel):
    start: datetime
    total: int = 0
    completed: int = 0
    succeeded: int = 0
    tokens: int = 0
    cost: Decimal | None = Decimal(0)


class Overview(BaseModel):
    current: list[Bucket]
    previous: list[Bucket]
    agents: dict[str, int]
