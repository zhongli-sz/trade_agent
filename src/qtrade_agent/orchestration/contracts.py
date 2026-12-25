"""Structured supervisor-to-worker requests and the reverse result channel."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from qtrade_agent.domain.models import Record
from qtrade_agent.tools.registry import Tool


class Delegation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    agent: str = Field(min_length=1)
    task: str = Field(min_length=1)
    artifact_ids: list[str] = Field(default_factory=list)


class AgentMessage(Record):
    sender: str
    recipient: str
    kind: Literal["request", "result"]
    parent_run_id: str
    child_run_id: str
    step_id: str
    content: str
    artifact_ids: tuple[str, ...] = ()
    status: str | None = None


async def _outside_graph(arguments, operation_id):
    raise RuntimeError("Delegation requires a supervised graph")


def delegation_tool(names: tuple[str, ...]) -> Tool:
    if len(set(names)) != len(names) or any(not name.strip() for name in names):
        raise ValueError("Expected unique, non-empty subagent names")
    return Tool(
        _outside_graph,
        source="orchestration",
        args_schema=Delegation,
        description="委派独立子任务。仅传入必要的任务描述和附件 ID。同轮可并行委派，不与普通工具混用。可选角色："
        + ", ".join(names),
    )
