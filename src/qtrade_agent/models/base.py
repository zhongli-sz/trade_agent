"""Provider-neutral decision boundary for text and function calls."""

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from qtrade_agent.domain.models import TokenUsage
from qtrade_agent.engine.contracts import Decision

ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
DEFAULT_CODEX_REASONING_EFFORT: ReasoningEffort = "high"


class ModelError(RuntimeError):
    """Permanent provider error with no response body or credentials."""


class ModelSpec(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )
    provider: str = Field(default="codex", min_length=1)
    name: str = Field(min_length=1)
    reasoning_effort: ReasoningEffort | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int = Field(default=1024, gt=0)

    choices: tuple[str, ...] = Field(default=(), max_length=32, exclude_if=lambda v: not v)
    min_confidence: float = Field(default=0.0, ge=0, le=1, exclude_if=lambda v: v == 0)

    @model_validator(mode="after")
    def check_decision_options(self):
        if self.provider != "jev" and (self.choices or self.min_confidence):
            raise ValueError("choices and min_confidence require the jev provider")
        return self

    @model_validator(mode="before")
    @classmethod
    def default_codex_model(cls, data):
        if isinstance(data, dict) and data.get("provider", "codex") == "codex":
            data = {"name": "default", **data}
            if data.get("reasoning_effort") is None:
                data["reasoning_effort"] = DEFAULT_CODEX_REASONING_EFFORT
        return data


@dataclass(frozen=True)
class ModelRequest:
    model: ModelSpec
    messages: list[dict]
    tools: list[dict]
    response_schema: dict | None = None


class ModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Decision
    usage: TokenUsage | None = None


class ModelProvider(Protocol):
    async def generate(self, request: ModelRequest) -> ModelResponse: ...


@runtime_checkable
class LocalDecisions(Protocol):
    """Providers can distinguish deterministic planning from billable model calls."""

    def is_local_decision(self, round_no: int) -> bool: ...
