import asyncio
import sys
from decimal import Decimal

import pytest
from pydantic import ValidationError

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    DatasetSpec,
    Decision,
    EvalCase,
    Expectations,
    LifecycleError,
    ModelPrice,
    ModelResponse,
    RunStatus,
    TokenUsage,
    Tool,
    build_agent,
)


def suite(*keys):
    return DatasetSpec(
        name="echo",
        cases=tuple(
            EvalCase(id=k, input=k, tags=("echo",), expect=Expectations(exact=k)) for k in keys
        ),
    )


async def echo(question, obs):
    return Decision(answer=question)


@pytest.mark.parametrize(
    "checks",
    [
        {},
        {"unknown": 1},
        {"contains": ["a"], "excludes": ["a"]},
        {"forbidden_tools": ["x"], "required_tools": ["x"]},
        {"max_tokens": True},
        {"max_duration_ms": 0},
    ],
)
def test_invalid_expectations(checks):
    with pytest.raises(ValidationError):
        Expectations(**checks)


async def test_equal_rate_can_still_regress(tmp_path):
    async def a(question, obs):
        return Decision(answer="A")

    async def b(question, obs):
        return Decision(answer="B")

    agents = {"a": Agent(a, {}), "b": Agent(b, {})}
    with pytest.raises(ValidationError, match="Duplicate"):
        suite("A", "A")
    async with AgentRuntime.open(tmp_path, agents) as rt:
        ev = rt.evaluations
        dataset = ev.publish(suite("A", "B"))
        assert ev.publish(dataset.spec) == dataset
        base = await ev.start(dataset.id, "a", min_pass_rate=0.5)
        assert (await ev.wait(base.id)).summary.gate_passed
        candidate = await ev.start(dataset.id, "b", baseline_id=base.id, min_pass_rate=0.5)
        report = await ev.wait(candidate.id)
        s = report.summary
        assert s.pass_rate == 0.5 and s.comparison.pass_rate_delta == 0
        assert s.comparison.regressions == ["A"]
        assert s.comparison.improvements == ["B"]
        assert s.tags["echo"].passed == 1 and s.tags["echo"].total == 2
        assert s.failures == {"exact": 1} and s.gate_passed is False
        assert s.tokens is None and s.cost_usd is None and s.comparison.token_delta is None
        assert s.p95_ms == max(row.duration_ms for row in report.evaluation.results)
        for row in report.evaluation.results:
            run = await rt.runs.get(row.run_id)
            task = await rt.tasks.get(run.task_id)
            assert (task.evaluation_id, task.case_id) == (candidate.id, row.case_id)
            with pytest.raises(LifecycleError):
                await rt.tasks.rerun(task.id)
        new = ev.publish(suite("A"))
        workspace = await rt.workspaces.create("other")
        other = ev.publish(dataset.spec, workspace_id=workspace.id)
        assert new.version == 2 and other.version == 1
        assert ev.datasets() == [new, dataset] and ev.list(workspace.id) == []
        for item in (new, other):
            with pytest.raises(LifecycleError, match="Baseline"):
                await ev.start(item.id, "a", baseline_id=base.id)
    async with AgentRuntime.open(tmp_path, agents) as rt:
        assert rt.evaluations.report(candidate.id) == report
        assert rt.evaluations.report(
            base.id, baseline_id=candidate.id
        ).summary.comparison.regressions == ["B"]
        assert rt.evaluations.report(base.id).summary.comparison is None


async def test_model_totals_and_isolated_context(tmp_path):
    class Offline:
        async def generate(self, request):
            return ModelResponse(
                decision=Decision(answer="good"), usage=TokenUsage(input_tokens=4, output_tokens=2)
            )

    spec = AgentSpec(
        name="m",
        version="2",
        description="demo",
        instructions="echo",
        context={"memory_items": 4, "history_turns": 3},
        model={"provider": "offline", "name": "demo"},
    )
    agents = {
        "m": build_agent(spec, providers={"offline": Offline()}, tools={}),
        "echo": Agent(echo, {}),
    }
    prices = {("offline", "demo"): ModelPrice(input_per_million=1, output_per_million=3)}
    async with AgentRuntime.open(tmp_path, agents, prices=prices) as rt:
        await rt.memory.put("m", "answer", "private", pinned=True)
        data = rt.evaluations.publish(
            DatasetSpec(
                name="model",
                cases=tuple(
                    EvalCase(
                        id=str(i),
                        input="good",
                        expect=Expectations(
                            contains=["goo", "od"],
                            excludes=["bad"],
                            max_tokens=i,
                            max_duration_ms=30000,
                        ),
                    )
                    for i in [5, 6]
                ),
            )
        )
        job = await rt.evaluations.start(data.id, "m")
        report = await rt.evaluations.wait(job.id)
        assert report.summary.tokens == 12 and report.summary.cost_usd == Decimal("0.00002")
        assert report.summary.failures == {"max_tokens": 1}
        for row in report.evaluation.results:
            run = await rt.runs.get(row.run_id)
            assert not run.memory_snapshot and not run.history_run_ids
        job = await rt.evaluations.start(data.id, "echo")
        s = (await rt.evaluations.wait(job.id)).summary
        assert s.tokens is None and s.failures == {"max_tokens": 2}


async def test_descendant_policy_failure_and_tool_checks(tmp_path):
    calls = []

    async def lead(question, obs):
        return (
            Decision(answer="ok")
            if obs
            else Decision(actions=[Action.delegate("reader", question)])
        )

    async def reader(question, obs):
        return Decision(answer="done") if obs else Decision(actions=[Action(tool=question)])

    async def tool(args, key):
        calls.append("called")
        return "ok"

    agents = {
        "lead": Agent(lead, {}, subagents=("reader",)),
        "reader": Agent(
            reader,
            {
                "read": Tool(tool),
                "write": Tool(tool, write=True),
                "gate": Tool(tool, requires_approval=True),
            },
        ),
    }
    async with AgentRuntime.open(tmp_path, agents) as rt:
        ev = rt.evaluations
        data = ev.publish(
            DatasetSpec(
                name="tools",
                cases=(
                    EvalCase(id="write", input="write", expect=Expectations(exact="ok")),
                    EvalCase(id="gate", input="gate", expect=Expectations(exact="ok")),
                    EvalCase(
                        id="yes",
                        input="read",
                        expect=Expectations(required_tools=["read"], forbidden_tools=["write"]),
                    ),
                    EvalCase(id="no", input="read", expect=Expectations(forbidden_tools=["read"])),
                ),
            )
        )
        job = await ev.start(data.id, "lead", min_pass_rate=0)
        report = await ev.wait(job.id)
        assert len(calls) == 2
        assert [row.status for row in report.evaluation.results] == [
            "error",
            "error",
            "passed",
            "failed",
        ]
        assert report.summary.failures == {"execution": 2, "forbidden_tools": 1}
        assert not report.summary.gate_passed
        for row in report.evaluation.results:
            (child,) = await rt.supervisor.children(row.run_id)
            assert child.finished_at
            task = await rt.tasks.get(child.task_id)
            assert task.case_id == row.case_id and task.evaluation_id == job.id


async def test_cancel_and_wait(tmp_path):
    entered = asyncio.Event()

    async def slow(question, obs):
        if question == "pause":
            entered.set()
            await asyncio.Event().wait()
        return Decision(answer=question)

    agents = {"slow": Agent(slow, {})}
    async with AgentRuntime.open(tmp_path, agents) as rt:
        ev = rt.evaluations
        data = ev.publish(suite("first", "pause", "never"))
        early = await ev.start(data.id, "slow")
        assert (await ev.cancel(early.id)).evaluation.status == "cancelled"
        job = await ev.start(data.id, "slow")
        await asyncio.wait_for(entered.wait(), 5)
        partial = ev.report(job.id)
        assert partial.summary.gate_passed is None
        waiter = asyncio.create_task(ev.wait(job.id))
        cancelled = await ev.cancel(job.id)
        assert (await waiter) == cancelled == await ev.cancel(job.id)
        assert (await rt.runs.get(partial.evaluation.active_run_id)).status == RunStatus.CANCELLED
        assert len(cancelled.evaluation.results) == 1 and cancelled.summary.gate_passed is None
        with pytest.raises(LifecycleError):
            await ev.start(data.id, "slow", baseline_id=job.id)


async def test_interrupted_process_recovers_partial_evaluation(tmp_path):
    code = """
import asyncio, os, sys
from qtrade_agent import Agent, AgentRuntime, DatasetSpec, Decision

async def crash(q, obs):
    if q=="second":
        os._exit(42)
    return Decision(answer=q)

async def main():
    async with AgentRuntime.open(sys.argv[1],{"demo":Agent(crash,{})}) as rt:
        data=rt.evaluations.publish(DatasetSpec.model_validate_json(sys.argv[2]))
        job=await rt.evaluations.start(data.id,"demo")
        await rt.evaluations.wait(job.id)

asyncio.run(main())
"""
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        code,
        str(tmp_path),
        suite("first", "second", "third").model_dump_json(),
    )
    assert await asyncio.wait_for(child.wait(), 20) == 42
    async with AgentRuntime.open(tmp_path, {"demo": Agent(echo, {})}) as rt:
        (job,) = rt.evaluations.list()
        restored = rt.evaluations.report(job.id)
        assert restored.evaluation.status == "interrupted"
        assert [r.case_id for r in job.results] == ["first"]
        assert restored.summary.gate_passed is None
        runs = [(await rt.runs.get(t.latest_run_id)).status for t in await rt.tasks.list()]
        assert sorted(runs) == [RunStatus.CANCELLED, RunStatus.SUCCEEDED]
