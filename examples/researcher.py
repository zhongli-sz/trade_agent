"""Use the role's configured model unless a command-line override is supplied."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from qtrade_agent import (
    Action,
    AgentRuntime,
    AgentSpec,
    Decision,
    ModelRequest,
    ModelResponse,
    ModelSpec,
    OpenAICompatibleProvider,
    RunStatus,
    Tool,
    build_agent,
)


class LookupArgs(BaseModel):
    symbol: Literal["A", "B"]


async def lookup_sample(arguments, operation_id):
    return {"value": {"A": 12, "B": 18}[arguments["symbol"]]}


class OfflineProvider:
    async def generate(self, request: ModelRequest) -> ModelResponse:
        results = [json.loads(m["content"]) for m in request.messages if m["role"] == "tool"]
        if not results:
            return ModelResponse(
                decision=Decision(
                    actions=[
                        Action(tool="lookup_sample", arguments={"symbol": symbol})
                        for symbol in ("A", "B")
                    ]
                )
            )
        a, b = [item["value"] for item in results]
        return ModelResponse(
            decision=Decision(
                answer=f"模拟样本 A 为 {a}，B 为 {b}，差值为 {b - a}。来源为 lookup_sample。"
            )
        )


def make_agent(spec: AgentSpec, mode: str | None = None):
    if mode is not None:
        if mode == "codex":
            name = spec.model.name if spec.model.provider == "codex" else "default"
            name = os.getenv("QTRADE_CODEX_MODEL") or name
            model = ModelSpec(
                provider="codex",
                name=name,
                reasoning_effort=spec.model.reasoning_effort,
                max_output_tokens=spec.model.max_output_tokens,
            )
        elif mode in ("chat", "openai"):
            name = os.getenv("QTRADE_MODEL") or (
                spec.model.name if spec.model.provider in ("openai", "openai_compatible") else None
            )
            if not name:
                raise SystemExit(
                    "--live 需要设置 QTRADE_MODEL 和 QTRADE_API_KEY（或在 agent.yaml 配置 openai 模型）。"
                )
            model = ModelSpec(
                provider="openai",
                name=name,
                base_url=os.getenv("QTRADE_BASE_URL") or spec.model.base_url,
                api_key_env=spec.model.api_key_env,
                temperature=spec.model.temperature,
                max_output_tokens=spec.model.max_output_tokens,
            )
        elif mode == "offline":
            model = ModelSpec(
                provider="offline",
                name="example-researcher",
                max_output_tokens=spec.model.max_output_tokens,
            )
        else:
            raise ValueError(f"Unknown mode: {mode}")
        spec = spec.model_copy(update={"model": model})

    providers = None
    if spec.model.provider == "offline":
        providers = {"offline": OfflineProvider()}
    elif spec.model.provider == "chat":
        if not os.getenv("QTRADE_API_KEY"):
            raise SystemExit("chat 需要设置 QTRADE_API_KEY。")
        providers = {
            "chat": OpenAICompatibleProvider(
                api_key=os.environ["QTRADE_API_KEY"],
                base_url=spec.model.base_url or os.getenv("QTRADE_BASE_URL", "https://api.openai.com/v1"),
            )
        }

    tool = Tool(lookup_sample, description="查询 A 或 B 对应的本地模拟数据", args_schema=LookupArgs)
    try:
        return build_agent(spec, providers=providers, tools={"lookup_sample": tool})
    except ValueError as exc:
        if "API key environment variable" in str(exc):
            raise SystemExit(str(exc)) from None
        raise


async def main(mode: str | None = None):
    spec = AgentSpec.load(Path(__file__).resolve().parents[1] / "agents/researcher/agent.yaml")
    agent = make_agent(spec, mode)
    async with AgentRuntime.open(".qtrade/researcher", {spec.name: agent}) as rt:
        task = await rt.tasks.create(spec.name, "请调用工具查询模拟样本 A 和 B，比较两个数值。")
        run = await rt.runs.start(task.id)
        async for event in rt.runs.stream(run.id):
            if event.event_type in ("context.built", "model.completed", "step.created"):
                print(event.event_type, event.payload)
        result = await rt.runs.wait(run.id)
        if result.status != RunStatus.SUCCEEDED:
            raise RuntimeError(result.error or result.status)
        print(result.output)
        if result.usage:
            print(result.usage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="默认使用研究员 agent.yaml 中的模型配置")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--live", dest="mode", action="store_const", const="chat", help="使用兼容 OpenAI 的 API"
    )
    mode.add_argument(
        "--codex", dest="mode", action="store_const", const="codex", help="使用本机 Codex CLI"
    )
    mode.add_argument(
        "--offline", dest="mode", action="store_const", const="offline", help="使用离线模拟"
    )
    asyncio.run(main(parser.parse_args().mode))
