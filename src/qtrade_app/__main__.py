"""通过 `uv run --frozen python -m qtrade_app` 启动统一多模型服务或命令行单次提问。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import uvicorn

from qtrade_agent import AgentRuntime, RunStatus
from qtrade_app.server import ROOT, build_app, discover_agents, load_dotenv


async def _run_once(agent_name: str, question: str):
    load_dotenv()
    agents = discover_agents()
    if agent_name not in agents:
        available = ", ".join(sorted(agents)) or "无"
        raise SystemExit(f"角色 '{agent_name}' 不可用。当前已就绪角色: {available}")
    async with AgentRuntime.open(ROOT / ".qtrade/app-cli", {agent_name: agents[agent_name]}) as rt:
        task = await rt.tasks.create(agent_name, question)
        run = await rt.runs.start(task.id)
        async for event in rt.runs.stream(run.id):
            if event.event_type in ("step.created", "model.completed"):
                print(event.event_type, event.payload)
        result = await rt.runs.wait(run.id)
        if result.status != RunStatus.SUCCEEDED:
            raise RuntimeError(result.error or result.status)
        print(f"\n--- {agent_name} 回复 ---")
        print(result.output)
        if result.usage:
            print("\nToken 用量:", result.usage)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="QTrade App 通用多模型服务与 CLI")
    parser.add_argument("--once", metavar="QUESTION", help="命令行单次提问并退出")
    parser.add_argument("--agent", default="deepseek", help="单次提问使用的角色名（默认 deepseek）")
    parser.add_argument("--host", default=os.environ.get("QTRADE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("QTRADE_PORT", "8000")))
    args = parser.parse_args()
    if args.once:
        asyncio.run(_run_once(args.agent, args.once))
    else:
        app = build_app()
        print(f"Web Console: http://{args.host}:{args.port}/console/")
        uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
