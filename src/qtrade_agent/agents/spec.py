from pathlib import Path
from typing import Annotated, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from qtrade_agent.domain.models import Acceptance
from qtrade_agent.governance.policy import Permissions
from qtrade_agent.models.base import ModelSpec


class _RoleLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise ValueError("Duplicate key in role YAML")
        return mapping


class ContextSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    max_tokens: int = Field(default=16384, gt=0)
    memory_items: int = Field(default=0, ge=0, le=100)
    history_turns: int = Field(default=0, ge=0, le=100)
    tool_rounds: int = Field(default=8, ge=1)


class AgentSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    description: str = ""
    instructions: str = Field(min_length=1)
    model: ModelSpec = Field(default_factory=ModelSpec)
    tools: tuple[Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")], ...] = ()
    skills: tuple[Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")], ...] = ()
    subagents: tuple[Annotated[str, Field(min_length=1)], ...] = ()
    acceptance: Acceptance | None = None
    permissions: Permissions = Field(default_factory=Permissions)
    context: ContextSpec = Field(default_factory=ContextSpec)

    @model_validator(mode="after")
    def check_configuration(self) -> Self:
        if self.context.max_tokens <= self.model.max_output_tokens:
            raise ValueError("Context window must leave room for model input")
        if len(set(self.tools)) != len(self.tools):
            raise ValueError("Duplicate tool name")
        if len(set(self.skills)) != len(self.skills):
            raise ValueError("Duplicate skill name")
        if len(set(self.subagents)) != len(self.subagents):
            raise ValueError("Duplicate subagent name")
        if self.subagents and "delegate" in self.tools:
            raise ValueError("delegate is reserved for supervisor agents")
        return self

    @classmethod
    def load(cls, path: str | Path) -> Self:
        """Resolve the instruction file relative to its role, never the process cwd."""
        path = Path(path).resolve(strict=True)
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_RoleLoader)
        if not isinstance(data, dict) or not isinstance(data.get("instructions"), str):
            raise TypeError("Expected an agent mapping with an instructions path")
        relative = Path(data["instructions"])
        source = (path.parent / relative).resolve()
        if (
            relative.is_absolute()
            or not source.is_relative_to(path.parent)
            or source.suffix != ".md"
        ):
            raise ValueError("Instructions must be a Markdown file inside the agent directory")
        data["instructions"] = source.read_text(encoding="utf-8")
        return cls.model_validate(data)
