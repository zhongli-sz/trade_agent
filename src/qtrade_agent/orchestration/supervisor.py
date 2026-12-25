"""Runtime-owned delegation. A parent Step is the durable identity of one child."""

from __future__ import annotations

from typing import TYPE_CHECKING

from qtrade_agent.domain.models import (
    Artifact,
    Run,
    RunStatus,
    Step,
    StepStatus,
    StepType,
    Task,
    WaitingReason,
)
from qtrade_agent.governance.policy import Governance, PolicyViolation
from qtrade_agent.orchestration.contracts import AgentMessage

if TYPE_CHECKING:
    from qtrade_agent.kernel.runtime import AgentRuntime


class Supervisor:
    def __init__(self, runtime: AgentRuntime, policy: Governance):
        self.runtime = runtime
        self.repo = runtime.repo
        self.policy = policy
        for name, agent in runtime.agents.items():
            missing = set(agent.subagents) - runtime.agents.keys()
            if missing:
                raise ValueError(f"Unknown subagents of {name}: {sorted(missing)}")

    def snapshots(self, name: str) -> dict:
        """Freeze the reachable role definitions even before a child has started."""
        found = {}
        todo = list(self.runtime.agents[name].subagents)
        while todo:
            target = todo.pop()
            if target != name and target not in found:
                agent = self.runtime.agents[target]
                found[target] = agent.snapshot()
                todo.extend(agent.subagents)
        return found

    def ancestors(self, run: Run):
        while run.parent_run_id:
            run = self.repo.get(Run, run.parent_run_id)
            yield run

    def _lineage(self, run: Run) -> list[str]:
        return [self.repo.get(Task, r.task_id).agent for r in (run, *self.ancestors(run))]

    def requires_approval(self, run: Run, name: str) -> bool:
        lineage = self._lineage(run)
        tool = self.runtime.agents[lineage[0]].tools[name]
        gated = tool.gated
        for rule in [self.policy, *(self.runtime.agents[a].permissions for a in lineage)]:
            if name in rule.deny_tools or (tool.write and not rule.allow_writes):
                raise PolicyViolation(f"Tool denied by policy: {name}")
            gated |= name in rule.require_approval
        return gated

    def _attachments(self, run: Run, task: Task) -> set[str]:
        allowed = set(task.input_artifact_ids)
        produced = self.repo.get(Run, run.id).artifact_ids
        for step in self.repo.list(Step, run.id):
            if step.status != StepStatus.SUCCEEDED:
                continue
            if step.type == StepType.SUBAGENT:
                allowed.update(item["artifact_id"] for item in step.output["artifacts"])
            elif step.type == StepType.TOOL_CALL and isinstance(step.output, dict):
                key = step.output.get("artifact_id")
                if key in produced:
                    allowed.add(key)
        return allowed

    def authorize(self, run: Run, task: Task, round_no: int, actions: list[dict]) -> bool:
        """Preflight the entire round before creating any executable step."""
        names = [a["tool"] for a in actions]
        details = {"tools": names, "round": round_no}
        lifecycle = self.runtime.lifecycle
        try:
            gated = [self.requires_approval(run, name) for name in names]
            if task.evaluation_id and any(gated):
                raise PolicyViolation("Evaluations cannot execute writes or approval-gated actions")
            role = self.runtime.agents[task.agent]
            delegated = [
                a["arguments"] for a in actions if role.tools[a["tool"]].source == "orchestration"
            ]
            if delegated or self.policy.max_tool_calls is not None:
                counts = self.repo.action_counts(run.root_run_id or run.id, run.id, round_no)
            if delegated:
                if len(delegated) != len(actions):
                    raise PolicyViolation("Separate delegation and local tool rounds")
                if len(delegated) > self.policy.max_parallel:
                    raise PolicyViolation("Parallel delegation limit exceeded")
                if counts.get(StepType.SUBAGENT, 0) + len(delegated) > self.policy.max_children:
                    raise PolicyViolation("Run tree delegation budget exceeded")
                lineage = self._lineage(run)
                if len(lineage) > self.policy.max_depth:
                    raise PolicyViolation("Delegation depth exceeded")
                allowed = self._attachments(run, task)
                for request in delegated:
                    target = request["agent"]
                    if (
                        target not in role.subagents
                        or target in self.policy.deny_agents
                        or any(
                            target in self.runtime.agents[n].permissions.deny_agents
                            for n in lineage
                        )
                    ):
                        raise PolicyViolation(f"Delegation denied: {target}")
                    if target in lineage:
                        raise PolicyViolation("Recursive delegation denied")
                    if not set(request["artifact_ids"]) <= allowed:
                        raise PolicyViolation("Cannot forward unowned artifacts")
            elif self.policy.max_tool_calls is not None:
                used = counts.get(StepType.TOOL_CALL, 0) + counts.get(StepType.SKILL_LOAD, 0)
                if used + len(actions) > self.policy.max_tool_calls:
                    raise PolicyViolation("Run tree tool budget exceeded")
        except PolicyViolation as exc:
            with lifecycle.atomic():
                lifecycle.emit("policy.denied", task, run, reason=str(exc), **details)
            raise
        with lifecycle.atomic():
            lifecycle.emit("policy.evaluated", task, run, approval=any(gated), **details)
        return any(gated)

    async def delegate(self, step: Step) -> Run:
        runs = self.runtime.runs
        request = step.input
        child_task = self.repo.child_task(step.id)
        if child_task is None:
            parent = self.repo.get(Run, step.run_id)
            child_task = self.runtime.lifecycle.create(
                request["agent"],
                request["task"],
                workspace_id=parent.workspace_id,
                input_artifact_ids=tuple(request["artifact_ids"]),
                parent_step=step,
            )
        if not child_task.latest_run_id:
            child = runs.enqueue(child_task.id, rerun=False, delegated=True)
        else:
            child = self.repo.get(Run, child_task.latest_run_id)
            await runs._recover_child(child)
        return await runs.wait(child.id)

    def result(self, child: Run) -> dict:
        task = self.repo.get(Task, child.task_id)
        return {
            "agent": task.agent,
            "task_id": task.id,
            "run_id": child.id,
            "status": child.status.value,
            "output": child.output,
            "artifacts": [
                self.repo.get(Artifact, key).reference()
                for key in child.artifact_ids
                if child.status == RunStatus.SUCCEEDED
            ],
        }

    def descendants(self, run_id: str) -> list[Run]:
        children = self.repo.children(run_id)
        return [item for child in children for item in (child, *self.descendants(child.id))]

    async def children(self, run_id: str) -> list[Run]:
        return self.repo.children(run_id)

    async def pending(self, run_id: str) -> list[Run]:
        return [
            r
            for r in (self.repo.get(Run, run_id), *self.descendants(run_id))
            if r.status == RunStatus.WAITING and r.waiting_reason != WaitingReason.SUBAGENT
        ]

    async def messages(self, run_id: str) -> list[AgentMessage]:
        """Project request/reply pairs for one supervisor, without copying private traces."""
        run = self.repo.get(Run, run_id)
        sender = self.repo.get(Task, run.task_id).agent
        messages = []
        for child in self.repo.children(run_id):
            task = self.repo.get(Task, child.task_id)
            fields = {
                "parent_run_id": run_id,
                "child_run_id": child.id,
                "step_id": child.parent_step_id,
            }
            messages.append(
                AgentMessage(
                    **fields,
                    id=task.id,
                    kind="request",
                    sender=sender,
                    recipient=task.agent,
                    content=task.input,
                    artifact_ids=task.input_artifact_ids,
                    created_at=task.created_at,
                )
            )
            if child.finished_at:
                messages.append(
                    AgentMessage(
                        **fields,
                        id=child.id,
                        kind="result",
                        sender=task.agent,
                        recipient=sender,
                        content=child.output or "",
                        status=child.status.value,
                        artifact_ids=child.artifact_ids
                        if child.status == RunStatus.SUCCEEDED
                        else (),
                        created_at=child.finished_at,
                    )
                )
        return sorted(messages, key=lambda m: m.created_at)
