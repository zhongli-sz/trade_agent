"""Cross-boundary invariants for submissions, success and approval."""

import asyncio
from datetime import datetime, timedelta

import pytest

from qtrade_agent import (
    Acceptance,
    Action,
    Agent,
    AgentRuntime,
    AgentSpec,
    ArtifactDraft,
    Decision,
    LifecycleError,
    ModelResponse,
    RunStatus,
    Settings,
    Tool,
    build_agent,
    current_tool_context,
)
from qtrade_agent.tools import approvals


async def start(rt, *, acceptance=None):
    task = await rt.tasks.create("agent", "make report", acceptance=acceptance)
    run = await rt.runs.start(task.id)
    return await rt.runs.wait(run.id)


async def plan(question, obs):
    if not obs:
        return Decision(actions=[Action(tool="save", arguments={"path": "report"})])
    return Decision(answer='{"complete":false,"amount":0}')


async def test_atomic_request_workspace_scope_and_rollback(tmp_path, monkeypatch):
    async with AgentRuntime.open(tmp_path, {"agent": Agent(plan, {})}) as rt:
        key = "one"
        with monkeypatch.context() as patch:

            def fail(**kwargs):
                raise RuntimeError("no events")

            patch.setattr(rt.repo, "append_event", fail)
            with pytest.raises(RuntimeError, match="no events"):
                await rt.tasks.create("agent", "first", idempotency_key=key)
        a = await rt.tasks.create("agent", "second", idempotency_key=key)
        assert (await rt.tasks.create("agent", "second", idempotency_key=key)).id == a.id
        space = await rt.workspaces.create("other")
        b = await rt.tasks.create("agent", "third", workspace_id=space.id, idempotency_key=key)
        assert a.id != b.id
        with pytest.raises(LifecycleError):
            await rt.tasks.create("agent", "third", idempotency_key=key)
        assert len(await rt.tasks.list()) == 2


async def test_acceptance_combines_role_and_task_and_checks_actual_artifact(tmp_path):
    async def save(args, key):
        return ArtifactDraft("report.csv", "test")

    agent = Agent(
        plan,
        {"save": Tool(save)},
        acceptance=Acceptance(required_tools=("save",), required_artifacts=("report.csv",)),
    )
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        run = await start(rt, acceptance=Acceptance(required_fields=("amount", "complete")))
        assert run.status == RunStatus.SUCCEEDED
        assert any(e.event_type == "acceptance.passed" for e in rt.events.history(run.id))
        failed = await start(
            rt,
            acceptance=Acceptance(
                required_tools=("other",),
                required_artifacts=("missing",),
                required_fields=("status",),
                require_children=True,
            ),
        )
        assert failed.status == RunStatus.FAILED
        assert set(failed.acceptance_failures) == {
            "field:status",
            "tool:other",
            "artifact:missing",
            "children",
        }
        assert any(e.event_type == "acceptance.failed" for e in rt.events.history(failed.id))
        assert not any(e.event_type == "run.succeeded" for e in rt.events.history(failed.id))
        again = await rt.tasks.rerun(failed.task_id)
        assert (await rt.runs.wait(again.id)).acceptance_failures == failed.acceptance_failures


async def test_provider_cannot_claim_receipt_or_skip_role_checks(tmp_path):
    class Provider:
        async def generate(self, request):
            return ModelResponse(decision=Decision(answer='{"sent":true}'))

    role = AgentSpec(
        name="agent",
        version="v1",
        instructions="send",
        model={"provider": "stub", "name": "m"},
        acceptance={"required_receipts": {"save": {"sent": True}}},
    )
    agent = build_agent(role, providers={"stub": Provider()})
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        failed = await start(rt, acceptance=Acceptance(required_fields=("sent",)))
        assert failed.acceptance_failures == ("receipt:save",)
        assert failed.status == RunStatus.FAILED


@pytest.mark.parametrize(
    "receipt,success", [({"sent": True}, True), ({"sent": 1}, False), ({"accepted": True}, False)]
)
async def test_reconciled_receipt_checked_before_success(tmp_path, receipt, success):
    writes = []

    async def save(args, key):
        writes.append(key)
        raise TimeoutError

    agent = Agent(
        plan,
        {"save": Tool(save, write=True)},
        acceptance=Acceptance(required_receipts={"save": {"sent": True}}),
    )
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        run = await start(rt)
        await rt.runs.resume(
            run.id, interrupt_id=run.waiting_payload["interrupt_id"], approved=True
        )
        waiting = await rt.runs.wait(run.id)
        assert waiting.waiting_reason == "reconciliation"
        await rt.runs.reconcile(run.id, operation_id=writes[0], output=receipt)
        done = await rt.runs.wait(run.id)
        assert done.status == (RunStatus.SUCCEEDED if success else RunStatus.FAILED)
        assert len(writes) == 1


async def test_expired_approval_renewed_once_without_rerun(tmp_path, monkeypatch):
    clock = approvals.now()
    monkeypatch.setattr(approvals, "now", lambda: clock)
    writes = []

    async def save(args, key):
        writes.append(key)
        return "saved"

    agent = Agent(plan, {"save": Tool(save, write=True)})
    settings = Settings(approval_ttl_seconds=60)
    async with AgentRuntime.open(tmp_path, {"agent": agent}, settings=settings) as rt:
        run = await start(rt)
        old = run.waiting_payload["interrupt_id"]
        assert datetime.fromisoformat(run.waiting_payload["expires_at"]) == clock + timedelta(
            seconds=60
        )
    clock += timedelta(seconds=60)
    async with AgentRuntime.open(tmp_path, {"agent": agent}, settings=settings) as rt:
        with pytest.raises(LifecycleError, match="expired"):
            await rt.runs.resume(run.id, interrupt_id=old, approved=True)
        fresh = (await rt.runs.get(run.id)).waiting_payload
        assert fresh["interrupt_id"] != old and fresh["renewed_reason"] == "expired"
        with pytest.raises(LifecycleError):
            await rt.runs.resume(run.id, interrupt_id=old, approved=True)
        assert not writes
        await rt.runs.resume(run.id, interrupt_id=fresh["interrupt_id"], approved=True)
        assert (await rt.runs.wait(run.id)).status == RunStatus.SUCCEEDED
        assert len(writes) == 1
        assert (
            len([e for e in rt.events.history(run.id) if e.event_type == "approval.renewed"]) == 1
        )


@pytest.mark.parametrize("last_version", ["v2", None, "v1"])
async def test_execution_boundary_revalidates_before_write_attempt(tmp_path, last_version):
    versions = iter(["v1", "v1", last_version])
    writes = []

    async def revision(args):
        assert args == {"path": "report"}
        return next(versions)

    async def save(args, key):
        writes.append(current_tool_context().approved_version)
        return "ok"

    agent = Agent(plan, {"save": Tool(save, write=True, resource_version=revision)})
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        run = await start(rt)
        await rt.runs.resume(
            run.id, interrupt_id=run.waiting_payload["interrupt_id"], approved=True
        )
        done = await rt.runs.wait(run.id)
        if last_version == "v1":
            assert done.status == RunStatus.SUCCEEDED and writes == ["v1"]
        else:
            assert done.status == RunStatus.FAILED and not writes
            step = next(s for s in await rt.steps.list(run.id) if s.name == "save")
            assert not await rt.attempts.list(step.id)


async def test_approval_race_does_not_override_denial(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def revision(args):
        nonlocal calls
        calls += 1
        if calls == 2:
            entered.set()
            await release.wait()
        return "v1"

    async def save(args, key):
        pytest.fail("must not execute after denial")

    agent = Agent(plan, {"save": Tool(save, resource_version=revision)})
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        run = await start(rt)
        id_ = run.waiting_payload["interrupt_id"]
        pending = asyncio.create_task(rt.runs.resume(run.id, interrupt_id=id_, approved=True))
        await asyncio.wait_for(entered.wait(), 2)
        await rt.runs.resume(run.id, interrupt_id=id_, approved=False)
        release.set()
        with pytest.raises(LifecycleError):
            await pending
        assert (await rt.runs.wait(run.id)).status == RunStatus.FAILED


async def test_batch_versions_match_actions_by_position(tmp_path):
    versions = {"one": "1", "two": "2"}
    observed = {}

    async def revision(args):
        return versions[args["path"]]

    async def save(args, key):
        observed[args["path"]] = current_tool_context().approved_version
        return "ok"

    async def batch(question, obs):
        if obs:
            return Decision(answer="ok")
        return Decision(actions=[Action(tool="read", arguments={"path": p}) for p in versions])

    agent = Agent(batch, {"read": Tool(save, resource_version=revision)})
    async with AgentRuntime.open(tmp_path, {"agent": agent}) as rt:
        run = await start(rt)
        assert run.waiting_payload["resource_versions"] == ["1", "2"]
        versions["two"] = "3"
        with pytest.raises(LifecycleError, match="resource_changed"):
            await rt.runs.resume(
                run.id, interrupt_id=run.waiting_payload["interrupt_id"], approved=True
            )
        assert not observed
        fresh = await rt.runs.get(run.id)
        await rt.runs.resume(
            run.id, interrupt_id=fresh.waiting_payload["interrupt_id"], approved=True
        )
        assert (await rt.runs.wait(run.id)).status == RunStatus.SUCCEEDED
        assert observed == versions
