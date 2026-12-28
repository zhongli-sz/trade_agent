import os
from pathlib import Path

import pytest
from pydantic import BaseModel

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    Decision,
    LifecycleError,
    ModelResponse,
    RunStatus,
    SkillRegistry,
    StepType,
    Tool,
    ToolRegistry,
    build_agent,
)
from qtrade_agent.tools.executor import execute


class Args(BaseModel):
    n: int


async def local(args, op):
    return args["n"]


def test_registration_and_immutable_role_binding():
    tools = ToolRegistry()
    tools.tool("local", description="number", args_schema=Args)(local)
    bound = tools.bind(("local",))
    with pytest.raises(ValueError, match="Duplicate"):
        tools.register_many({"other": Tool(local), "local": Tool(local)})
    assert "other" not in tools
    with pytest.raises(ValueError, match="Invalid tool name"):
        tools.register("invalid.name", Tool(local))
    original = tools.unregister("local")
    assert bound["local"] is original and not tools
    with pytest.raises(TypeError):
        bound["local"] = Tool(local)


def make_skill(root: Path):
    folder = root / "one"
    (folder / "references").mkdir(parents=True)
    (folder / "references" / "notes.md").write_text("REFERENCE_MARKER")
    (folder / "SKILL.md").write_text("""---
name: one
description: CATALOG_MARKER
requires:
  tools: [local]
resources: [references/notes.md]
---
BODY_MARKER
""")
    return folder


def spec(**values):
    return AgentSpec(
        name="role",
        version="1",
        model={"provider": "mock", "name": "demo"},
        instructions="test",
        skills=["one"],
        context={"tool_rounds": 1},
        tools=values.get("tools", ["local"]),
    )


class Script:
    def __init__(self, *actions):
        self.requests = []
        self.actions = iter(actions)

    async def generate(self, request):
        self.requests.append(request)
        action = next(self.actions, None)
        return ModelResponse(
            decision=Decision(actions=[action]) if action else Decision(answer="ok")
        )


def make(root, provider):
    return build_agent(
        spec(),
        providers={"mock": provider},
        skills=SkillRegistry.discover(root),
        tools={"local": Tool(local, requires_approval=True, description="test", args_schema=Args)},
    )


LOAD = Action(tool="load_skill", arguments={"name": "one"})
READ = Action(tool="read_skill_resource", arguments={"name": "one", "path": "references/notes.md"})
CALL = Action(tool="local", arguments={"n": 2})


async def test_progressive_skill_persisted_across_approval_and_trim(tmp_path):
    root = tmp_path / "skills"
    folder = make_skill(root)
    provider = Script(LOAD, READ, CALL)
    agent = make(root, provider)
    async with AgentRuntime.open(tmp_path, {"role": agent}) as rt:
        task = await rt.tasks.create("role", "use skill")
        run = await rt.runs.start(task.id)
        waiting = await rt.runs.wait(run.id)
        assert waiting.status == RunStatus.WAITING, waiting.error
        first, second, third = provider.requests
        assert "CATALOG_MARKER" in first.messages[0]["content"]
        assert "BODY_MARKER" not in str(first.messages)
        assert "BODY_MARKER" in second.messages[0]["content"]
        assert "REFERENCE_MARKER" not in str(second.messages)
        assert "REFERENCE_MARKER" in third.messages[-1]["content"]
        assert [s.type for s in await rt.steps.list(run.id)].count(StepType.SKILL_LOAD) == 1
        assert sum(e.event_type == "skill.loaded" for e in rt.events.history(run.id)) == 1
        gate = waiting.waiting_payload["interrupt_id"]
        step = (await rt.steps.list(run.id))[-1]
        with pytest.raises(PermissionError):
            await execute(agent.tools, step, None)

    path = folder / "references" / "notes.md"
    path.write_text("modified")
    async with AgentRuntime.open(tmp_path, {"role": make(root, Script())}) as rt:
        with pytest.raises(LifecycleError, match="saved agent"):
            await rt.runs.resume(run.id, interrupt_id=gate, approved=True)
    path.write_text("REFERENCE_MARKER")
    provider = Script()
    async with AgentRuntime.open(tmp_path, {"role": make(root, provider)}) as rt:
        await rt.runs.resume(run.id, interrupt_id=gate, approved=True)
        assert (await rt.runs.wait(run.id)).output == "ok"
        messages = provider.requests[-1].messages
        assert "BODY_MARKER" in messages[0]["content"]
        assert "REFERENCE_MARKER" not in str(messages)
        rerun = await rt.tasks.rerun(task.id)
        await rt.runs.wait(rerun.id)
        assert "BODY_MARKER" not in str(provider.requests[-1].messages)


@pytest.mark.parametrize("action", [READ, Action(tool="load_skill", arguments={"name": "other"})])
async def test_unauthorized_skill_actions(tmp_path, action):
    root = tmp_path / "skills"
    make_skill(root)
    async with AgentRuntime.open(tmp_path, {"role": make(root, Script(action))}) as rt:
        task = await rt.tasks.create("role", "test")
        run = await rt.runs.start(task.id)
        failed = await rt.runs.wait(run.id)
        assert failed.status == RunStatus.FAILED and "PermissionError" in failed.error
        assert len(await rt.steps.list(run.id)) == 1


def test_skill_files_and_dependencies(tmp_path):
    root = tmp_path / "skills"
    folder = make_skill(root)
    skills = SkillRegistry.discover(root)
    assert skills.catalog()[0].name == "one"
    with pytest.raises(ValueError, match="outside role"):
        build_agent(spec(tools=[]), providers={"mock": Script()}, skills=skills)
    skill = skills.bind(("one",), ("local",))["one"]
    with pytest.raises(PermissionError):
        skill.resource("references/not-declared.md")
    (folder / "SKILL.md").write_text("changed")
    with pytest.raises(ValueError, match="changed"):
        skill.instructions()


def test_reference_cannot_follow_symlink_outside_skill(tmp_path):
    folder = make_skill(tmp_path)
    old = folder / "references/notes.md"
    target = tmp_path / "external"
    target.write_text("unrelated")
    old.unlink()
    try:
        old.symlink_to(target)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows symlink privilege required")
        raise
    with pytest.raises(ValueError, match="outside"):
        SkillRegistry.discover(tmp_path)


async def test_callback_uses_same_validation(tmp_path):
    async def plan(question, observations):
        return Decision(actions=[Action(tool="local", arguments={"n": "not an integer"})])

    tools = ToolRegistry({"local": Tool(local, args_schema=Args)})
    async with AgentRuntime.open(tmp_path, {"role": Agent(plan, tools)}) as rt:
        task = await rt.tasks.create("role", "test")
        run = await rt.runs.start(task.id)
        failed = await rt.runs.wait(run.id)
        assert "Invalid arguments" in failed.error
        assert len(await rt.steps.list(run.id)) == 1
