"""Read-only reproduction. No graph, agent, tool registry or model provider is available here."""

import json

from pydantic import BaseModel, JsonValue

from qtrade_agent.domain.models import Attempt, Run, RunStatus, Step, StepStatus, StepType, Task
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.persistence.requests import fingerprint
from qtrade_agent.persistence.sqlite import Repository


class Recording(BaseModel):
    run_id: str
    step_id: str
    attempt_id: str
    request: dict[str, JsonValue]
    response: dict[str, JsonValue] | None


class Frame(BaseModel):
    step_id: str
    sequence: int
    name: str
    type: StepType
    status: StepStatus
    input: JsonValue
    output: JsonValue
    recording_ids: list[str]


class Replay(BaseModel):
    run_id: str
    status: RunStatus
    frames: list[Frame]
    output: str | None
    stopped_at: str | None
    reason: str | None


def recording(repo: Repository, run_id: str, attempt_id: str) -> Recording:
    row = repo.db.execute(
        "SELECT request,response FROM model_calls WHERE run_id=? AND attempt_id=? AND request IS NOT NULL",
        (run_id, attempt_id),
    ).fetchone()
    if not row:
        raise KeyError("Model input not recorded")
    attempt = repo.get(Attempt, attempt_id)
    return Recording(
        run_id=run_id,
        step_id=attempt.step_id,
        attempt_id=attempt_id,
        request=json.loads(row[0]),
        response=json.loads(row[1]) if row[1] else None,
    )


def verify_turn(saved: Recording, step: Step, history: list[tuple[dict, Step]], employee: bool):
    """Match the provider's actual tool messages against recorded successful actions."""
    if not saved.response:
        return "missing_response"
    # Employees apply a separate output contract to the provider's raw decision.
    decision = saved.response["decision"]
    if not employee and decision["answer"] != step.output["answer"]:
        return "answer_mismatch"
    actions = step.output["actions"]
    if len(decision["actions"]) != len(actions):
        return "decision_mismatch"
    for raw, bound in zip(decision["actions"], actions, strict=True):
        if raw["tool"] != bound["tool"] or (raw["call_id"] and raw["call_id"] != bound["call_id"]):
            return "decision_mismatch"
    messages = [m for m in saved.request["messages"] if m["role"] == "tool"]
    if len(messages) > len(history):
        return "missing_result"
    # Context trimming retains a suffix of complete tool batches. The employee
    # renderer can fold deterministic reads into the business prompt.
    for msg, (action, tool) in zip(reversed(messages), reversed(history), strict=False):
        if msg["tool_call_id"] != action["call_id"]:
            return "call_id_mismatch"
        result = tool.output
        if tool.type == StepType.SKILL_LOAD:
            result = {k: result[k] for k in ("name", "resources")}
        if fingerprint(json.loads(msg["content"])) != fingerprint(result):
            return "tool_result_mismatch"
    return None


def replay(repo: Repository, run_id: str, from_step_id: str | None = None) -> Replay:
    run = repo.get(Run, run_id)
    if not run.finished_at:
        raise LifecycleError("Only terminal runs can be replayed")
    steps = repo.list(Step, run_id)
    if from_step_id is not None and not any(s.id == from_step_id for s in steps):
        raise KeyError(from_step_id)
    # Rebuild the prefix even when starting at an intermediate step. A saved output
    # is valid only for its original action, dependencies and (if gated) approval.
    employee = repo.get(Task, run.task_id).agent.startswith("employee.")
    history = []
    frames = []
    completed = set()
    pending = []
    final = None
    active = from_step_id is None
    stopped = reason = None
    for step in steps:
        active |= step.id == from_step_id
        calls = repo.db.execute(
            """SELECT m.attempt_id,m.request IS NOT NULL FROM model_calls m
               JOIN attempts a ON a.id=m.attempt_id WHERE m.run_id=? AND a.parent=?
               ORDER BY a.ordinal""",
            (run_id, step.id),
        ).fetchall()
        if not set(step.depends_on) <= completed:
            stopped, reason = step.id, "missing_dependency"
            break
        if step.type in (StepType.MODEL_CALL, StepType.LOCAL_DECISION):
            if pending:
                stopped, reason = step.id, "missing_result"
                break
            if (
                not calls
                and step.type == StepType.MODEL_CALL
                and "spec" in run.config_snapshot["agent"]
                and not employee
                and step.status == StepStatus.SUCCEEDED
            ):
                stopped, reason = step.id, "input_not_recorded"
                break
            if any(not captured for _, captured in calls):
                stopped, reason = step.id, "input_not_recorded"
                break
            if step.status == StepStatus.SUCCEEDED:
                if not isinstance(step.output, dict) or "actions" not in step.output:
                    stopped, reason = step.id, "missing_decision"
                    break
                if calls:
                    snapshot = recording(repo, run.id, calls[-1][0])
                    if issue := verify_turn(snapshot, step, history, employee):
                        stopped, reason = step.id, issue
                        break
                pending = list(step.output["actions"])
                final = step.output["answer"]
        elif step.type == StepType.APPROVAL:
            if fingerprint(step.input) != fingerprint(pending):
                stopped, reason = step.id, "approval_mismatch"
                break
        else:
            action = pending.pop(0) if pending else None
            if (
                not action
                or action["tool"] != step.name
                or fingerprint(action["arguments"]) != fingerprint(step.input)
            ):
                stopped, reason = step.id, "action_mismatch"
                break
            history.append((action, step))
        if active:
            frames.append(
                Frame(
                    step_id=step.id,
                    sequence=step.sequence,
                    name=step.name,
                    type=step.type,
                    status=step.status,
                    input=step.input,
                    output=step.output,
                    recording_ids=[key for key, captured in calls if captured],
                )
            )
        if step.status != StepStatus.SUCCEEDED:
            stopped, reason = step.id, step.status.value
            break
        if step.type == StepType.APPROVAL and step.output is not True:
            stopped, reason = step.id, "approval_denied"
            break
        completed.add(step.id)
    if not reason:
        if run.status != RunStatus.SUCCEEDED:
            reason = run.error or run.status.value
        elif pending or final is None or final != run.output:
            reason = "incomplete_recording"
    return Replay(
        run_id=run_id,
        status=run.status,
        frames=frames,
        output=None if reason else final,
        stopped_at=stopped,
        reason=reason,
    )
