import asyncio
from collections.abc import AsyncIterator

from qtrade_agent.domain.models import AgentEvent, Run
from qtrade_agent.persistence.sqlite import Repository


class EventBus:
    """Durable cursor per subscriber. Slow subscribers never block graph nodes."""

    def __init__(self, repo: Repository):
        self.repo = repo
        self._signal = asyncio.Event()

    def notify(self):
        self._signal.set()
        self._signal = asyncio.Event()

    def history(
        self,
        run_id: str | None = None,
        *,
        after: int = 0,
        workspace_id: str | None = None,
        session_id: str | None = None,
        tree: bool = False,
        limit: int = -1,
    ) -> list[AgentEvent]:
        return self.repo.events(
            run_id, after, workspace_id=workspace_id, session_id=session_id, tree=tree, limit=limit
        )

    async def stream(
        self, run_id: str, *, after: int = 0, tree: bool = False
    ) -> AsyncIterator[AgentEvent]:
        """Replay from an exclusive global cursor, then follow until pause or completion."""
        while True:
            signal = self._signal
            batch = self.history(run_id, after=after, tree=tree, limit=256)
            run = self.repo.get(Run, run_id)
            for event in batch:
                after = event.sequence
                yield event
            if len(batch) == 256:
                continue
            if run.finished_at or run.waiting_reason:
                return
            await signal.wait()
