from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from qtrade_agent.domain.models import Record, ToolFixture

Label = Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
Text = Annotated[str, Field(min_length=1, max_length=16384, pattern=r"\S")]


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Expectations(Spec):
    exact: Text | None = None
    contains: tuple[Text, ...] = ()
    excludes: tuple[Text, ...] = ()
    required_tools: tuple[Label, ...] = ()
    forbidden_tools: tuple[Label, ...] = ()
    max_tokens: int | None = Field(default=None, ge=0, strict=True)
    max_duration_ms: int | None = Field(default=None, gt=0, strict=True)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not self.model_dump(exclude_defaults=True):
            raise ValueError("At least one expectation is required")
        if set(self.contains) & set(self.excludes) or set(self.required_tools) & set(
            self.forbidden_tools
        ):
            raise ValueError("Conflicting expectations")
        return self


class EvalCase(Spec):
    source_run_id: Label | None = Field(default=None, exclude_if=lambda v: v is None)
    source_agent: Label | None = Field(default=None, exclude_if=lambda v: v is None)
    source_version: str | None = Field(default=None, exclude_if=lambda v: v is None)
    read_fixtures: tuple[ToolFixture, ...] | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    id: Label
    input: Text
    expect: Expectations
    tags: tuple[Label, ...] = ()

    @model_validator(mode="after")
    def require_isolation(self):
        if self.source_run_id and self.read_fixtures is None:
            raise ValueError("Trace cases must use recorded tools")
        return self


class DatasetSpec(Spec):
    name: Label
    description: str = Field(default="", max_length=1000)
    cases: tuple[EvalCase, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_cases(self) -> Self:
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("Duplicate case ID")
        return self


class Dataset(Record):
    workspace_id: str
    version: int
    spec: DatasetSpec


class CaseResult(Spec):
    case_id: str
    run_id: str
    status: Literal["passed", "failed", "error"]
    checks: dict[str, bool]
    output: str | None
    error: str | None
    tools: tuple[str, ...]
    duration_ms: float
    tokens: int | None
    cost_usd: Decimal | None


class EvaluationInfo(Record):
    workspace_id: str
    dataset_id: str
    dataset_name: str
    dataset_version: int
    agent: str
    agent_version: str
    baseline_id: str | None = None
    min_pass_rate: float = Field(default=1, ge=0, le=1, strict=True)
    status: Literal["running", "completed", "cancelled", "interrupted", "error"] = "running"
    total: int
    active_run_id: str | None = None
    finished_at: datetime | None = None
    error: str | None = None


class Evaluation(EvaluationInfo):
    results: tuple[CaseResult, ...] = ()


class Count(Spec):
    passed: int
    total: int


class Comparison(Spec):
    baseline_id: str
    regressions: list[str]
    improvements: list[str]
    pass_rate_delta: float
    token_delta: int | None
    cost_delta_usd: Decimal | None
    p95_delta_ms: float


class Summary(Spec):
    passed: int
    failed: int
    errors: int
    pass_rate: float | None
    p95_ms: float | None
    tokens: int | None
    cost_usd: Decimal | None
    tags: dict[str, Count]
    failures: dict[str, int]
    comparison: Comparison | None
    gate_passed: bool | None


class ReportInfo(Spec):
    evaluation: EvaluationInfo
    summary: Summary


class Report(Spec):
    evaluation: Evaluation
    summary: Summary
