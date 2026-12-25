"""Offline demonstration of parallel reads, a retry and one approval."""

import asyncio
from collections import Counter

from qtrade_agent import Action, Agent, AgentRuntime, Decision, RunStatus, Tool, WaitingReason


async def main():
    calls = Counter()

    async def decide(question, observations):
        if not observations:
            return Decision(
                actions=[Action(tool="quote", arguments={"symbol": name}) for name in ("A", "B")]
            )
        if len(observations) == 2:
            total = sum(item["result"] for item in observations)
            return Decision(actions=[Action(tool="draft", arguments={"total": total})])
        return Decision(answer=observations[-1]["result"])

    async def quote(arguments, operation_id):
        name = arguments["symbol"]
        calls[name] += 1
        if name == "B" and calls[name] == 1:
            raise TimeoutError("模拟行情超时")
        return {"A": 12, "B": 18}[name]

    async def draft(arguments, operation_id):
        return f"两条模拟报价合计 {arguments['total']}，草稿已生成。"

    agent = Agent(decide, {"quote": Tool(quote), "draft": Tool(draft, requires_approval=True)})
    async with AgentRuntime.open(".qtrade/demo", {"demo": agent}) as rt:
        task = await rt.tasks.create("demo", "汇总两条模拟报价并生成草稿")
        run = await rt.runs.start(task.id)
        print(f"Run {run.id}")
        cursor = 0
        while True:
            async for event in rt.runs.stream(run.id, after=cursor):
                cursor = event.sequence
                details = event.payload.get("name") or event.payload.get("reason", "")
                print(f"{cursor:>4}  {event.event_type:<24} {details}")
            run = await rt.runs.wait(run.id)
            if run.waiting_reason != WaitingReason.APPROVAL:
                break
            # Only the local demo auto-approves its own in-memory draft.
            print("演示审批通过", run.waiting_payload["actions"])
            await rt.runs.resume(
                run.id, interrupt_id=run.waiting_payload["interrupt_id"], approved=True
            )
        if run.status != RunStatus.SUCCEEDED:
            raise RuntimeError(run.error or run.status)
        print(run.output)
        for step in await rt.steps.list(run.id):
            attempts = await rt.attempts.list(step.id)
            summary = " → ".join(f"{item.reason}/{item.status}" for item in attempts)
            print(f"Step {step.sequence}  {step.name:<10} {summary}")


if __name__ == "__main__":
    asyncio.run(main())
