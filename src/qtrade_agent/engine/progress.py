"""Guard the next dispatch using only completed, durable observations."""

from collections import defaultdict

from qtrade_agent.domain.models import Step, StepStatus, StepType
from qtrade_agent.persistence.requests import fingerprint


class LoopDetected(RuntimeError):
    pass


def evidence(name, output, kind):
    if kind == StepType.SUBAGENT and isinstance(output, dict):
        output = [
            output.get("status"),
            output.get("output"),
            [a.get("sha256") for a in output.get("artifacts", [])],
        ]
    elif isinstance(output, dict) and "artifact_id" in output and "sha256" in output:
        output = [output.get("name"), output["sha256"]]
    return fingerprint([name, output])


def guard(ctx, round_no, actions):
    repeated = ctx.settings.max_repeated_calls
    stagnant = ctx.settings.max_stagnant_rounds
    if not (repeated or stagnant) or round_no <= min(n for n in (repeated, stagnant) if n):
        return
    # Ignore generated IDs, ordering within a parallel batch and the current
    # partially planned round on recovery. Node retries are not new decisions.
    rounds = defaultdict(list)
    for step in ctx.lifecycle.repo.list(Step, ctx.run.id):
        if step.type not in (StepType.TOOL_CALL, StepType.SUBAGENT, StepType.SKILL_LOAD):
            continue
        number = int(step.id.split(":")[1])
        if number < round_no and step.status == StepStatus.SUCCEEDED:
            rounds[number].append(step)
    seen = set()
    idle = 0
    signatures = []
    for number in sorted(rounds):
        results = set()
        calls = []
        for step in rounds[number]:
            result = evidence(step.name, step.output, step.type)
            results.add(result)
            calls.append((fingerprint([step.name, step.input]), result))
        idle = 0 if results - seen else idle + 1
        seen.update(results)
        signatures.append(sorted(calls))

    reason = None
    if repeated and len(signatures) >= repeated:
        previous = signatures[-1]
        proposed = sorted(fingerprint([a["tool"], a["arguments"]]) for a in actions)
        if proposed == [c[0] for c in previous] and all(
            group == previous for group in signatures[-repeated:]
        ):
            reason = "repeated_calls"
    if not reason and stagnant and idle >= stagnant:
        reason = "no_progress"
    if reason:
        with ctx.lifecycle.atomic():
            ctx.lifecycle.emit(
                "loop.stopped",
                ctx.task,
                ctx.run,
                reason=reason,
                round=round_no,
                stagnant_rounds=idle,
            )
        raise LoopDetected(f"Stopped before round {round_no}: {reason}")
