from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from qtrade_agent.tools.registry import Tool


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    tool: str = Field(min_length=1)
    call_id: str | None = Field(default=None, min_length=1)
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actions: list[Action] = Field(default_factory=list)
    answer: str | None = None

    @model_validator(mode="after")
    def check_choice(self):
        if bool(self.actions) == (self.answer is not None) or (
            self.answer is not None and not self.answer.strip()
        ):
            raise ValueError("Provide either actions or a non-empty final answer")
        return self


@dataclass(frozen=True)
class Agent:
    decide: Callable[[str, list[dict]], Awaitable[Decision]]
    tools: Mapping[str, Tool]
    version: str = "1"

    def __post_init__(self):
        object.__setattr__(self, "tools", MappingProxyType(dict(self.tools)))

    def snapshot(self) -> dict:
        return {
            "version": self.version,
            "tools": {
                name: {
                    "write": t.write,
                    "approval": t.gated,
                    **(
                        {"source": t.source, "parameters": t.parameters()}
                        if t.source != "local"
                        else {}
                    ),
                }
                for name, t in self.tools.items()
            },
        }


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    max_attempts: int = Field(default=3, ge=1)
    max_rounds: int = Field(default=12, ge=1)
    timeout_seconds: float = Field(default=60, gt=0)
    retry_delay: float = Field(default=0.1, ge=0)
