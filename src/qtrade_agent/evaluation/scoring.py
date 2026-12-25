"""Scoring uses the entire child tree. There is no model call in the evaluator."""

from collections import Counter, defaultdict
from math import ceil

from qtrade_agent.domain.models import RunStatus, Step, StepStatus, StepType
from qtrade_agent.evaluation.models import (
    CaseResult,
    Comparison,
    Count,
    Dataset,
    EvalCase,
    Evaluation,
    Report,
    Summary,
)


def score(rt, case: EvalCase, root) -> CaseResult:
    runs = [root, *rt.supervisor.descendants(root.id)]
    broken = next((r for r in runs if r.status != RunStatus.SUCCEEDED), None)
    tools = [
        s
        for r in runs
        for s in rt.repo.list(Step, r.id)
        if s.type in (StepType.TOOL_CALL, StepType.SKILL_LOAD)
    ]
    executed = [s.name for s in tools if s.status == StepStatus.SUCCEEDED]
    attempted = [s.name for s in tools]
    elapsed = round((root.finished_at - root.created_at).total_seconds() * 1000, 3)
    usage = rt.observability.usage(root.id)
    tokens = (
        usage.input_tokens + usage.output_tokens
        if usage.calls and not usage.missing_usage
        else None
    )
    output = root.output or ""
    exp = case.expect
    checks = {}
    if exp.exact is not None:
        checks["exact"] = output == exp.exact
    if exp.contains:
        checks["contains"] = all(phrase in output for phrase in exp.contains)
    if exp.excludes:
        checks["excludes"] = all(phrase not in output for phrase in exp.excludes)
    if exp.required_tools:
        checks["required_tools"] = set(exp.required_tools).issubset(executed)
    if exp.forbidden_tools:
        checks["forbidden_tools"] = not set(exp.forbidden_tools).intersection(attempted)
    if exp.max_tokens is not None:
        checks["max_tokens"] = tokens is not None and tokens <= exp.max_tokens
    if exp.max_duration_ms is not None:
        checks["max_duration_ms"] = elapsed <= exp.max_duration_ms
    return CaseResult(
        case_id=case.id,
        run_id=root.id,
        status="error" if broken else "passed" if all(checks.values()) else "failed",
        checks=checks if not broken else {},
        output=root.output,
        error=(broken.error or str(broken.status)) if broken else None,
        tools=tuple(attempted),
        duration_ms=elapsed,
        tokens=tokens,
        cost_usd=usage.estimated_cost_usd if usage.calls else None,
    )


def _total(values):
    return sum(values) if values and None not in values else None


def _delta(current, previous):
    return None if current is None or previous is None else current - previous


def summarize(job: Evaluation, dataset: Dataset, baseline: Evaluation | None = None) -> Report:
    rows = job.results
    tags = defaultdict(list)
    by_id = {c.id: c for c in dataset.spec.cases}
    failures = Counter()
    counts = Counter(row.status for row in rows)
    for row in rows:
        for tag in set(by_id[row.case_id].tags):
            tags[tag].append(row.status == "passed")
        if row.status == "error":
            failures["execution"] += 1
        failures.update(k for k, v in row.checks.items() if not v)
    rate = counts["passed"] / len(rows) if rows else None
    p95 = sorted(row.duration_ms for row in rows)[ceil(0.95 * len(rows)) - 1] if rows else None
    tokens = _total([row.tokens for row in rows])
    cost = _total([row.cost_usd for row in rows])
    diff = None
    gate = None
    if job.status == "completed":
        gate = rate >= job.min_pass_rate and not counts["error"]
        if baseline:
            old = summarize(baseline, dataset).summary
            passed = {row.case_id for row in baseline.results if row.status == "passed"}
            diff = Comparison(
                baseline_id=baseline.id,
                regressions=[
                    r.case_id for r in rows if r.case_id in passed and r.status != "passed"
                ],
                improvements=[
                    r.case_id for r in rows if r.case_id not in passed and r.status == "passed"
                ],
                pass_rate_delta=rate - old.pass_rate,
                token_delta=_delta(tokens, old.tokens),
                cost_delta_usd=_delta(cost, old.cost_usd),
                p95_delta_ms=round(p95 - old.p95_ms, 3),
            )
            gate = gate and not diff.regressions
    return Report(
        evaluation=job,
        summary=Summary(
            passed=counts["passed"],
            failed=counts["failed"],
            errors=counts["error"],
            pass_rate=rate,
            p95_ms=p95,
            tokens=tokens,
            cost_usd=cost,
            tags={k: Count(passed=sum(v), total=len(v)) for k, v in tags.items()},
            failures=dict(failures),
            comparison=diff,
            gate_passed=gate,
        ),
    )
