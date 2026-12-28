"""Bind an approval to a deadline and the version of each reviewed resource."""

import asyncio
from collections.abc import Mapping
from copy import deepcopy
from datetime import timedelta

from qtrade_agent.domain.models import ApprovalBinding, Step, new_id, now
from qtrade_agent.kernel.lifecycle.transitions import LifecycleError
from qtrade_agent.tools.registry import Tool


async def read_version(tool: Tool, arguments: dict, timeout: float) -> str | None:
    if tool.resource_version is None:
        return None
    try:
        async with asyncio.timeout(timeout):
            version = await tool.resource_version(deepcopy(arguments))
        if not isinstance(version, str) or not version.strip() or len(version) > 512:
            raise ValueError
        return version
    except Exception:  # noqa: BLE001 -- never expose provider errors or bypass approval
        raise LifecycleError("Cannot verify approval resource version") from None


async def review(step: Step, graph_id: str, tools: Mapping[str, Tool], settings) -> ApprovalBinding:
    versions = []
    for item in step.input:
        versions.append(
            await read_version(tools[item["tool"]], item["arguments"], settings.timeout_seconds)
        )
    return ApprovalBinding(
        graph_id=graph_id,
        interrupt_id=new_id(),
        expires_at=now() + timedelta(seconds=settings.approval_ttl_seconds),
        resource_versions=tuple(versions),
    )


def stale(binding: ApprovalBinding | None, current: ApprovalBinding) -> str | None:
    if not binding or now() >= binding.expires_at:
        return "expired"
    if binding.resource_versions != current.resource_versions:
        return "resource_changed"
    return None


async def verify_execution(
    tool: Tool, gate: Step, step: Step, index: int, timeout: float
) -> str | None:
    # Before begin(): a failed precondition cannot be an uncertain external write.
    binding = gate.approval
    if not binding or index >= len(binding.resource_versions):
        raise LifecycleError("Missing approval binding")
    item = gate.input[index]
    if item["tool"] != step.name or item["arguments"] != step.input:
        raise LifecycleError("Approval action mismatch")
    current = await read_version(tool, step.input, timeout)
    if now() >= binding.expires_at or current != binding.resource_versions[index]:
        raise LifecycleError("Approval expired or resource changed before execution")
    return current
