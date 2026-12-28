"""Create reviewable regression drafts and resolve only their recorded reads."""

import json
import re
from copy import deepcopy

from qtrade_agent.domain.models import Run, RunStatus, Step, StepStatus, StepType, Task, ToolFixture
from qtrade_agent.evaluation.models import EvalCase, Evaluation, Expectations
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.persistence.requests import fingerprint
from qtrade_agent.persistence.sqlite import Repository

SENSITIVE = re.compile(
    r"password|passwd|authorization|api[_-]?key|secret|token|cookie|email|phone|mobile|"
    r"密码|密钥|身份证|手机号|邮箱|银行卡|姓名",
    re.IGNORECASE,
)
CREDENTIAL = re.compile(
    r"(?i)(bearer\s+\S+|(?:sk-|qt_emp_)[\w-]+|"
    r"(?:password|passwd|api[_-]?key|secret|token|密码|密钥)\s*[:=：]\s*[^\s,，;]+)"
)
CONTACT = re.compile(r"[\w.+-]+@[\w.-]+\.\w+|(?<!\d)(?:\d{17}[\dxX]|1[3-9]\d{9}|\d{16,19})(?!\d)")
MASK = "[REDACTED]"


def redact(value):
    if isinstance(value, dict):
        return {k: MASK if SENSITIVE.search(k) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                return json.dumps(
                    redact(json.loads(value)), ensure_ascii=False, separators=(",", ":")
                )
            except ValueError:
                pass
        return CONTACT.sub(MASK, CREDENTIAL.sub(MASK, value))
    return value


def from_trace(
    repo: Repository,
    run_id: str,
    expect: Expectations,
    case_id: str | None,
    input: str | None,
    tags: tuple[str, ...],
) -> EvalCase:
    run = repo.get(Run, run_id)
    task = repo.get(Task, run.task_id)
    failed = run.status == RunStatus.FAILED
    if task.evaluation_id:
        job = repo.get(Evaluation, task.evaluation_id)
        failed |= any(r.run_id == run.id and r.status != "passed" for r in job.results)
    if not failed:
        raise LifecycleError("Select a failed run or a failed evaluation case")
    steps = repo.list(Step, run.id)
    fixtures = []
    for step in steps:
        if (
            step.type == StepType.TOOL_CALL
            and step.status == StepStatus.SUCCEEDED
            and not step.operation_id
            and not any(
                repo.get(Step, parent).type == StepType.APPROVAL for parent in step.depends_on
            )
        ):
            fixtures.append(
                ToolFixture(
                    tool=step.name, arguments=redact(step.input), output=redact(step.output)
                )
            )
    agent = run.config_snapshot["agent"]
    return EvalCase(
        id=case_id or f"failure-{run.id}",
        input=redact(input if input is not None else task.input),
        source_run_id=run.id,
        source_agent=task.agent,
        source_version=agent.get("spec", agent).get("version"),
        tags=tags or ("regression",),
        expect=expect,
        read_fixtures=tuple(fixtures),
    )


def fixture_result(repo: Repository, fixtures: tuple[ToolFixture, ...], step: Step):
    # Count earlier plans, never attempts. Duplicate reads can have distinct outcomes.
    signature = fingerprint([step.name, step.input])
    occurrence = sum(
        1
        for s in repo.list(Step, step.run_id)
        if s.sequence < step.sequence
        and s.type == StepType.TOOL_CALL
        and fingerprint([s.name, s.input]) == signature
    )
    matches = [f for f in fixtures if fingerprint([f.tool, f.arguments]) == signature]
    if step.operation_id or occurrence >= len(matches):
        raise LifecycleError("No matching recorded read. Real tool execution is disabled")
    return deepcopy(matches[occurrence].output)
