"""Final execution boundary shared by callback agents, model agents and MCP."""

from collections.abc import Mapping
from copy import deepcopy

from qtrade_agent.domain.models import Step, StepStatus, StepType
from qtrade_agent.tools.registry import Tool


async def execute(tools: Mapping[str, Tool], step: Step, gate: Step | None):
    tool = tools[step.name]
    if tool.write != bool(step.operation_id):
        raise PermissionError("Tool operation policy changed")
    if tool.gated and (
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
    # Validation and default expansion happened before the batch was planned.
    return await tool.handler(deepcopy(step.input), step.operation_id)
