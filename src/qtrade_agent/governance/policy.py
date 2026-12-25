"""Immutable restrictions. A descendant cannot loosen an ancestor's decisions."""

from pydantic import BaseModel, ConfigDict, Field


class Permissions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)
    deny_tools: tuple[str, ...] = ()
    deny_agents: tuple[str, ...] = ()
    require_approval: tuple[str, ...] = ()
    allow_writes: bool = True


class Governance(Permissions):
    max_depth: int = Field(default=3, ge=0, le=32)
    max_children: int = Field(default=16, ge=0)
    max_parallel: int = Field(default=4, ge=1)
    max_tool_calls: int | None = Field(default=None, ge=0)


class PolicyViolation(PermissionError):
    """Action blocked before dispatch."""
