"""Explicit, scoped memories with deterministic lexical retrieval and expiration."""

import re
from datetime import timedelta
from typing import TYPE_CHECKING

from qtrade_agent.domain.models import MemoryItem, now
from qtrade_agent.persistence.sqlite import Repository
from qtrade_agent.session.manager import scope

if TYPE_CHECKING:
    from qtrade_agent.kernel.lifecycle.manager import Lifecycle


def _terms(text: str) -> set[str]:
    terms = set()
    for word in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.casefold()):
        terms.add(word)
        if word[0] >= "\u3400":
            terms.update(word[i : i + 2] for i in range(len(word) - 1))
    return terms


def recall(
    repo: Repository,
    workspace_id: str,
    agent: str,
    session_id: str | None,
    query: str,
    limit: int,
    *,
    include_pinned: bool = True,
) -> list[MemoryItem]:
    if limit <= 0:
        return []
    current = now()
    query = query.strip().casefold()
    terms = _terms(query)
    ranked = []
    visible = {}
    for item in repo.memories(workspace_id, agent, session_id):
        if item.expires_at and item.expires_at <= current:
            continue
        # A session-specific setting overrides the workspace default of the same key.
        if item.session_id is not None or item.key not in visible:
            visible[item.key] = item
    for item in visible.values():
        text = " ".join((item.key, item.value, *item.tags)).casefold()
        score = len(terms & _terms(text)) + 4 * int(query in text)
        if query and not score and not (include_pinned and item.pinned):
            continue
        rank = (item.pinned, score, item.session_id is not None, item.updated_at, item.id)
        ranked.append((rank, item))
    return [item for _, item in sorted(ranked, reverse=True)[:limit]]


class Memory:
    def __init__(self, lifecycle: "Lifecycle"):
        self.lifecycle = lifecycle
        self.repo = lifecycle.repo

    async def put(
        self,
        agent: str,
        key: str,
        value: str,
        *,
        workspace_id: str | None = None,
        session_id: str | None = None,
        tags: tuple[str, ...] = (),
        pinned: bool = False,
        ttl_seconds: float | None = None,
    ) -> MemoryItem:
        if ttl_seconds is not None and ttl_seconds <= 0:
            raise ValueError("TTL must be positive")
        workspace_id = scope(self.repo, workspace_id, session_id, writable=True)
        item = MemoryItem(
            workspace_id=workspace_id,
            agent=agent,
            key=key.strip(),
            value=value.strip(),
            tags=tags,
            pinned=pinned,
            session_id=session_id,
            expires_at=now() + timedelta(seconds=ttl_seconds) if ttl_seconds else None,
        )
        with self.lifecycle.atomic():
            for previous in self.repo.memories(workspace_id, agent, session_id):
                if previous.session_id == session_id and previous.key == item.key:
                    item = item.model_copy(
                        update={
                            "id": previous.id,
                            "created_at": previous.created_at,
                            "revision": previous.revision + 1,
                        }
                    )
                    break
            self.repo.save(item)
            self.repo.append_event(
                event_type="memory.saved",
                workspace_id=workspace_id,
                session_id=session_id,
                payload={"agent": agent, "memory_id": item.id, "revision": item.revision},
            )
        return item

    async def search(
        self,
        agent: str,
        query: str = "",
        *,
        workspace_id: str | None = None,
        session_id: str | None = None,
        limit: int = 20,
    ) -> list[MemoryItem]:
        workspace_id = scope(self.repo, workspace_id, session_id)
        return recall(
            self.repo, workspace_id, agent, session_id, query, limit, include_pinned=False
        )

    async def forget(
        self,
        agent: str,
        key: str,
        *,
        workspace_id: str | None = None,
        session_id: str | None = None,
    ) -> bool:
        workspace_id = scope(self.repo, workspace_id, session_id)
        with self.lifecycle.atomic():
            for item in self.repo.memories(workspace_id, agent, session_id):
                if item.session_id == session_id and item.key == key.strip():
                    self.repo.remove_memory(item.id)
                    self.repo.append_event(
                        event_type="memory.forgotten",
                        workspace_id=workspace_id,
                        session_id=session_id,
                        payload={"agent": agent, "memory_id": item.id},
                    )
                    return True
        return False
