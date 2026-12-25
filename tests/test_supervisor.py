import asyncio
import json
import sys

import pytest

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    ArtifactDraft,
    Decision,
    Governance,
    LifecycleError,
    ModelResponse,
    Permissions,
    RunStatus,
    StepType,
    Tool,
    WaitingReason,
    build_agent,
    current_tool_context,
)


async def start(rt):
    task = await rt.tasks.create("lead", "private prompt", session_id="private")
    return await rt.runs.start(task.id)


def lead(*targets, permissions=None):
    async def decide(q, obs):
        if not obs:
            return Decision(
                actions=[Action.delegate(name, str(i)) for i, name in enumerate(targets)]
            )
        return Decision(
            answer=",".join(entry["result"]["output"] or entry["result"]["status"] for entry in obs)
        )

    return Agent(
        decide,
        {},
        subagents=tuple(dict.fromkeys(targets)),
        permissions=permissions or Permissions(),
    )


async def use_tool(q, obs):
    if obs:
        return Decision(answer=q)
    return Decision(actions=[Action(tool="inspect")])


async def test_parallel_tree_and_messages(tmp_path):
    barrier = asyncio.Barrier(2)

    async def decide(q, obs):
        await asyncio.wait_for(barrier.wait(), 2)
        return Decision(answer=q)

    agents = {"lead": lead("reader", "reader"), "reader": Agent(decide, {})}
    async with AgentRuntime.open(tmp_path, agents) as rt:
        root = await start(rt)
        done = await rt.runs.wait(root.id)
        assert done.output == "0,1", done.error
        children = await rt.supervisor.children(root.id)
        assert len(children) == 2
        for child in children:
            assert child.parent_run_id == child.root_run_id == root.id
            assert child.thread_id != root.thread_id
            task = await rt.tasks.get(child.task_id)
            assert task.session_id is None and task.workspace_id == root.workspace_id
            assert task.parent_step_id == child.parent_step_id
            step = await rt.steps.get(child.parent_step_id)
            assert step.type == StepType.SUBAGENT
            assert step.output["run_id"] == child.id
            with pytest.raises(LifecycleError):
                await rt.tasks.rerun(child.task_id)
        events = [e.event_type for e in rt.events.history(root.id)]
        assert events.count("delegation.started") == events.count("delegation.completed") == 2
        messages = await rt.supervisor.messages(root.id)
        assert len(messages) == 4
        assert "private" not in str(messages)
        assert {m.recipient for m in messages if m.kind == "result"} == {"lead"}


async def test_parallel_approval_restart_and_join(tmp_path):
    calls = []

    async def inspect(args, key):
        calls.append(current_tool_context().run_id)
        return "ok"

    agents = {
        "lead": lead("reader", "reader", permissions=Permissions(require_approval=("inspect",))),
        "reader": Agent(use_tool, {"inspect": Tool(inspect)}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        root = await start(rt)
        waiting = await rt.runs.wait(root.id)
        assert waiting.waiting_reason == WaitingReason.SUBAGENT, waiting.error
        assert len(waiting.waiting_payload["children"]) == 2
        assert not calls
    async with AgentRuntime.open(tmp_path, agents) as rt:
        first, second = await rt.supervisor.pending(root.id)
        await rt.runs.resume(
            first.id, interrupt_id=first.waiting_payload["interrupt_id"], approved=True
        )
        assert (await rt.runs.wait(root.id)).status == RunStatus.WAITING
        await rt.runs.resume(
            second.id, interrupt_id=second.waiting_payload["interrupt_id"], approved=False
        )
        done, also = await asyncio.gather(rt.runs.wait(root.id), rt.runs.wait(root.id))
        assert done == also
        assert done.status == RunStatus.SUCCEEDED, done.error
        assert sorted(done.output.split(",")) == sorted(
            [(await rt.tasks.get(first.task_id)).input, "failed"]
        )
        assert calls == [first.id]
        assert len(await rt.supervisor.children(root.id)) == 2


async def test_cancel_parallel_children(tmp_path):
    ready = asyncio.Event()
    started = []

    async def worker(q, obs):
        started.append(q)
        if len(started) == 2:
            ready.set()
        await asyncio.sleep(3)
        return Decision(answer="late")

    agents = {"lead": lead("worker", "worker"), "worker": Agent(worker, {})}
    async with AgentRuntime.open(tmp_path, agents) as rt:
        root = await start(rt)
        await asyncio.wait_for(ready.wait(), 2)
        done = await rt.runs.cancel(root.id)
        assert done.status == RunStatus.CANCELLED
        assert all(r.status == RunStatus.CANCELLED for r in await rt.supervisor.children(root.id))


@pytest.mark.parametrize(
    "policy",
    [
        Governance(max_depth=0),
        Governance(max_parallel=1),
        Governance(max_children=1),
        Governance(deny_agents=("reader",)),
        Governance(deny_tools=("delegate",)),
    ],
)
async def test_denied_round_has_no_side_effects(tmp_path, policy):
    agents = {"lead": lead("reader", "reader"), "reader": Agent(use_tool, {})}
    async with AgentRuntime.open(tmp_path, agents, governance=policy) as rt:
        root = await start(rt)
        done = await rt.runs.wait(root.id)
        assert done.status == RunStatus.FAILED
        assert "PolicyViolation" in done.error
        assert not await rt.supervisor.children(root.id)
        assert any(e.event_type == "policy.denied" for e in rt.events.history(root.id))


async def test_budget_across_siblings(tmp_path):
    calls = []

    async def inspect(args, key):
        calls.append(key)
        return "ok"

    agents = {
        "lead": lead("reader", "reader"),
        "reader": Agent(use_tool, {"inspect": Tool(inspect)}),
    }
    async with AgentRuntime.open(tmp_path, agents, governance=Governance(max_tool_calls=1)) as rt:
        done = await rt.runs.wait((await start(rt)).id)
        assert done.output.count("failed") == 1
        assert len(calls) == 1
        (failed,) = [c for c in await rt.supervisor.children(done.id) if c.error]
        assert "budget" in failed.error


async def test_nested_deny_and_recursive_delegation(tmp_path):
    agents = {
        "lead": lead("middle", permissions=Permissions(allow_writes=False)),
        "middle": lead("lead", "worker"),
        "worker": Agent(use_tool, {"inspect": Tool(use_tool, write=True)}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        done = await rt.runs.wait((await start(rt)).id)
        (middle,) = await rt.supervisor.children(done.id)
        assert "Recursive" in middle.error
        assert not await rt.supervisor.children(middle.id)
    agents["middle"] = lead("worker")
    async with AgentRuntime.open(tmp_path, agents) as rt:
        done = await rt.runs.wait((await start(rt)).id)
        middle, worker = rt.supervisor.descendants(done.id)
        assert worker.root_run_id == done.id and worker.parent_run_id == middle.id
        assert "Tool denied" in worker.error
        assert done.output == "failed"


async def test_nested_uncertain_write_and_reconciliation(tmp_path):
    calls = []

    async def inspect(args, key):
        calls.append(key)
        raise TimeoutError("No receipt")

    agents = {
        "lead": lead("middle"),
        "middle": lead("worker"),
        "worker": Agent(use_tool, {"inspect": Tool(inspect, write=True)}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        root = await rt.runs.wait((await start(rt)).id)
        assert root.waiting_reason == WaitingReason.SUBAGENT
        (worker,) = await rt.supervisor.pending(root.id)
        await rt.runs.resume(
            worker.id, interrupt_id=worker.waiting_payload["interrupt_id"], approved=True
        )
        await rt.runs.wait(root.id)
        (worker,) = await rt.supervisor.pending(root.id)
        assert worker.waiting_reason == WaitingReason.RECONCILIATION
        with pytest.raises(LifecycleError, match="external operation"):
            await rt.runs.cancel(root.id)
        assert (await rt.runs.get(root.id)).status == RunStatus.WAITING
        await rt.runs.reconcile(worker.id, operation_id=calls[0], output="ok")
        done = await rt.runs.wait(root.id)
        assert done.output == "0", done.error
        assert len(calls) == 1


async def test_yaml_model_delegates_and_forwards_artifact(tmp_path):
    (tmp_path / "instructions.md").write_text("Lead the team")
    path = tmp_path / "agent.yaml"
    path.write_text("""name: lead
version: "1"
instructions: instructions.md
model: {provider: offline, name: offline}
subagents: [writer, reader]
permissions:
  require_approval: [delegate]
""")
    requests = []

    class Provider:
        async def generate(self, request):
            requests.append(request)
            if len(requests) == 1:
                decision = Decision(actions=[Action.delegate("writer", "prepare")])
            elif len(requests) == 2:
                key = json.loads(request.messages[-1]["content"])["artifacts"][0]["artifact_id"]
                decision = Decision(
                    actions=[Action.delegate("reader", "verify", artifact_ids=(key,))]
                )
            else:
                decision = Decision(answer="done")
            return ModelResponse(decision=decision)

    async def produce(args, op):
        return ArtifactDraft("report.txt", "PRIVATE_DATA")

    seen = []

    async def read(args, op):
        ctx = current_tool_context()
        seen.append(ctx.read_artifact(ctx.inputs[0].id))
        return "received"

    agent = build_agent(AgentSpec.load(path), providers={"offline": Provider()})
    agents = {
        "lead": agent,
        "reader": Agent(use_tool, {"inspect": Tool(read)}),
        "writer": Agent(use_tool, {"inspect": Tool(produce)}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        root = await rt.runs.wait((await start(rt)).id)
        assert root.waiting_reason == WaitingReason.APPROVAL, root.error
        assert not await rt.supervisor.children(root.id)
        # The offline provider learns the ID from the durable delegation result.
        await rt.runs.resume(
            root.id, interrupt_id=root.waiting_payload["interrupt_id"], approved=True
        )
        root = await rt.runs.wait(root.id)
        assert root.waiting_reason == WaitingReason.APPROVAL, root.error
        await rt.runs.resume(
            root.id, interrupt_id=root.waiting_payload["interrupt_id"], approved=True
        )
        done = await rt.runs.wait(root.id)
        assert done.output == "done", done.error
        assert seen == [b"PRIVATE_DATA"]
        assert "PRIVATE_DATA" not in str(requests)
        assert "delegate" in str(requests[0].tools)


async def test_recovery_reuses_existing_child(tmp_path):
    script = """
import asyncio,os,sys
from qtrade_agent import Action, Agent, AgentRuntime,Decision,Tool

async def delegate(q,obs):
    return Decision(actions=[Action.delegate("reader","read")])

async def decide(q,obs):
    return Decision(actions=[Action(tool="inspect")])

async def crash(args,key):
    os._exit(42)

async def main():
    agents={"lead":Agent(delegate,{},subagents=("reader",)),
            "reader":Agent(decide,{"inspect":Tool(crash)})}
    async with AgentRuntime.open(sys.argv[1],agents) as rt:
        task=await rt.tasks.create("lead","start")
        await rt.runs.wait((await rt.runs.start(task.id)).id)

asyncio.run(main())
"""
    proc = await asyncio.create_subprocess_exec(sys.executable, "-c", script, str(tmp_path))
    assert await asyncio.wait_for(proc.wait(), 15) == 42

    async def read(args, key):
        return "ok"

    agents = {"lead": lead("reader"), "reader": Agent(use_tool, {"inspect": Tool(read)})}
    async with AgentRuntime.open(tmp_path, agents) as rt:
        (root,) = [task for task in await rt.tasks.list() if not task.parent_run_id]
        (child,) = await rt.supervisor.children(root.latest_run_id)
        await rt.runs.recover(root.latest_run_id)
        done = await rt.runs.wait(root.latest_run_id)
        assert done.output == "read", done.error
        assert [r.id for r in await rt.supervisor.children(done.id)] == [child.id]
        assert len(await rt.tasks.list()) == 2
        assert len(await rt.attempts.list(child.parent_step_id)) == 2


@pytest.mark.parametrize(
    "action",
    [
        Action.delegate("other", "read"),
        Action.delegate("reader", "read", artifact_ids=("unknown",)),
        Action(tool="inspect"),
    ],
)
async def test_batch_preflight(tmp_path, action):
    async def supervisor(q, obs):
        return Decision(actions=[Action.delegate("reader", "first"), action])

    agents = {
        "lead": Agent(supervisor, {"inspect": Tool(use_tool)}, subagents=("reader",)),
        "reader": Agent(use_tool, {}),
        "other": Agent(use_tool, {}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        done = await rt.runs.wait((await start(rt)).id)
        assert "PolicyViolation" in done.error
        assert len(await rt.tasks.list()) == 1


async def test_child_cannot_resume_under_modified_parent_policy(tmp_path):
    agents = {
        "lead": lead("reader", permissions=Permissions(require_approval=("inspect",))),
        "reader": Agent(use_tool, {"inspect": Tool(use_tool)}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        root = await rt.runs.wait((await start(rt)).id)
        (child,) = await rt.supervisor.pending(root.id)
    agents["lead"] = lead("reader")
    async with AgentRuntime.open(tmp_path, agents) as rt:
        with pytest.raises(LifecycleError, match="Restore"):
            await rt.runs.resume(
                child.id, interrupt_id=child.waiting_payload["interrupt_id"], approved=True
            )
        await rt.runs.cancel(root.id)
        assert (await rt.runs.get(child.id)).status == RunStatus.CANCELLED


async def test_join_keeps_completed_sibling_and_requires_new_approval(tmp_path):
    calls = []

    async def supervise(q, obs):
        if not obs:
            return Decision(actions=[Action.delegate("a", "one"), Action.delegate("b", "two")])
        if len(obs) == 2:
            return Decision(actions=[Action(tool="publish")])
        return Decision(answer=obs[-1]["result"])

    async def complete(q, obs):
        calls.append(q)
        return Decision(answer=q)

    async def inspect(args, key):
        calls.append("inspect")
        return "ok"

    async def publish(args, key):
        calls.append("publish")
        return "published"

    agents = {
        "lead": Agent(supervise, {"publish": Tool(publish, write=True)}, subagents=("a", "b")),
        "a": Agent(complete, {}),
        "b": Agent(use_tool, {"inspect": Tool(inspect, requires_approval=True)}),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        root = await rt.runs.wait((await start(rt)).id)
        (leaf,) = await rt.supervisor.pending(root.id)
        await rt.runs.resume(
            leaf.id, interrupt_id=leaf.waiting_payload["interrupt_id"], approved=True
        )
        root = await rt.runs.wait(root.id)
        assert root.waiting_reason == WaitingReason.APPROVAL, root.error
        assert calls == ["one", "inspect"]
        await rt.runs.resume(
            root.id, interrupt_id=root.waiting_payload["interrupt_id"], approved=True
        )
        assert (await rt.runs.wait(root.id)).output == "published"
        assert calls == ["one", "inspect", "publish"]
