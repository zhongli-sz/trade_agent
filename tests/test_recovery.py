"""Deliberately end a child process between external work and a graph checkpoint."""

import asyncio
import subprocess
import sys

import pytest

from qtrade_agent import (
    Agent,
    AgentRuntime,
    AttemptReason,
    AttemptStatus,
    Decision,
    RunStatus,
    Tool,
    WaitingReason,
)

CHILD = """
import asyncio, os, sys
from pathlib import Path
from qtrade_agent import Agent, AgentRuntime, Tool, Action, Decision

root = Path(sys.argv[1])
write = sys.argv[2] == "write"

async def decide(question, observations):
    return Decision(actions=[Action(tool="work")])

async def work(args, operation_id):
    (root / "external").write_text(operation_id or "read")
    os._exit(42)

async def main():
    agent = Agent(decide, {"work": Tool(work, write=write)})
    async with AgentRuntime.open(root, {"agent": agent}) as rt:
        task = await rt.tasks.create("agent", "do work")
        run = await rt.runs.start(task.id)
        waiting = await rt.runs.wait(run.id)
        if write:
            await rt.runs.resume(run.id, interrupt_id=waiting.waiting_payload["interrupt_id"],
                                 approved=True)
            await rt.runs.wait(run.id)

asyncio.run(main())
"""


@pytest.mark.parametrize("kind", ["read", "write"])
async def test_process_death(tmp_path, kind):
    child = await asyncio.to_thread(
        subprocess.run, [sys.executable, "-c", CHILD, str(tmp_path), kind], timeout=15, check=False
    )
    assert child.returncode == 42

    async def decide(question, observations):
        assert observations, "The checkpointed decision must not run again"
        return Decision(answer=observations[0]["result"])

    async def work(args, key):
        if kind == "write":
            pytest.fail("unconfirmed write sent twice")
        return "ok"

    agent = Agent(decide, {"work": Tool(work, write=kind == "write")})
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        (task,) = await rt.tasks.list()
        run = await rt.runs.recover(task.latest_run_id)
        if kind == "write":
            assert run.waiting_reason == WaitingReason.RECONCILIATION
            op_id = (tmp_path / "external").read_text()
            assert op_id == run.waiting_payload["operation_id"]
            await rt.runs.reconcile(run.id, operation_id=op_id, output="ok")
        done = await rt.runs.wait(run.id)
        assert done.status == RunStatus.SUCCEEDED, done.error
        assert done.output == "ok"
        step = (await rt.steps.list(run.id))[-2]
        attempts = await rt.attempts.list(step.id)
        assert attempts[0].status == AttemptStatus.UNKNOWN
        if kind == "read":
            assert attempts[1].reason == AttemptReason.RECOVER
        else:
            assert len(attempts) == 1


async def test_completed_checkpoint_still_requires_acceptance(tmp_path):
    # Stop after the graph committed an answer but before the lifecycle committed success.
    script = """
import asyncio, os, sys
from qtrade_agent import Acceptance, Agent, AgentRuntime, Decision

async def answer(question, obs):
    return Decision(answer="already sent")

async def main():
    async with AgentRuntime.open(sys.argv[1], {"agent": Agent(answer, {})}) as rt:
        task = await rt.tasks.create("agent", "send", idempotency_key="m1",
            acceptance=Acceptance(required_receipts={"send": {"sent": True}}))
        rt.lifecycle.finish = lambda *a, **kw: os._exit(42)
        run = await rt.runs.start(task.id, idempotency_key="m1")
        await rt.runs.wait(run.id)

asyncio.run(main())
"""
    child = await asyncio.to_thread(
        subprocess.run, [sys.executable, "-c", script, str(tmp_path)], timeout=15, check=False
    )
    assert child.returncode == 42

    async def unexpected(question, obs):
        pytest.fail("must reuse the saved decision")

    async with AgentRuntime.open(tmp_path, {"agent": Agent(unexpected, {})}) as rt:
        (task,) = await rt.tasks.list()
        run = await rt.runs.start(task.id, idempotency_key="m1")
        assert run.id == task.latest_run_id
        await rt.runs.recover(run.id)
        failed = await rt.runs.wait(run.id)
        assert failed.status == RunStatus.FAILED
        assert failed.acceptance_failures == ("receipt:send",)
        assert len(await rt.runs.list(task.id)) == 1
