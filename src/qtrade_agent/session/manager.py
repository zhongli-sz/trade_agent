"""Sessions own tasks, with the message log projected from durable task and run records."""

from __future__ import annotations

from typing import TYPE_CHECKING

from qtrade_agent.domain.models import (
    DEFAULT_WORKSPACE,
    Message,
    Run,
    RunStatus,
    Session,
    Workspace,
)
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.persistence.sqlite import Repository

if TYPE_CHECKING:
    from qtrade_agent.kernel.lifecycle.manager import Lifecycle


def scope(
    repo: Repository, workspace_id: str | None, session_id: str | None, *, writable: bool = False
) -> str:
    if session_id is not None:
        session = repo.get(Session, session_id)
        if workspace_id is not None and workspace_id != session.workspace_id:
            raise PermissionError("Session belongs to a different workspace")
        if writable and session.archived:
            raise LifecycleError("Session is archived")
        workspace_id = session.workspace_id
    return repo.get(Workspace, DEFAULT_WORKSPACE if workspace_id is None else workspace_id).id


def ensure_session(repo: Repository, workspace_id: str | None, session_id: str | None) -> str:
    """Accept legacy session IDs without letting them move between workspaces."""
    if session_id is not None:
        if not session_id.strip():
            raise ValueError("Empty session ID")
        try:
            repo.get(Session, session_id)
        except KeyError:
            workspace_id = scope(repo, workspace_id, None)
            session = Session(id=session_id, title=session_id[:200], workspace_id=workspace_id)
            repo.save(session)
            repo.append_event(
                event_type="session.created", workspace_id=workspace_id, session_id=session.id
            )
    return scope(repo, workspace_id, session_id, writable=True)


class Sessions:
    def __init__(self, lifecycle: Lifecycle):
        self.lifecycle = lifecycle
        self.repo = lifecycle.repo

    async def create(
        self, title: str = "New session", *, workspace_id: str = DEFAULT_WORKSPACE
    ) -> Session:
        session = Session(title=title.strip(), workspace_id=scope(self.repo, workspace_id, None))
        with self.lifecycle.atomic():
            self.repo.save(session)
            self.repo.append_event(
                event_type="session.created", workspace_id=workspace_id, session_id=session.id
            )
        return session

    async def get(self, session_id: str) -> Session:
        return self.repo.get(Session, session_id)

    async def list(
        self, workspace_id: str = DEFAULT_WORKSPACE, *, include_archived: bool = False
    ) -> list[Session]:
        workspace_id = scope(self.repo, workspace_id, None)
        return [
            s for s in self.repo.list(Session, workspace_id) if include_archived or not s.archived
        ]

    def _change(self, session_id: str, event: str, **changes) -> Session:
        with self.lifecycle.atomic():
            current = self.repo.get(Session, session_id)
            session = Session.model_validate({**current.model_dump(), **changes})
            if current != session:
                self.repo.save(session)
                self.repo.append_event(
                    event_type=event, workspace_id=session.workspace_id, session_id=session_id
                )
        return session

    async def rename(self, session_id: str, title: str) -> Session:
        return self._change(session_id, "session.renamed", title=title.strip())

    async def archive(self, session_id: str) -> Session:
        return self._change(session_id, "session.archived", archived=True)

    async def restore(self, session_id: str) -> Session:
        return self._change(session_id, "session.restored", archived=False)

    async def messages(self, session_id: str, *, agent: str | None = None) -> list[Message]:
        session = await self.get(session_id)
        messages = []
        for task in self.repo.tasks(workspace_id=session.workspace_id, session_id=session_id):
            if agent is not None and agent != task.agent:
                continue
            fields = {"session_id": session_id, "task_id": task.id, "agent": task.agent}
            messages.append(
                Message(
                    **fields,
                    id=task.id,
                    role="user",
                    content=task.input,
                    created_at=task.created_at,
                )
            )
            for run in self.repo.list(Run, task.id):
                if run.status == RunStatus.SUCCEEDED:
                    messages.append(
                        Message(
                            **fields,
                            id=run.id,
                            run_id=run.id,
                            role="assistant",
                            content=run.output,
                            created_at=run.finished_at,
                        )
                    )
        return sorted(messages, key=lambda m: m.created_at)
