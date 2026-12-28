"""Run the analyst role with a skill, MCP reads and a local tool."""

import argparse
import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from pydantic import BaseModel

from qtrade_agent import (
    Action,
    AgentRuntime,
    AgentSpec,
    Decision,
    MCPClientManager,
    ModelRequest,
    ModelResponse,
    ModelSpec,
    RunStatus,
    SkillRegistry,
    ToolRegistry,
    build_agent,
)

ROOT = Path(__file__).resolve().parents[1]


class Pair(BaseModel):
    a: int
    b: int


class OfflineProvider:
    async def generate(self, request: ModelRequest) -> ModelResponse:
        results = [json.loads(m["content"]) for m in request.messages if m["role"] == "tool"]
        if not results:
            actions = [Action(tool="load_skill", arguments={"name": "sample-comparison"})]
        elif len(results) == 1:
            skill = results[0]
            actions = [
                Action(
                    tool="read_skill_resource",
                    arguments={"name": skill["name"], "path": skill["resources"][0]},
                )
            ]
        elif len(results) == 2:
            actions = [
                Action(tool="demo__sample_lookup", arguments={"symbol": symbol})
                for symbol in ("A", "B")
            ]
        else:
            samples = {row["symbol"].lower(): row["value"] for row in results[2:4]}
            if len(results) == 4:
                actions = [Action(tool="difference", arguments=samples)]
            else:
                answer = f"本地 samples MCP 模拟数据 A={samples['a']}，B={samples['b']}，B−A={results[4]}。"
                return ModelResponse(decision=Decision(answer=answer))
        return ModelResponse(decision=Decision(actions=actions))


@asynccontextmanager
async def sample_capabilities():
    tools = ToolRegistry()

    @tools.tool("difference", args_schema=Pair, description="计算 B 减 A")
    async def difference(args, operation_id):
        return args["b"] - args["a"]

    skills = SkillRegistry.discover(ROOT / "skills")
    async with MCPClientManager(tools) as clients:
        await clients.connect_stdio(
            "demo",
            command=sys.executable,
            args=[str(ROOT / "examples/sample_mcp.py")],
            read_only={"sample.lookup"},
        )
        # The deliberate failure fixture is only useful to MCP transport tests.
        tools.unregister("demo__broken")
        yield tools, skills


async def main(offline: bool = False):
    spec = AgentSpec.load(ROOT / "agents/analyst/agent.yaml")
    if offline:
        model = ModelSpec(
            provider="offline", name="demo", max_output_tokens=spec.model.max_output_tokens
        )
        spec = spec.model_copy(update={"model": model})
    providers = {"offline": OfflineProvider()} if spec.model.provider == "offline" else None
    async with sample_capabilities() as (tools, skills):
        agent = build_agent(spec, providers=providers, tools=tools, skills=skills)
        async with AgentRuntime.open(".qtrade/capabilities", {spec.name: agent}) as rt:
            task = await rt.tasks.create(spec.name, "比较样本 A 和 B")
            run = await rt.runs.start(task.id)
            async for event in rt.runs.stream(run.id):
                if event.event_type in ("step.created", "skill.loaded"):
                    print(event.event_type, event.payload["name"])
            result = await rt.runs.wait(run.id)
            if result.status != RunStatus.SUCCEEDED:
                raise RuntimeError(result.error or result.status)
            print(result.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="默认使用分析员 agent.yaml 中的模型配置")
    parser.add_argument("--offline", action="store_true", help="使用离线模拟")
    asyncio.run(main(parser.parse_args().offline))
