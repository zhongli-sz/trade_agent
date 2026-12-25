"""Run two offline checks, then forward one artifact to a reviewer."""

import asyncio
import itertools

from qtrade_agent import (
    Action,
    Agent,
    AgentRuntime,
    ArtifactDraft,
    Decision,
    Governance,
    RunStatus,
    Tool,
    current_tool_context,
)

SAMPLES = (10, 13, 16)


async def supervise(question, observations):
    if not observations:
        return Decision(
            actions=[
                Action.delegate("analyst", "计算最后一个样本与第一个样本的差值，生成报告"),
                Action.delegate("quality", "检查样本数量和缺失值"),
            ]
        )
    results = [entry["result"] for entry in observations]
    for result in results:
        if result["status"] != "succeeded":
            return Decision(answer=f"未通过复核，{result['agent']} 的状态为 {result['status']}")
    if len(results) == 2:
        report = results[0]["artifacts"][0]
        return Decision(
            actions=[
                Action.delegate("reviewer", "独立核对差值", artifact_ids=(report["artifact_id"],))
            ]
        )
    return Decision(answer="。".join(item["output"] for item in results))


async def analyze(question, observations):
    if not observations:
        return Decision(actions=[Action(tool="report")])
    return Decision(answer="已生成差值报告")


async def report(arguments, operation_id):
    return ArtifactDraft("difference.txt", str(SAMPLES[-1] - SAMPLES[0]))


async def quality(question, observations):
    return Decision(answer=f"共 {len(SAMPLES)} 条样本，缺失 {SAMPLES.count(None)} 条")


async def review(question, observations):
    if not observations:
        return Decision(actions=[Action(tool="verify")])
    return Decision(answer=observations[0]["result"])


async def verify(arguments, operation_id):
    context = current_tool_context()
    (attachment,) = context.inputs
    value = int(context.read_artifact(attachment.id))
    expected = sum(b - a for a, b in itertools.pairwise(SAMPLES))
    return f"复核通过，差值为 {value}" if value == expected else "差值不一致"


async def main():
    agents = {
        "lead": Agent(supervise, {}, subagents=("analyst", "quality", "reviewer")),
        "analyst": Agent(analyze, {"report": Tool(report)}),
        "quality": Agent(quality, {}),
        "reviewer": Agent(review, {"verify": Tool(verify)}),
    }
    policy = Governance(max_depth=1, max_parallel=2, max_children=3, max_tool_calls=2)
    async with AgentRuntime.open(".qtrade/supervisor", agents, governance=policy) as rt:
        task = await rt.tasks.create("lead", "分析并复核样本")
        root = await rt.runs.start(task.id)
        done = await rt.runs.wait(root.id)
        for message in await rt.supervisor.messages(root.id):
            print(f"{message.sender} → {message.recipient}  {message.content or message.status}")
        if done.status != RunStatus.SUCCEEDED:
            raise RuntimeError(done.error or done.status)
        print(done.output)


if __name__ == "__main__":
    asyncio.run(main())
