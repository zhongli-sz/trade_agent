"""Immutable provider recordings, side-effect-free replay and frozen regression tools."""

import pytest
from pydantic import BaseModel

from qtrade_agent import (
    Acceptance,
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    DatasetSpec,
    Decision,
    Expectations,
    LifecycleError,
    ModelResponse,
    Settings,
    TokenUsage,
    Tool,
    build_agent,
)


class Args(BaseModel):
    item: str


class Provider:
    def __init__(self):
        self.calls = []

    async def generate(self, request):
        self.calls.append(request)
        if len(self.calls) == 1:
            raise ConnectionError("retry")
        if len(self.calls) == 2:
            return ModelResponse(
                decision=Decision(actions=[Action(tool="save", arguments={"item": "ok"})])
            )
        return ModelResponse(
            decision=Decision(answer="done"), usage=TokenUsage(input_tokens=12, output_tokens=1)
        )


async def test_retry_and_write_replay_without_bound_role(tmp_path):
    writes = []
    provider = Provider()

    async def save(args, key):
        writes.append(key)
        return {"saved": True}

    spec = AgentSpec(
        name="role",
        version="2",
        instructions="private instructions",
        tools=("save",),
        model={"provider": "example", "name": "m"},
    )
    role = build_agent(
        spec,
        providers={"example": provider},
        tools={"save": Tool(save, write=True, args_schema=Args, description="save item")},
    )
    async with AgentRuntime.open(tmp_path, {"role": role}, settings=Settings(retry_delay=0)) as rt:
        task = await rt.tasks.create("role", "save it")
        run = await rt.runs.start(task.id)
        paused = await rt.runs.wait(run.id)
        with pytest.raises(LifecycleError):
            rt.runs.replay(run.id)
        await rt.runs.resume(
            run.id, interrupt_id=paused.waiting_payload["interrupt_id"], approved=True
        )
        assert (await rt.runs.wait(run.id)).output == "done"
        first, gate, write, last = await rt.steps.list(run.id)
        a, b = await rt.attempts.list(first.id)
        (c,) = await rt.attempts.list(last.id)
        assert "private instructions" not in str(rt.events.history(run.id))
        assert "private instructions" not in rt.observability.trace(run.id).model_dump_json()
    async with AgentRuntime.open(tmp_path, {}) as rt:
        before = rt.events.history()
        for i, attempt in enumerate((a, b, c)):
            saved = rt.runs.model_input(run.id, attempt.id)
            request = provider.calls[i]
            assert saved.request == {
                "model": request.model.model_dump(mode="json"),
                "messages": request.messages,
                "tools": request.tools,
                "response_schema": None,
            }
            assert (saved.response is None) == (i == 0)
        assert saved.request["messages"][-1]["role"] == "tool"
        with pytest.raises(KeyError):
            rt.runs.model_input("other", c.id)
        full = rt.runs.replay(run.id)
        assert full.output == "done" and full.reason is None
        assert full.frames[0].recording_ids == [a.id, b.id]
        assert [f.step_id for f in full.frames] == [first.id, gate.id, write.id, last.id]
        suffix = rt.runs.replay(run.id, from_step_id=write.id)
        assert suffix.frames == full.frames[2:] and suffix.output == "done"
        with pytest.raises(KeyError):
            rt.runs.replay(run.id, from_step_id="other")
        assert (
            rt.events.history() == before
            and writes == [write.operation_id]
            and len(provider.calls) == 3
        )
        with rt.lifecycle.atomic():
            rt.repo.save(write.model_copy(update={"output": {"saved": False}}))
        assert rt.runs.replay(run.id).reason == "tool_result_mismatch"
        with rt.lifecycle.atomic():
            rt.repo.save(write.model_copy(update={"input": {"item": "other"}}))
        blocked = rt.runs.replay(run.id)
        assert blocked.reason == "action_mismatch" and blocked.stopped_at == write.id
        assert len(writes) == 1 and blocked.output is None


async def test_opt_out_keeps_accounting_but_no_snapshot(tmp_path):
    p = Provider()
    p.calls = [None, None]
    spec = AgentSpec(
        name="a", version="1", instructions="test", model={"provider": "example", "name": "m"}
    )
    role = build_agent(spec, providers={"example": p})
    async with AgentRuntime.open(
        tmp_path, {"a": role}, settings=Settings(capture_model_inputs=False)
    ) as rt:
        task = await rt.tasks.create("a", "hi")
        run = await rt.runs.start(task.id)
        assert (await rt.runs.wait(run.id)).output == "done"
        step = (await rt.steps.list(run.id))[0]
        attempt = (await rt.attempts.list(step.id))[0]
        assert rt.runs.budget(run.id).tokens == 13
        with pytest.raises(KeyError):
            rt.runs.model_input(run.id, attempt.id)
        assert rt.runs.replay(run.id).reason == "input_not_recorded"


async def test_regression_freezes_reads_sanitizes_and_blocks_unrecorded_actions(tmp_path):
    actual = []

    async def read(args, key):
        actual.append(args)
        return {
            "id": len(actual),
            "email": "someone@example.org",
            "phone": "13912345678",
            "nested": {"password": "pass123"},
        }

    async def flow(q, obs):
        if len(obs) < 2:
            return Decision(actions=[Action(tool="read", arguments={"n": 1})])
        return Decision(answer=",".join(str(x["result"]["id"]) for x in obs))

    async def mismatch(q, obs):
        return Decision(actions=[Action(tool="read", arguments={"n": 2})])

    async def forbidden(args, key):
        pytest.fail("must not call real tools")

    roles = {
        "original": Agent(flow, {"read": Tool(read)}, version="7"),
        "fixed": Agent(flow, {"read": Tool(forbidden)}),
        "changed": Agent(mismatch, {"read": Tool(forbidden)}),
        "write": Agent(flow, {"read": Tool(forbidden, write=True)}),
    }
    async with AgentRuntime.open(tmp_path, roles) as rt:
        task = await rt.tasks.create(
            "original",
            "notify a@b.com token=private123",
            acceptance=Acceptance(required_tools=("missing",)),
        )
        run = await rt.runs.start(task.id)
        assert (await rt.runs.wait(run.id)).status == "failed"
        case = rt.evaluations.from_trace(run.id, expect=Expectations(exact="1,2"))
        assert case.source_version == "7" and case.source_run_id == run.id
        assert len(case.read_fixtures) == 2
        assert "[REDACTED]" in case.input
        for word in ["a@b.com", "private123", "someone@", "139123", "pass123"]:
            assert word not in case.model_dump_json()
        spec = DatasetSpec(name="regression", cases=(case,))
        other = await rt.workspaces.create("other")
        with pytest.raises(PermissionError):
            rt.evaluations.publish(spec, workspace_id=other.id)
        dataset = rt.evaluations.publish(spec)
    async with AgentRuntime.open(tmp_path, roles) as rt:
        for name in ["fixed", "changed", "write"]:
            job = await rt.evaluations.start(dataset.id, name)
            report = await rt.evaluations.wait(job.id)
            assert report.summary.gate_passed is (name == "fixed")
            row = report.evaluation.results[0]
            if name == "fixed":
                assert row.output == "1,2"
                with pytest.raises(LifecycleError):
                    rt.evaluations.from_trace(row.run_id, expect=case.expect)
            else:
                assert row.status == "error"
        assert len(actual) == 2


async def test_successful_runtime_failing_evaluation_is_a_regression_candidate(tmp_path):
    async def echo(q, obs):
        return Decision(answer=q)

    async with AgentRuntime.open(tmp_path, {"a": Agent(echo, {})}) as rt:
        spec = DatasetSpec(
            name="baseline", cases=[{"id": "c", "input": "wrong", "expect": {"exact": "ok"}}]
        )
        dataset = rt.evaluations.publish(spec)
        job = await rt.evaluations.start(dataset.id, "a")
        row = (await rt.evaluations.wait(job.id)).evaluation.results[0]
        assert row.status == "failed"
        case = rt.evaluations.from_trace(
            row.run_id, expect=Expectations(exact="ok"), input="edited"
        )
        assert case.input == "edited" and case.read_fixtures == ()
