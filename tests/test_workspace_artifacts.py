import asyncio
import os

import pytest
from pydantic import BaseModel

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    ArtifactDraft,
    Decision,
    ModelResponse,
    RunStatus,
    TokenUsage,
    Tool,
    build_agent,
    current_tool_context,
)


async def answer(q, obs):
    return Decision(answer="ok")


def runtime(root):
    return AgentRuntime.open(root, {"test": Agent(answer, {})})


async def test_workspace_files_and_symlinks(tmp_path):
    async with runtime(tmp_path) as rt:
        ws = await rt.workspaces.create("test")
        ws = await rt.workspaces.rename(ws.id, "other")
        assert ws.name == "other" and len(await rt.workspaces.list()) == 2
        assert await rt.workspaces.files(ws.id) == []
        await rt.workspaces.write(ws.id, "a/b.md", "你好")
        with pytest.raises(FileExistsError):
            await rt.workspaces.write(ws.id, "a/b.md", "overwrite")
        assert (await rt.workspaces.read(ws.id, "a/b.md")).decode() == "你好"
        assert await rt.workspaces.files(ws.id) == ["a/b.md"]
        with pytest.raises(FileNotFoundError):
            await rt.workspaces.read("default", "a/b.md")
        for illegal in ("../test", "/test", "a/../../file", "a/./test", "a\\x"):
            with pytest.raises(ValueError):
                await rt.workspaces.write(ws.id, illegal, "bad")
        root = tmp_path / "workspaces" / ws.id / "files"
        external = tmp_path / "private"
        external.write_bytes(b"untouched")
        try:
            (root / "outside").symlink_to(tmp_path, target_is_directory=True)
            (root / "link").symlink_to(external)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                return
            raise
        with pytest.raises(OSError):
            await rt.workspaces.read(ws.id, "link")
        with pytest.raises(OSError):
            await rt.workspaces.write(ws.id, "outside/private", "bad", overwrite=True)
        assert external.read_bytes() == b"untouched"


async def test_versions_checkout_isolation_and_integrity(tmp_path):
    async with runtime(tmp_path) as rt:
        ws = await rt.workspaces.create("test")
        task = await rt.tasks.create("test", "files", workspace_id=ws.id)
        run = await rt.runs.start(task.id)
        await rt.runs.wait(run.id)
        await rt.workspaces.write(ws.id, "reports/a.bin", b"\xff\x00")
        one = await rt.artifacts.publish(run.id, "reports/a.bin")
        await rt.workspaces.write(ws.id, "reports/a.bin", b"changed", overwrite=True)
        second_run = await rt.tasks.rerun(task.id)
        await rt.runs.wait(second_run.id)
        two = await rt.artifacts.publish(second_run.id, "reports/a.bin")
        assert one.version == 1 and two.version == 2
        assert (await rt.runs.get(run.id)).artifact_ids == (one.id,)
        assert await rt.artifacts.list(task_id=task.id, name="a.bin") == [one, two]
        with pytest.raises(PermissionError):
            await rt.tasks.create("test", "bad", input_artifact_ids=(one.id,))
        with pytest.raises(PermissionError):
            await rt.artifacts.read(one.id, workspace_id="default")
    async with runtime(tmp_path) as rt:
        await rt.artifacts.checkout(one.id, "backup.bin")
        assert await rt.workspaces.read(ws.id, "backup.bin") == b"\xff\x00"
        assert await rt.artifacts.read(two.id) == b"changed"
        with rt.repo.transaction():
            rt.repo.db.execute(
                "UPDATE artifact_contents SET content=? WHERE artifact_id=?", (b"bad", one.id)
            )
        with pytest.raises(OSError, match="corrupted"):
            await rt.artifacts.read(one.id)


async def test_parallel_tool_artifacts_and_reuse(tmp_path):
    async def plan(q, obs):
        if obs:
            assert all("artifact_id" in item["result"] for item in obs)
            return Decision(answer="saved")
        return Decision(actions=[Action(tool="generate", arguments={"n": i}) for i in range(2)])

    async def report(args, key):
        context = current_tool_context()
        await asyncio.sleep(0)
        assert current_tool_context() == context
        return ArtifactDraft("report.md", f"PRIVATE_REPORT_BODY{args['n']}")

    async def reuse(q, obs):
        return Decision(answer=obs[0]["result"]) if obs else Decision(actions=[Action(tool="read")])

    async def read(args, key):
        ctx = current_tool_context()
        assert len(ctx.inputs) == 1
        with pytest.raises(PermissionError):
            ctx.read_artifact(unattached)
        return ctx.read_artifact(ctx.inputs[0].id).decode()

    agents = {
        "generate": Agent(plan, {"generate": Tool(report)}),
        "reuse": Agent(reuse, {"read": Tool(read)}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        task = await rt.tasks.create("generate", "generate")
        run = await rt.runs.start(task.id)
        done = await rt.runs.wait(run.id)
        assert done.status == RunStatus.SUCCEEDED, done.error
        first, second = await rt.artifacts.list(run.id)
        assert done.artifact_ids == (first.id, second.id)
        assert [first.version, second.version] == [1, 2]
        assert first.step_id != second.step_id
        steps = await rt.steps.list(run.id)
        assert "PRIVATE_REPORT_BODY" not in str(steps) + str(rt.events.history())
        assert (
            len([e for e in rt.events.history(run.id) if e.event_type == "artifact.created"]) == 2
        )
        unattached = second.id
        new = await rt.tasks.create("reuse", "reuse", input_artifact_ids=(first.id,))
        latest = await rt.runs.start(new.id)
        assert (await rt.runs.wait(latest.id)).output == (
            await rt.artifacts.read(first.id)
        ).decode()
        with pytest.raises(LookupError):
            current_tool_context()


async def test_artifact_event_rolls_back_metadata_and_bytes(tmp_path, monkeypatch):
    async with runtime(tmp_path) as rt:
        task = await rt.tasks.create("test", "test")
        run = await rt.runs.start(task.id)
        await rt.runs.wait(run.id)

        def fail(**kwargs):
            raise RuntimeError("forced event failure")

        monkeypatch.setattr(rt.repo, "append_event", fail)
        with pytest.raises(RuntimeError, match="forced"):
            await rt.artifacts.create(run.id, "x", "body")
        assert not await rt.artifacts.list(run.id)
        assert not (await rt.runs.get(run.id)).artifact_ids
        assert rt.repo.db.execute("SELECT count(*) FROM artifact_contents").fetchone()[0] == 0


async def test_model_receives_references_and_retains_usage(tmp_path):
    requests = []

    class NoArgs(BaseModel):
        pass

    class Provider:
        async def generate(self, request):
            requests.append(request)
            decision = (
                Decision(actions=[Action(tool="make")])
                if len(requests) == 1
                else Decision(answer="finished")
            )
            return ModelResponse(
                decision=decision, usage=TokenUsage(input_tokens=10, output_tokens=5)
            )

    async def generate(args, key):
        return ArtifactDraft("private.txt", "DATA_MUST_STAY_LOCAL")

    spec = AgentSpec(
        name="test",
        version="1",
        instructions="review",
        model={"provider": "offline", "name": "stub"},
        tools=("make",),
    )
    agent = build_agent(
        spec,
        providers={"offline": Provider()},
        tools={"make": Tool(generate, description="make a file", args_schema=NoArgs)},
    )
    async with AgentRuntime.open(tmp_path, {"test": agent}) as rt:
        task = await rt.tasks.create("test", "first")
        run = await rt.runs.start(task.id)
        done = await rt.runs.wait(run.id)
        assert done.usage == TokenUsage(input_tokens=20, output_tokens=10)
        (artifact_id,) = done.artifact_ids
        assert artifact_id in str(requests[1])
        saved = await rt.graph.aget_state({"configurable": {"thread_id": run.id}})
        assert "DATA_MUST_STAY_LOCAL" not in str(saved.values)
        other = await rt.tasks.create("test", "second", input_artifact_ids=(artifact_id,))
        followup = await rt.runs.start(other.id)
        assert (await rt.runs.wait(followup.id)).output == "finished"
        assert artifact_id in str(requests[2])
        assert "DATA_MUST_STAY_LOCAL" not in str(requests)
