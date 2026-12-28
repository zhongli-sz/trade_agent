"""Provider-neutral decision boundary for text and function calls."""

from dataclasses import dataclass
from typing import Literal, Protocol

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
    base_url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    api_key_env: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
        exclude_if=lambda value: value is None,
    )
    reasoning_effort: ReasoningEffort | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int = Field(default=1024, gt=0)

    @model_validator(mode="before")
    @classmethod
    def default_codex_model(cls, data):
        if isinstance(data, dict) and data.get("provider", "codex") == "codex":
            data = {"name": "default", **data}
            if data.get("reasoning_effort") is None:
                data["reasoning_effort"] = DEFAULT_CODEX_REASONING_EFFORT
        return data

    @model_validator(mode="after")
    def validate_endpoint(self):
        if self.base_url is not None and not self.base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return self


@dataclass(frozen=True)
class ModelRequest:
    model: ModelSpec
    messages: list[dict]
    tools: list[dict]


class ModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Decision
    usage: TokenUsage | None = None


class ModelProvider(Protocol):
    async def generate(self, request: ModelRequest) -> ModelResponse: ...
