"""Evaluate the stored contract before committing success, including checkpoint recovery."""

import json

from qtrade_agent.domain.models import Artifact, Run, RunStatus, Step, StepStatus, StepType
from qtrade_agent.persistence.sqlite import Repository


def check_result(repo: Repository, run: Run, answer: str) -> tuple[str, ...]:
    steps = [
        s
        for s in repo.list(Step, run.id)
        if s.status == StepStatus.SUCCEEDED and s.type in (StepType.TOOL_CALL, StepType.SKILL_LOAD)
    ]
    tools = {s.name for s in steps}
    required = {name for rule in run.acceptance for name in rule.required_artifacts}
    artifacts = set()
    if required:
        for key in run.artifact_ids:
            try:
                item = repo.get(Artifact, key)
                if item.name in required and item.run_id == run.id:
                    repo.read_artifact(item)
                    artifacts.add(item.name)
            except (KeyError, OSError):
                continue
    fields = {}
    if any(rule.required_fields for rule in run.acceptance):
        try:
            parsed = json.loads(answer)
            if isinstance(parsed, dict):
                fields = parsed
        except (ValueError, RecursionError):
            pass
    failed = []
    for rule in run.acceptance:
        for key in rule.required_fields:
            value = fields.get(key)
            if value is None or (isinstance(value, str) and not value.strip()) or value in ([], {}):
                failed.append(f"field:{key}")
        failed.extend(f"tool:{name}" for name in rule.required_tools if name not in tools)
        failed.extend(
            f"artifact:{name}" for name in rule.required_artifacts if name not in artifacts
        )
        for name, expected in rule.required_receipts.items():
            writes = [s.output for s in steps if s.operation_id and s.name == name]
            if not writes or not all(
                isinstance(receipt, dict)
                and all(
                    type(receipt.get(k)) is type(v) and receipt[k] == v for k, v in expected.items()
                )
                for receipt in writes
            ):
                failed.append(f"receipt:{name}")
        if rule.require_children:
            children = repo.children(run.id)
            if not children or any(c.status != RunStatus.SUCCEEDED for c in children):
                failed.append("children")
    return tuple(dict.fromkeys(failed))
