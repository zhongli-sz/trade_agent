import asyncio
from collections import Counter

import pytest

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    AttemptReason,
    AttemptStatus,
    Decision,
    LifecycleError,
    RunStatus,
    Settings,
    StepStatus,
    StepType,
    TaskStatus,
    Tool,
    WaitingReason,
)


async def plan(question, observations):
    if observations:
        return Decision(answer=str(observations[-1]["result"]))
    return Decision(actions=[Action(tool="query")])


def setup(root, handler, *, decide=plan, write=False, gate=False, **settings):
    agent = Agent(decide, {"query": Tool(handler, write=write, requires_approval=gate)})
    return AgentRuntime.open(root, {"test": agent}, settings=Settings(retry_delay=0, **settings))


async def start(rt):
    task = await rt.tasks.create("test", "test input", session_id="s1")
    return await rt.runs.start(task.id)


async def test_parallel_retry_and_event_cursor(tmp_path):
    calls = Counter()
    barrier = asyncio.Barrier(2)

    async def decide(q, obs):
        if obs:
            return Decision(answer=str(sum(o["result"] for o in obs)))
        return Decision(actions=[Action(tool="query", arguments={"i": i}) for i in [1, 2]])

    async def query(args, key):
        i = args["i"]
        calls[i] += 1
        if calls[i] == 1:
            await asyncio.wait_for(barrier.wait(), 2)
            if i == 2:
                raise TimeoutError("lost response")
        return i

    async with setup(tmp_path, query, decide=decide) as rt:
        run = await start(rt)
        with pytest.raises(LifecycleError):
            await rt.tasks.rerun(run.task_id)
        events = [event async for event in rt.runs.stream(run.id)]
        result = await rt.runs.wait(run.id)
        assert result.output == "3", result.error
        assert calls == {1: 1, 2: 2}
        assert all(event.session_id == "s1" for event in events)
        assert events[-1].event_type == "task.succeeded"
        assert [event.sequence for event in events] == sorted({event.sequence for event in events})
        assert rt.events.history(run.id, after=events[2].sequence) == events[3:]
        first, a, b, last = await rt.steps.list(run.id)
        assert a.depends_on == b.depends_on == [first.id]
        assert last.depends_on == [a.id, b.id]
        attempts = await rt.attempts.list(b.id)
        assert [x.status for x in attempts] == [AttemptStatus.TIMED_OUT, AttemptStatus.SUCCEEDED]
        assert [x.lg_node_attempt for x in attempts] == [1, 2]
        assert attempts[1].reason == AttemptReason.RETRY
        assert attempts[1].duration_ms >= 0
        assert (await rt.tasks.get(run.task_id)).status == TaskStatus.SUCCEEDED


async def test_approval_across_restart_and_duplicate(tmp_path):
    calls = []

    async def query(args, key):
        calls.append(key)
        return "ok"

    async with setup(tmp_path, query, write=True) as rt:
        run = await start(rt)
        waiting = await rt.runs.wait(run.id)
        assert waiting.waiting_reason == WaitingReason.APPROVAL
        assert not calls
        pending = waiting.waiting_payload["interrupt_id"]

    async with setup(tmp_path, query, write=True) as rt:
        with pytest.raises(LifecycleError):
            await rt.runs.resume(run.id, interrupt_id="other", approved=True)
        await rt.runs.resume(run.id, interrupt_id=pending, approved=True)
        await rt.runs.resume(run.id, interrupt_id=pending, approved=True)
        finished = await rt.runs.wait(run.id)
        assert finished.output == "ok", finished.error
        assert finished.invocation_id != waiting.invocation_id
        assert (await rt.runs.resume(run.id, interrupt_id=pending, approved=True)) == finished
        with pytest.raises(LifecycleError):
            await rt.runs.resume(run.id, interrupt_id=pending, approved=False)
        _, gate, write, _ = await rt.steps.list(run.id)
        assert gate.type == StepType.APPROVAL
        assert calls == [write.operation_id] and calls[0]
        a, b = await rt.attempts.list(gate.id)
        assert a.status == AttemptStatus.INTERRUPTED
        assert b.reason == AttemptReason.RESUME and b.attempt_no == 2
        assert b.status == AttemptStatus.SUCCEEDED


async def test_uncertain_write_never_replayed(tmp_path):
    calls = []

    async def write(args, key):
        calls.append(key)
        raise TimeoutError("receipt lost")

    async with setup(tmp_path, write, write=True) as rt:
        run = await start(rt)
        paused = await rt.runs.wait(run.id)
        await rt.runs.resume(
            run.id, interrupt_id=paused.waiting_payload["interrupt_id"], approved=True
        )
        uncertain = await rt.runs.wait(run.id)
        assert uncertain.waiting_reason == WaitingReason.RECONCILIATION
        with pytest.raises(LifecycleError):
            await rt.runs.cancel(run.id)
        with pytest.raises(LifecycleError):
            await rt.runs.reconcile(run.id, operation_id="invalid", output="receipt")

    async with setup(tmp_path, write, write=True) as rt:
        await rt.runs.reconcile(run.id, operation_id=calls[0], output="receipt")
        done = await rt.runs.wait(run.id)
        assert done.output == "receipt", done.error
        assert len(calls) == 1
        write_step = (await rt.steps.list(run.id))[2]
        assert (await rt.attempts.list(write_step.id))[0].status == AttemptStatus.UNKNOWN


async def test_denied(tmp_path):
    async def forbidden(args, key):
        pytest.fail("unapproved write")

    async with setup(tmp_path, forbidden, write=True) as rt:
        run = await start(rt)
        paused = await rt.runs.wait(run.id)
        await rt.runs.resume(
            run.id, interrupt_id=paused.waiting_payload["interrupt_id"], approved=False
        )
        result = await rt.runs.wait(run.id)
        assert result.status == RunStatus.FAILED
        assert "Approval denied" in result.error
        assert (await rt.steps.list(run.id))[-1].status == StepStatus.CANCELLED


async def test_replan_same_tool(tmp_path):
    async def decide(q, obs):
        if len(obs) == 2:
            return Decision(answer="done")
        return Decision(actions=[Action(tool="query", arguments={"n": len(obs)})])

    async def query(args, key):
        return args["n"]

    async with setup(tmp_path, query, decide=decide) as rt:
        run = await start(rt)
        assert (await rt.runs.wait(run.id)).output == "done"
        _, a, _, b, _ = await rt.steps.list(run.id)
        assert a.id != b.id and a.input != b.input
        assert (await rt.attempts.list(b.id))[0].attempt_no == 1


async def test_retry_exhaustion_and_rerun(tmp_path):
    calls = 0

    async def query(args, key):
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise ConnectionError("offline")
        return "ok"

    async with setup(tmp_path, query, max_attempts=2) as rt:
        run = await start(rt)
        failed = await rt.runs.wait(run.id)
        assert failed.status == RunStatus.FAILED
        assert (await rt.steps.list(run.id))[-1].status == StepStatus.FAILED
        with pytest.raises(LifecycleError):
            await rt.runs.start(run.task_id)
        second = await rt.tasks.rerun(run.task_id)
        assert second.source_run_id == run.id and second.thread_id != run.thread_id
        assert (await rt.runs.wait(second.id)).status == RunStatus.SUCCEEDED
        assert (await rt.runs.list(run.task_id))[0] == failed


async def test_cancel_active(tmp_path):
    entered = asyncio.Event()

    async def query(args, key):
        entered.set()
        await asyncio.Event().wait()

    async with setup(tmp_path, query) as rt:
        run = await start(rt)
        await asyncio.wait_for(entered.wait(), 2)
        waiter = asyncio.create_task(rt.runs.wait(run.id))
        await asyncio.sleep(0)
        done = await rt.runs.cancel(run.id)
        assert await waiter == done
        assert done.status == RunStatus.CANCELLED
        assert (await rt.tasks.get(run.task_id)).status == TaskStatus.CANCELLED
        step = (await rt.steps.list(run.id))[-1]
        assert step.status == StepStatus.CANCELLED
        assert (await rt.attempts.list(step.id))[0].status == AttemptStatus.CANCELLED


async def test_runtime_exclusive_owner_and_max_rounds(tmp_path):
    async def forever(q, obs):
        return Decision(actions=[Action(tool="query")])

    async def query(args, key):
        return 1

    async with setup(tmp_path, query, decide=forever, max_rounds=1) as rt:
        with pytest.raises(RuntimeError, match="already in use"):
            async with setup(tmp_path, query):
                pass
        run = await start(rt)
        assert "limit" in (await rt.runs.wait(run.id)).error


async def test_stream_resume_multiple_gates_and_cursor(tmp_path):
    async def decide(q, obs):
        if len(obs) == 2:
            return Decision(answer="done")
        return Decision(actions=[Action(tool="query")])

    async def query(args, key):
        return "ok"

    async with setup(tmp_path, query, gate=True, decide=decide) as rt:
        run = await start(rt)
        cursor = 0
        gates = set()
        for _ in range(2):
            batch = [event async for event in rt.runs.stream(run.id, after=cursor)]
            assert batch[-1].event_type == "run.waiting"
            cursor = batch[-1].sequence
            gate_id = batch[-1].payload["interrupt_id"]
            gates.add(gate_id)
            await rt.runs.resume(run.id, interrupt_id=gate_id, approved=True)
        assert len(gates) == 2
        assert (await rt.runs.wait(run.id)).output == "done"


async def test_state_event_rollback(tmp_path, monkeypatch):
    async with AgentRuntime.open(tmp_path, {"test": Agent(plan, {})}) as rt:

        def fail(**fields):
            raise RuntimeError("event unavailable")

        monkeypatch.setattr(rt.repo, "append_event", fail)
        with pytest.raises(RuntimeError, match="event unavailable"):
            await rt.tasks.create("test", "atomic")
        assert await rt.tasks.list() == []
        assert rt.events.history() == []


async def test_timeout_and_invalid_resume(tmp_path):
    async def slow(args, key):
        await asyncio.sleep(10)

    async with setup(tmp_path, slow, timeout_seconds=0.05, max_attempts=1) as rt:
        run = await start(rt)
        failed = await rt.runs.wait(run.id)
        assert failed.status == RunStatus.FAILED
        step = (await rt.steps.list(run.id))[-1]
        assert (await rt.attempts.list(step.id))[0].status == AttemptStatus.TIMED_OUT
        with pytest.raises(LifecycleError):
            await rt.runs.resume(run.id, interrupt_id="invalid", approved=True)
        with pytest.raises(LifecycleError):
            await rt.runs.cancel(run.id)
