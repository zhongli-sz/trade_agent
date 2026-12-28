"""LangGraph drives the decision loop. Only JSON data crosses checkpoint boundaries."""

import asyncio
import operator
from dataclasses import dataclass
from typing import Annotated, TypedDict

from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy, Send, interrupt
from pydantic import ConfigDict, JsonValue, TypeAdapter

from qtrade_agent.agents.factory import ModelAgent
from qtrade_agent.artifacts.manager import ArtifactDraft
from qtrade_agent.context.builder import active_skills, build_context
from qtrade_agent.domain.models import (
    Artifact,
    Run,
    RunStatus,
    Step,
    StepType,
    Task,
)
from qtrade_agent.domain.models import AttemptStatus as A
from qtrade_agent.domain.models import StepStatus as S
from qtrade_agent.employees.agent import EmployeeProvider
from qtrade_agent.engine.contracts import Agent, Decision, Settings
from qtrade_agent.engine.progress import guard
from qtrade_agent.evaluation.regression import fixture_result
from qtrade_agent.kernel import budget
from qtrade_agent.kernel.lifecycle.manager import Lifecycle
from qtrade_agent.models.base import LocalDecisions, ModelError, ModelResponse
from qtrade_agent.orchestration.supervisor import Supervisor
from qtrade_agent.tools.approvals import verify_execution
from qtrade_agent.tools.context import ToolContext, _current
from qtrade_agent.tools.executor import check_approval, execute


class State(TypedDict, total=False):
    round_no: int
    observations: Annotated[list[dict], operator.add]
    decision: dict
    plan_id: str
    approval_id: str | None
    approved: bool
    batch: list[str]
    answer: str | None


@dataclass(frozen=True)
class Context:
    task: Task
    run: Run
    agent: Agent | ModelAgent
    lifecycle: Lifecycle
    settings: Settings
    supervisor: Supervisor


class UncertainWrite(RuntimeError):
    """An external write may have completed. Never retry it automatically."""


TRANSIENT = (ConnectionError, TimeoutError)
JSON = TypeAdapter(JsonValue, config=ConfigDict(allow_inf_nan=False))


async def tracked(runtime: Runtime[Context], step: Step, action):
    ctx = runtime.context
    lifecycle = ctx.lifecycle
    if step.status == S.SUCCEEDED:
        return step.output
    if step.operation_id and step.status != S.PENDING:
        raise UncertainWrite(step.id)
    budget.check(lifecycle.repo, ctx.run)
    left = budget.remaining(ctx.run)
    info = runtime.execution_info
    attempt = lifecycle.begin(
        ctx.run,
        step,
        lg_task_id=info.task_id,
        lg_node_attempt=info.node_attempt,
        lg_checkpoint_id=info.checkpoint_id,
    )
    single = (
        step.type == StepType.MODEL_CALL
        and isinstance(ctx.agent, ModelAgent)
        and getattr(ctx.agent.provider, "single_attempt", False) is True
    )
    # Providers with internal retries can spend the same total budget on one invocation.
    timeout = ctx.settings.timeout_seconds * (ctx.settings.max_attempts if single else 1)
    try:
        if left is not None:
            timeout = min(timeout, left)
        async with asyncio.timeout(None if step.type == StepType.SUBAGENT else timeout):
            result = await action(attempt)
            if not (step.type == StepType.TOOL_CALL and isinstance(result, ArtifactDraft)):
                result = JSON.validate_python(result)
    except GraphInterrupt:
        lifecycle.end(ctx.run, attempt, A.INTERRUPTED)
        raise
    except asyncio.CancelledError:
        lifecycle.end(ctx.run, attempt, A.UNKNOWN if step.operation_id else A.CANCELLED)
        raise
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, budget.BudgetExceeded) and not step.operation_id:
            lifecycle.end(ctx.run, attempt, A.FAILED, error=error)
            raise
        if step.operation_id:
            lifecycle.end(ctx.run, attempt, A.UNKNOWN, error=error)
            raise UncertainWrite(step.id) from exc
        try:
            left = budget.remaining(ctx.run)
            if (
                isinstance(exc, TRANSIENT)
                and left is not None
                and left <= ctx.settings.retry_delay * 2 ** (info.node_attempt - 1)
            ):
                raise budget.BudgetExceeded("Insufficient time budget for retry")
        except budget.BudgetExceeded as exhausted:
            lifecycle.end(ctx.run, attempt, A.TIMED_OUT, error=str(exhausted))
            raise exhausted from exc
        retry = (
            not single
            and isinstance(exc, TRANSIENT)
            and info.node_attempt < ctx.settings.max_attempts
        )
        status = A.TIMED_OUT if isinstance(exc, TimeoutError) else A.FAILED
        if single and isinstance(exc, TRANSIENT):
            message = (
                f"模型调用超时（{timeout:g} 秒），请检查网络与模型服务"
                if isinstance(exc, TimeoutError)
                else "模型服务连接失败，请检查网络与模型配置"
            )
            lifecycle.end(ctx.run, attempt, status, error=message)
            raise ModelError(message) from exc
        lifecycle.end(ctx.run, attempt, status, error=error, retry=retry)
        raise
    return lifecycle.end(ctx.run, attempt, A.SUCCEEDED, output=result)


async def decide(state: State, runtime: Runtime[Context]):
    ctx = runtime.context
    n = state["round_no"] + 1
    if n > ctx.settings.max_rounds:
        raise RuntimeError("Decision round limit exceeded")
    local = (
        isinstance(ctx.agent, ModelAgent)
        and isinstance(ctx.agent.provider, LocalDecisions)
        and ctx.agent.provider.is_local_decision(n)
    )
    step = ctx.lifecycle.plan(
        ctx.run,
        f"{n}:model",
        StepType.LOCAL_DECISION if local else StepType.MODEL_CALL,
        ctx.task.agent,
        {"round": n},
        state.get("batch", []),
    )

    async def call(attempt):
        agent = ctx.agent
        if isinstance(agent, ModelAgent):
            active = set(active_skills(state["observations"]))
            prompt = build_context(
                agent,
                ctx.task.input,
                ctx.lifecycle.repo.history(ctx.run),
                state["observations"],
                memories=ctx.run.memory_snapshot,
                attachments=[
                    ctx.lifecycle.repo.get(Artifact, key) for key in ctx.task.input_artifact_ids
                ],
            )
            ctx.lifecycle.context_built(
                ctx.run,
                attempt,
                model=agent.spec.model.name,
                active_skills=sorted(active),
                memory_items=prompt.memory_items,
                dropped_memories=prompt.dropped_memories,
                estimated_tokens=prompt.estimated_tokens,
                history_turns=prompt.history_turns,
                tool_rounds=prompt.tool_rounds,
                dropped_turns=prompt.dropped_turns,
                dropped_rounds=prompt.dropped_rounds,
            )

            def recorded(provider):
                return budget.RecordedProvider(
                    provider,
                    ctx.lifecycle,
                    ctx.run,
                    attempt,
                    ctx.supervisor.runtime.observability.prices,
                    ctx.settings.capture_model_inputs,
                )

            provider = agent.provider
            if isinstance(provider, EmployeeProvider):
                if provider.provider is not None:
                    provider = EmployeeProvider(provider.profile, recorded(provider.provider))
            elif not local:
                provider = recorded(provider)
            response = ModelResponse.model_validate(await provider.generate(prompt.request))
            decision = agent.validate(response.decision, round_no=n, active=active)
        else:
            decision = Decision.model_validate(
                await agent.decide(ctx.task.input, state["observations"])
            )
            decision = Decision(
                answer=decision.answer,
                actions=[
                    action.model_copy(
                        update={
                            "arguments": agent.tools[action.tool].validate(
                                action.tool, action.arguments
                            )
                        }
                    )
                    for action in decision.actions
                ],
            )
        return Decision.model_validate(decision).model_dump(mode="json")

    result = await tracked(runtime, step, call)
    return {"round_no": n, "decision": result, "answer": result["answer"], "plan_id": step.id}


async def prepare(state: State, runtime: Runtime[Context]):
    ctx = runtime.context
    budget.check(ctx.lifecycle.repo, ctx.run)
    actions = state["decision"]["actions"]
    guard(ctx, state["round_no"], actions)
    tools = [ctx.agent.tools[action["tool"]] for action in actions]
    if len(tools) > 1 and any(tool.write for tool in tools):
        raise ValueError("Schedule each external write in its own decision round")
    gate = None
    prefix = state["round_no"]
    parents = [state["plan_id"]]
    if ctx.task.read_fixtures is not None and any(
        tool.source in ("orchestration", "skill") for tool in tools
    ):
        raise PermissionError("Recorded cases cannot delegate or load executable skills")
    if ctx.supervisor.authorize(ctx.run, ctx.task, prefix, actions):
        gate = ctx.lifecycle.plan(
            ctx.run, f"{prefix}:approval", StepType.APPROVAL, "approval", actions, parents
        ).id
        parents = [gate]
    batch = [
        ctx.lifecycle.plan(
            ctx.run,
            f"{prefix}:tool:{index}",
            StepType.SUBAGENT
            if tool.source == "orchestration"
            else StepType.SKILL_LOAD
            if tool.source == "skill" and action["tool"] == "load_skill"
            else StepType.TOOL_CALL,
            action["tool"],
            action["arguments"],
            parents,
            write=tool.write,
        ).id
        for index, (action, tool) in enumerate(zip(actions, tools, strict=True))
    ]
    return {"batch": batch, "approval_id": gate, "approved": gate is None}


async def approval(state: State, runtime: Runtime[Context]):
    ctx = runtime.context
    step = ctx.lifecycle.repo.get(Step, state["approval_id"])

    async def ask(_attempt):
        return interrupt({"step_id": step.id, "actions": step.input})

    return {"approved": await tracked(runtime, step, ask)}


def dispatch(state: State):
    if not state["approved"]:
        raise PermissionError("Approval denied")
    return [
        Send(
            "tool",
            {
                "index": index,
                "step_id": key,
                "round": state["round_no"],
                "call_id": action.get("call_id"),
            },
        )
        for index, (key, action) in enumerate(
            zip(state["batch"], state["decision"]["actions"], strict=True)
        )
    ]


async def execute_tool(job: dict, runtime: Runtime[Context]):
    ctx = runtime.context
    step = ctx.lifecycle.repo.get(Step, job["step_id"])

    gated = ctx.supervisor.requires_approval(ctx.run, step.name)
    gate = ctx.lifecycle.repo.get(Step, step.depends_on[0]) if gated else None
    version = None
    if gated and step.status != S.SUCCEEDED:
        budget.check(ctx.lifecycle.repo, ctx.run)
        check_approval(step, gate)
        if step.type != StepType.SUBAGENT or not ctx.lifecycle.repo.child_task(step.id):
            async with budget.before_deadline(ctx.run):
                version = await verify_execution(
                    ctx.agent.tools[step.name],
                    gate,
                    step,
                    job["index"],
                    ctx.settings.timeout_seconds,
                )

    async def call(_attempt):
        if step.type == StepType.SUBAGENT:
            child = await ctx.supervisor.delegate(step)
            if child.status == RunStatus.WAITING:
                interrupt({"kind": "subagent", "step_id": step.id, "child_run_id": child.id})
            if not child.finished_at:
                raise RuntimeError("Child run has not finished")
            return ctx.supervisor.result(child)
        repo = ctx.lifecycle.repo
        if ctx.task.read_fixtures is not None:
            return fixture_result(repo, ctx.task.read_fixtures, step)
        context = ToolContext(
            ctx.task.workspace_id,
            ctx.task.session_id,
            ctx.task.id,
            ctx.run.id,
            step.id,
            tuple(repo.get(Artifact, key) for key in ctx.task.input_artifact_ids),
            repo.read_artifact,
            approved_version=version,
        )
        token = _current.set(context)
        try:
            return await execute(ctx.agent.tools, step, gate, require_approval=gated)
        finally:
            _current.reset(token)

    output = await tracked(runtime, step, call)
    observation = {"tool": step.name, "arguments": step.input, "result": output}
    if step.type == StepType.SKILL_LOAD:
        observation["skill_instructions"] = output["instructions"]
        observation["result"] = {"name": output["name"], "resources": output["resources"]}
    if isinstance(ctx.agent, ModelAgent):
        observation.update(round=job["round"], call_id=job["call_id"])
    return {"observations": [observation]}


def build_graph(checkpointer, settings: Settings):
    retry = RetryPolicy(
        max_attempts=settings.max_attempts,
        initial_interval=settings.retry_delay,
        jitter=False,
        retry_on=TRANSIENT,
    )
    graph = StateGraph(State, context_schema=Context)
    graph.add_node("decide", decide, retry_policy=retry)
    graph.add_node("prepare", prepare)
    graph.add_node("approval", approval)
    graph.add_node("tool", execute_tool, retry_policy=retry)
    graph.add_edge(START, "decide")
    graph.add_conditional_edges("decide", lambda s: END if s["answer"] else "prepare")
    graph.add_conditional_edges(
        "prepare", lambda s: "approval" if s["approval_id"] else dispatch(s)
    )
    graph.add_conditional_edges("approval", dispatch)
    graph.add_edge("tool", "decide")
    return graph.compile(checkpointer=checkpointer)
