"""An offline, persisted research session followed by reuse in a different session."""

import asyncio
import json
from pathlib import Path

from pydantic import BaseModel

from qtrade_agent import (
    Action,
    AgentRuntime,
    AgentSpec,
    ArtifactDraft,
    Decision,
    ModelRequest,
    ModelResponse,
    RunStatus,
    ToolRegistry,
    build_agent,
    current_tool_context,
)

DATA = Path(".qtrade/research-workspace")


class NoArgs(BaseModel):
    pass


class OfflineProvider:
    async def generate(self, request: ModelRequest) -> ModelResponse:
        last = request.messages[-1]
        if last["role"] == "tool":
            result = json.loads(last["content"])
            if "artifact_id" in result:
                return ModelResponse(decision=Decision(answer=f"已生成 {result['name']}"))
            return ModelResponse(
                decision=Decision(answer=f"从上次报告读取到 {result['rows']} 条模拟记录。")
            )
        name = "count_rows" if "任务附件索引" in last["content"] else "report"
        return ModelResponse(decision=Decision(actions=[Action(tool=name)]))


def analyst():
    tools = ToolRegistry()

    @tools.tool("report", description="生成模拟数据报告", args_schema=NoArgs)
    async def report(args, operation_id):
        return ArtifactDraft("samples.csv", "symbol,value\nA,12\nB,18\n", media_type="text/csv")

    @tools.tool("count_rows", description="仅返回附件的数据行数", args_schema=NoArgs)
    async def count_rows(args, operation_id):
        context = current_tool_context()
        data = context.read_artifact(context.inputs[0].id)
        return {"rows": len(data.decode().splitlines()) - 1}

    spec = AgentSpec(
        name="analyst",
        version="1",
        instructions="分析模拟样本",
        model={"provider": "offline", "name": "example"},
        context={"memory_items": 4, "history_turns": 2},
        tools=tuple(tools),
    )
    return build_agent(spec, providers={"offline": OfflineProvider()}, tools=tools)


async def execute(rt, session, question, attachments=()):
    task = await rt.tasks.create("analyst", question, session.id, input_artifact_ids=attachments)
    run = await rt.runs.start(task.id)
    result = await rt.runs.wait(run.id)
    if result.status != RunStatus.SUCCEEDED:
        raise RuntimeError(result.error or result.status)
    print(session.title, [m.key for m in result.memory_snapshot], result.output)
    return result


async def main():
    async with AgentRuntime.open(DATA, {"analyst": analyst()}) as rt:
        project = await rt.workspaces.create("模拟样本研究")
        first = await rt.sessions.create("初次研究", workspace_id=project.id)
        await rt.memory.put("analyst", "报告格式", "CSV", workspace_id=project.id, pinned=True)
        await rt.memory.put("analyst", "本次范围", "只选择 A、B", session_id=first.id, pinned=True)
        run = await execute(rt, first, "生成样本报告")
        (report_id,) = run.artifact_ids
        await rt.artifacts.checkout(report_id, "reports/samples.csv")
        print("工作文件", await rt.workspaces.files(project.id))

    async with AgentRuntime.open(DATA, {"analyst": analyst()}) as rt:
        second = await rt.sessions.create("复核", workspace_id=project.id)
        await execute(rt, second, "报告有多少条记录？", (report_id,))
        print("初次研究消息数", len(await rt.sessions.messages(first.id)))
        print("工作目录", DATA / "workspaces" / project.id / "files")


if __name__ == "__main__":
    asyncio.run(main())
