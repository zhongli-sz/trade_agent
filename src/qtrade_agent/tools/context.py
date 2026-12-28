"""Per-call identity and explicit, read-only artifact attachments for trusted local tools."""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field

from qtrade_agent.domain.models import Artifact


@dataclass(frozen=True)
class ToolContext:
    workspace_id: str
    session_id: str | None
    task_id: str
    run_id: str
    step_id: str
    inputs: tuple[Artifact, ...]
    _read: Callable[[Artifact], bytes] = field(repr=False)
    approved_version: str | None = None

    def read_artifact(self, artifact_id: str) -> bytes:
        for item in self.inputs:
            if item.id == artifact_id and item.workspace_id == self.workspace_id:
                return self._read(item)
        raise PermissionError("Artifact is not attached to this task")


_current: ContextVar[ToolContext] = ContextVar("qtrade_tool_context")


def current_tool_context() -> ToolContext:
    return _current.get()
