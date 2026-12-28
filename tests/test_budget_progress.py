"""Budget and progress invariants, including in-flight siblings and restarts."""

import asyncio
from decimal import Decimal

import pytest

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    Budget,
    Decision,
    ModelPrice,
    ModelResponse,
    Settings,
    TokenUsage,
    Tool,
    build_agent,
)


class Provider:
    def __init__(self, usage=None):
        self.requests = []
        self.usage = usage

    async def generate(self, request):
        self.requests.append(request)
        return ModelResponse(decision=Decision(answer="ok"), usage=self.usage)


def agent(provider):
    spec = AgentSpec(
        name="a",
        version="1",
        instructions="test",
        model={"provider": "fake", "name": "test", "max_output_tokens": 100},
    )
    return build_agent(spec, providers={"fake": provider})


async def start(rt, limit=None):
    task = await rt.tasks.create("a", "case", budget=limit)
    run = await rt.runs.start(task.id)
    return await rt.runs.wait(run.id)


PRICE = {("fake", "test"): ModelPrice(input_per_million=2, output_per_million=5)}


@pytest.mark.parametrize(
    "limit,prices,msg",
    [
        (Budget(max_tokens=0), {}, "token"),
        (Budget(max_cost_usd="0.00001"), PRICE, "cost"),
        (Budget(max_cost_usd=1), {}, "price"),
    ],
)
async def test_block_before_call(tmp_path, limit, prices, msg):
    provider = Provider()
    async with AgentRuntime.open(tmp_path, {"a": agent(provider)}, prices=prices) as rt:
        run = await start(rt, limit)
        assert run.status == "failed" and msg in run.error and not provider.requests
        assert any(e.event_type == "budget.exceeded" for e in rt.events.history(run.id))
        assert rt.runs.budget(run.id).tokens == 0
        assert rt.observability.usage(run.id).calls == 0
        points = rt.observability.overview("default").current
        assert sum(point.total for point in points) == 1
        assert all(point.cost == 0 for point in points)


async def test_actual_charge_and_stricter_limit_and_rerun(tmp_path):
    provider = Provider(TokenUsage(input_tokens=16, output_tokens=4))
    roles = {"a": agent(provider)}
    options = {"settings": Settings(budget=Budget(max_tokens=1200)), "prices": PRICE}
    async with AgentRuntime.open(tmp_path, roles, **options) as rt:
        run = await start(rt, Budget(max_tokens=9000, max_cost_usd="0.05"))
        assert run.status == "succeeded", run.error
        report = rt.runs.budget(run.id)
        assert report.limits.max_tokens == 1200
        assert report.tokens == 20 and report.cost_usd == Decimal("0.000052")
        assert not report.unconfirmed_calls
    async with AgentRuntime.open(tmp_path, roles, **options) as rt:
        assert rt.runs.budget(run.id) == report
        next_run = await rt.tasks.rerun(run.task_id)
        await rt.runs.wait(next_run.id)
        assert rt.runs.budget(next_run.id).tokens == 20
        assert rt.runs.budget(run.id) == report


@pytest.mark.parametrize("limit", [Budget(max_tokens=900), Budget(max_cost_usd="0.005")])
async def test_reported_overrun_rejects_model_answer(tmp_path, limit):
    provider = Provider(TokenUsage(input_tokens=9999, output_tokens=100))
    async with AgentRuntime.open(tmp_path, {"a": agent(provider)}, prices=PRICE) as rt:
        run = await start(rt, limit)
        assert run.status == "failed" and "budget exceeded" in run.error
        assert run.output is None and rt.runs.budget(run.id).tokens == 10099
        assert run.usage == provider.usage


async def test_timeout_never_refunds_unknown_and_retry_cannot_overspend(tmp_path):
    class Broken(Provider):
        async def generate(self, request):
            self.requests.append(request)
            raise TimeoutError

    provider = Broken()
    async with AgentRuntime.open(
        tmp_path, {"a": agent(provider)}, settings=Settings(retry_delay=0)
    ) as rt:
        run = await start(rt, Budget(max_tokens=550))
        assert run.status == "failed" and "token budget" in run.error
        assert len(provider.requests) == 1
        assert rt.runs.budget(run.id).unconfirmed_calls == 1
        assert rt.observability.usage(run.id).calls == 1
        step = (await rt.steps.list(run.id))[0]
        attempts = await rt.attempts.list(step.id)
        assert rt.runs.model_input(run.id, attempts[0].id).response is None
        with pytest.raises(KeyError):
            rt.runs.model_input(run.id, attempts[1].id)


async def test_parallel_children_reserve_shared_budget_before_await(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()

    class Slow(Provider):
        async def generate(self, request):
            self.requests.append(request)
            entered.set()
            await release.wait()
            return ModelResponse(decision=Decision(answer="ok"))

    provider = Slow()

    async def lead(q, obs):
        if obs:
            return Decision(answer="done")
        return Decision(actions=[Action.delegate("child", str(i)) for i in range(2)])

    roles = {"a": Agent(lead, {}, subagents=("child",)), "child": agent(provider)}
    async with AgentRuntime.open(tmp_path, roles) as rt:
        task = await rt.tasks.create("a", "parallel", budget=Budget(max_tokens=550))
        run = await rt.runs.start(task.id)
        try:
            await asyncio.wait_for(entered.wait(), 2)
            async with asyncio.timeout(2):
                while not any(c.finished_at for c in await rt.supervisor.children(run.id)):
                    await asyncio.sleep(0.005)
            assert len(provider.requests) == 1
            report = rt.runs.budget(run.id)
            assert 0 < report.tokens <= 550 and report.unconfirmed_calls == 1
        finally:
            release.set()
        await rt.runs.wait(run.id)
        children = await rt.supervisor.children(run.id)
        assert {c.status for c in children} == {"failed", "succeeded"}
        assert all(rt.runs.budget(c.id) == report for c in children)


async def test_total_timeout_bounds_inflight_tool(tmp_path):
    calls = []

    async def plan(q, obs):
        return Decision(actions=[Action(tool="read")])

    async def read(args, key):
        calls.append(1)
        await asyncio.sleep(10)

    async with AgentRuntime.open(tmp_path, {"a": Agent(plan, {"read": Tool(read)})}) as rt:
        run = await asyncio.wait_for(start(rt, Budget(max_seconds=0.15)), 2)
        assert run.status == "failed" and "time budget" in run.error
        assert calls == [1]


async def test_deadline_cannot_be_reset_by_approval_or_restart(tmp_path, monkeypatch):
    from datetime import timedelta

    from qtrade_agent.kernel import budget

    async def plan(q, obs):
        return Decision(actions=[Action(tool="save")])

    async def forbidden(args, key):
        pytest.fail("expired")

    roles = {"a": Agent(plan, {"save": Tool(forbidden, write=True)})}
    async with AgentRuntime.open(tmp_path, roles) as rt:
        waiting = await start(rt, Budget(max_seconds=60))
    monkeypatch.setattr(budget, "now", lambda: waiting.deadline_at + timedelta(seconds=1))
    async with AgentRuntime.open(tmp_path, roles) as rt:
        await rt.runs.resume(
            waiting.id, interrupt_id=waiting.waiting_payload["interrupt_id"], approved=True
        )
        run = await rt.runs.wait(waiting.id)
        assert run.status == "failed" and "time budget" in run.error


@pytest.mark.parametrize("changing,reason", [(False, "repeated_calls"), (True, "no_progress")])
async def test_guard_ignores_call_ids_and_distinguishes_stagnation(tmp_path, changing, reason):
    calls = []

    async def plan(q, obs):
        arg = len(obs) if changing else 1
        return Decision(
            actions=[Action(tool="search", arguments={"page": arg}, call_id=f"call_{len(obs)}")]
        )

    async def search(args, key):
        calls.append(args)
        return {"rows": []}

    settings = Settings(max_repeated_calls=3, max_stagnant_rounds=2)
    async with AgentRuntime.open(
        tmp_path, {"a": Agent(plan, {"search": Tool(search)})}, settings=settings
    ) as rt:
        run = await start(rt)
        assert run.status == "failed" and reason in run.error and len(calls) == 3
        event = next(e for e in rt.events.history(run.id) if e.event_type == "loop.stopped")
        assert event.payload["round"] == 4


async def test_repeated_poll_with_new_evidence_is_progress(tmp_path):
    calls = []

    async def plan(q, obs):
        if len(obs) == 6:
            return Decision(answer="done")
        return Decision(actions=[Action(tool="search")])

    async def search(args, key):
        calls.append(1)
        return {"percent": len(calls)}

    async with AgentRuntime.open(tmp_path, {"a": Agent(plan, {"search": Tool(search)})}) as rt:
        assert (await start(rt)).output == "done"
        assert len(calls) == 6


async def test_time_limit_does_not_replay_unconfirmed_write(tmp_path):
    writes = []

    async def plan(q, obs):
        if obs:
            return Decision(answer="done")
        return Decision(actions=[Action(tool="save")])

    async def save(args, key):
        writes.append(key)
        await asyncio.sleep(10)

    roles = {"a": Agent(plan, {"save": Tool(save, write=True)})}
    async with AgentRuntime.open(tmp_path, roles) as rt:
        run = await start(rt, Budget(max_seconds=0.35))
        await rt.runs.resume(
            run.id, interrupt_id=run.waiting_payload["interrupt_id"], approved=True
        )
        unknown = await asyncio.wait_for(rt.runs.wait(run.id), 2)
        assert unknown.waiting_reason == "reconciliation"
        assert writes == [unknown.waiting_payload["operation_id"]]
        await rt.runs.reconcile(run.id, operation_id=writes[0], output="confirmed")
        done = await rt.runs.wait(run.id)
        assert done.status == "failed" and "time budget" in done.error and len(writes) == 1
