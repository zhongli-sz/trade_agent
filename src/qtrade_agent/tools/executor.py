"""Final execution boundary shared by callback agents, model agents and MCP."""

from collections.abc import Mapping
from copy import deepcopy

from qtrade_agent.domain.models import Step, StepStatus, StepType
from qtrade_agent.tools.registry import Tool


def check_approval(step: Step, gate: Step | None):
    if (
        gate is None
        or gate.type != StepType.APPROVAL
        or gate.status != StepStatus.SUCCEEDED
        or gate.output is not True
        or gate.run_id != step.run_id
        or step.depends_on != [gate.id]
        or not any(
            item["tool"] == step.name and item["arguments"] == step.input for item in gate.input
        )
    ):
        raise PermissionError("Missing approval for this tool and input")


async def execute(
    tools: Mapping[str, Tool], step: Step, gate: Step | None, *, require_approval: bool = False
):
    tool = tools[step.name]
    if tool.write != bool(step.operation_id):
        raise PermissionError("Tool operation policy changed")
    if tool.gated or require_approval:
        check_approval(step, gate)
    # Validation and default expansion happened before the batch was planned.
    return await tool.handler(deepcopy(step.input), step.operation_id)
