"""Offline HTTP example. Set QTRADE_API_KEY before starting the server."""

import json
import os
from pathlib import Path

import uvicorn

from qtrade_agent import (
    Action,
    Agent,
    AgentSpec,
    Decision,
    ModelPrice,
    ModelRequest,
    ModelResponse,
    TokenUsage,
    Tool,
    build_agent,
)
from qtrade_agent.service import create_app

if __package__:
    from .capabilities import sample_capabilities
    from .employee_models import employee_models
else:
    from capabilities import sample_capabilities
    from employee_models import employee_models


class OfflineLead:
    """Deterministic provider with illustrative usage, no external calls."""

    async def generate(self, request: ModelRequest) -> ModelResponse:
        if request.messages[-1]["role"] == "tool":
            result = json.loads(request.messages[-1]["content"])
            decision = Decision(answer=result["output"] or f"复核任务状态为 {result['status']}")
        else:
            decision = Decision(actions=[Action.delegate("reviewer", "检查模拟样本")])
        return ModelResponse(
            decision=decision, usage=TokenUsage(input_tokens=100, output_tokens=20)
        )


async def review(question, observations):
    if not observations:
        return Decision(actions=[Action(tool="inspect_samples")])
    return Decision(answer=observations[0]["result"])


async def inspect_samples(arguments, operation_id):
    samples = [10, 13, 16]
    return f"共 {len(samples)} 条模拟样本，首尾差值为 {samples[-1] - samples[0]}"


def build_app():
    key = os.environ.get("QTRADE_API_KEY")
    if not key:
        raise SystemExit("请先设置 QTRADE_API_KEY")
    lead = build_agent(
        AgentSpec(
            name="lead",
            version="1",
            instructions="委派样本复核并汇总结果",
            model={"provider": "offline", "name": "demo"},
            subagents=("reviewer",),
        ),
        providers={"offline": OfflineLead()},
    )
    reviewer = Agent(review, {"inspect_samples": Tool(inspect_samples, requires_approval=True)})
    return create_app(
        Path(os.environ.get("QTRADE_DATA_DIR", ".qtrade/service")),
        {"lead": lead, "reviewer": reviewer},
        api_key=key,
        employee_models=employee_models(),
        employee_capabilities=sample_capabilities
        if os.getenv("QTRADE_SAMPLE_CAPABILITIES") == "1"
        else None,
        console_dir=os.environ.get("QTRADE_CONSOLE_DIR"),
        prices={("offline", "demo"): ModelPrice(input_per_million="1", output_per_million="2")},
    )


if __name__ == "__main__":
    uvicorn.run(build_app(), host="127.0.0.1", port=int(os.environ.get("QTRADE_PORT", "8000")))
