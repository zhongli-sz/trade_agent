import sqlite3
from datetime import timedelta

import pytest
from pydantic import BaseModel

from qtrade_agent import (
    Action,
    AgentRuntime,
    AgentSpec,
    Decision,
    LifecycleError,
    ModelResponse,
    RunStatus,
    Tool,
    build_agent,
)


class Script:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.prompts = []

    async def generate(self, request):
        self.prompts.append(request.messages)
        return ModelResponse(decision=next(self.steps, Decision(answer="done")))


class Empty(BaseModel):
    pass


async def read(args, operation_id):
    return "ok"


def open_runtime(root, script, *, memory_items=4, max_tokens=8192):
    spec = AgentSpec(
        name="demo",
        version="1",
        instructions="role",
        model={"provider": "mock", "name": "demo", "max_output_tokens": 128},
        tools=("read",),
        context={"history_turns": 2, "memory_items": memory_items, "max_tokens": max_tokens},
    )
    agent = build_agent(
        spec,
        providers={"mock": script},
        tools={"read": Tool(read, requires_approval=True, description="read", args_schema=Empty)},
    )
    return AgentRuntime.open(root, {"demo": agent, "another": agent})


async def ask(rt, session_id, question="question"):
    task = await rt.tasks.create("demo", question, session_id=session_id)
    run = await rt.runs.start(task.id)
    return await rt.runs.wait(run.id)


async def test_session_management(tmp_path):
    async with open_runtime(tmp_path, Script()) as rt:
        space = await rt.workspaces.create("research")
        session = await rt.sessions.create("first", workspace_id=space.id)
        assert not await rt.sessions.list()
        done = await ask(rt, session.id)
        assert done.workspace_id == space.id
        task = await rt.tasks.get(done.task_id)
        assert await rt.tasks.list(workspace_id=space.id, session_id=session.id) == [task]
        assert not await rt.tasks.list(workspace_id="default")
        with pytest.raises(PermissionError):
            await rt.tasks.create("demo", "bad", session.id, workspace_id="default")
        await rt.sessions.rename(session.id, "renamed")
        await rt.sessions.archive(session.id)
        assert not await rt.sessions.list(space.id)
        assert (await rt.sessions.list(space.id, include_archived=True))[0].title == "renamed"
        with pytest.raises(LifecycleError):
            await ask(rt, session.id)
        with pytest.raises(LifecycleError):
            await rt.tasks.rerun(task.id)
        assert all(e.workspace_id == space.id for e in rt.events.history(done.id))
    async with open_runtime(tmp_path, Script()) as rt:
        await rt.sessions.restore(session.id)
        new = await rt.tasks.rerun(task.id)
        await rt.runs.wait(new.id)
        messages = await rt.sessions.messages(session.id)
        assert [m.role for m in messages] == ["user", "assistant", "assistant"]
        assert [m.run_id for m in messages] == [None, done.id, new.id]
        assert not await rt.sessions.messages(session.id, agent="another")


async def test_legacy_session_backfill(tmp_path):
    async with open_runtime(tmp_path, Script()) as rt:
        prior = await ask(rt, "legacy", "old")
    # Simulate the v0.3 schema and JSON without new fields.
    with sqlite3.connect(tmp_path / "lifecycle.sqlite") as db:
        db.execute("DROP TABLE sessions")
        db.execute("DROP TABLE workspaces")
        db.execute(
            "UPDATE tasks SET body=json_remove(body,'$.workspace_id','$.input_artifact_ids')"
        )
        db.execute(
            "UPDATE runs SET body=json_remove(body,'$.workspace_id','$.memory_snapshot','$.artifact_ids')"
        )
    db.close()
    async with open_runtime(tmp_path, Script()) as rt:
        assert (await rt.sessions.get("legacy")).workspace_id == "default"
        assert (await ask(rt, "legacy")).history_run_ids == (prior.id,)
        assert len(await rt.sessions.messages("legacy")) == 4


async def test_memory_isolation_search_expiry_and_revisions(tmp_path, monkeypatch):
    async with open_runtime(tmp_path, Script()) as rt:
        other = await rt.workspaces.create("another project")
        first = await rt.sessions.create()
        second = await rt.sessions.create()
        old = await rt.memory.put("demo", "format", "old", pinned=True)
        shared = await rt.memory.put("demo", "format", "markdown", pinned=True)
        assert old.id == shared.id and shared.revision == 2
        private = await rt.memory.put(
            "demo", "notes", "低波动样本", session_id=first.id, tags=("factor",)
        )
        await rt.memory.put("another", "note", "other agent", pinned=True)
        await rt.memory.put("demo", "note", "other workspace", workspace_id=other.id, pinned=True)
        assert await rt.memory.search("demo", "FACTOR", session_id=first.id) == [private]
        assert await rt.memory.search("demo", session_id=second.id) == [shared]
        with pytest.raises(PermissionError):
            await rt.memory.search("demo", workspace_id=other.id, session_id=first.id)
        result = await ask(rt, first.id, "分析低波动")
        assert result.memory_snapshot == (shared, private)
        assert (await ask(rt, second.id, "分析低波动")).memory_snapshot == (shared,)
        assert (await ask(rt, None, "分析低波动")).memory_snapshot == (shared,)
        assert await rt.memory.forget("demo", "format")
        assert not await rt.memory.forget("demo", "format")
        expires = await rt.memory.put("demo", "temp", "test", ttl_seconds=1, pinned=True)
        monkeypatch.setattr(
            "qtrade_agent.memory.manager.now", lambda: expires.expires_at + timedelta(seconds=1)
        )
        assert not await rt.memory.search("demo")
        assert not (await ask(rt, None)).memory_snapshot


async def test_frozen_recall_across_approval_and_reopen(tmp_path):
    script = Script(Decision(actions=[Action(tool="read")]))
    async with open_runtime(tmp_path, script) as rt:
        initial = await rt.memory.put("demo", "format", "INITIAL_VALUE", pinned=True)
        paused = await ask(rt, "one")
        assert paused.status == RunStatus.WAITING and paused.memory_snapshot == (initial,)
        await rt.memory.put("demo", "format", "REPLACEMENT", pinned=True)
    restarted = Script()
    async with open_runtime(tmp_path, restarted) as rt:
        await rt.runs.resume(
            paused.id, interrupt_id=paused.waiting_payload["interrupt_id"], approved=True
        )
        done = await rt.runs.wait(paused.id)
        assert done.status == RunStatus.SUCCEEDED
        assert "INITIAL_VALUE" in restarted.prompts[0][1]["content"]
        assert "REPLACEMENT" not in str(restarted.prompts[0])
        assert "INITIAL_VALUE" not in str(rt.events.history())
        new = await rt.tasks.rerun(paused.task_id)
        assert (await rt.runs.wait(new.id)).memory_snapshot[0].revision == 2


@pytest.mark.parametrize("limit", [0, 3])
async def test_opt_in_and_memory_budget(tmp_path, limit):
    provider = Script()
    async with open_runtime(tmp_path, provider, memory_items=limit, max_tokens=1200) as rt:
        await rt.memory.put("demo", "note", "short-value", pinned=True)
        await rt.memory.put("demo", "long", "z" * 5000, pinned=True)
        result = await ask(rt, None)
        assert result.output == "done"
        assert ("short-value" in str(provider.prompts)) == bool(limit)
        assert "short-value" not in provider.prompts[0][0]["content"]
        assert "zzzzzzzz" not in str(provider.prompts)
        stats = next(
            e.payload for e in rt.events.history(result.id) if e.event_type == "context.built"
        )
        assert stats["dropped_memories"] == int(bool(limit))


async def test_session_override_and_event_scope(tmp_path):
    async with open_runtime(tmp_path, Script()) as rt:
        session = await rt.sessions.create()
        base = await rt.memory.put("demo", "format", "txt", pinned=True)
        override = await rt.memory.put("demo", "format", "md", session_id=session.id, pinned=True)
        run = await ask(rt, session.id)
        assert run.memory_snapshot == (override,)
        assert await rt.memory.search("demo") == [base]
        assert await rt.memory.forget("demo", "format", session_id=session.id)
        assert await rt.memory.search("demo", session_id=session.id) == [base]
        events = rt.events.history(session_id=session.id)
        assert all(e.session_id == session.id for e in events)
        assert events[-1].event_type == "memory.forgotten"
        assert not rt.events.history(workspace_id="other")
