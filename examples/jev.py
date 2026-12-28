"""Run real local decisions and a QTrade role against the Docker service."""

import asyncio
import statistics
import tempfile
import time
from pathlib import Path

from qtrade_agent import (
    AgentRuntime,
    AgentSpec,
    JevProvider,
    JevQuestion,
    ModelSpec,
    RunStatus,
    build_agent,
)
from qtrade_agent.employees.models import Profile
from qtrade_agent.models.jev import MODEL

CASES = [
    ("我只买了一份会员，为什么被扣了两次钱？", "账单与退款"),
    ("升级后只要打开应用就闪退。", "技术支持"),
    ("你们有企业版吗？想了解五十人的报价。", "销售咨询"),
    ("申请退回上个月多收的费用。", "账单与退款"),
    ("重置密码的邮件一直收不到，无法登录。", "技术支持"),
    ("还没有购买，可以先预约一次产品演示吗？", "销售咨询"),
    ("I have been charged twice for one subscription.", "账单与退款"),
    ("The app crashes every time I open it.", "技术支持"),
    ("Can we get a quote for 100 seats?", "销售咨询"),
]


STUDIO_CASES = [
    ("订单显示付款成功了，但我的银行卡上还有一笔重复划款。", "账单与退款"),
    ("退款已经批了五天了，钱什么时候能回到原账户？", "账单与退款"),
    ("麻烦重开一下上个月的增值税专票，抬头写错了。", "账单与退款"),
    ("上传附件时总是弹出 500，换了浏览器也一样。", "技术支持"),
    ("我在手机上改的内容没有同步到电脑上，请帮忙排查。", "技术支持"),
    ("忘了密码，点找回密码一直跳回首页。", "技术支持"),
    ("想给公司买二十套账号，年付多少钱？", "销售咨询"),
    ("正在选型，能让商务同事联系我聊一下方案吗？", "销售咨询"),
    ("正式签合同前，能给团队开一周的试用权限吗？", "销售咨询"),
]


async def check_employee(provider):
    template = Path(__file__).resolve().parents[1] / "console/src/studio/jev.json"
    profile = Profile.model_validate_json(template.read_text(encoding="utf-8"))
    spec = ModelSpec(provider="jev", name=MODEL, min_confidence=0.8, max_output_tokens=1)
    with tempfile.TemporaryDirectory() as directory:
        async with AgentRuntime.open(
            directory, {}, employee_models={"jev": (spec, provider)}
        ) as rt:
            employee = rt.employees.create(profile)
            correct = failed = 0
            for text, expected in STUDIO_CASES:
                delivery = await rt.employees.execute(
                    employee.id, {"客户消息": text}, revision=employee.revision
                )
                actual = (delivery.result or {}).get("处理团队")
                correct += actual == expected
                failed += actual is None
                print(text, "预期", expected, "实际", actual or delivery.error)
            print(f"工作台模板命中 {correct}/{len(STUDIO_CASES)}，未交付 {failed}")


async def main():
    spec = AgentSpec.load(Path(__file__).resolve().parents[1] / "agents/triage/agent.yaml")
    provider = JevProvider()
    question = JevQuestion(instructions=spec.instructions, options=spec.model.choices)
    start = time.perf_counter()
    await provider.decide(CASES[0][0], [question])
    print(f"预热 {(time.perf_counter() - start) * 1000:.0f} ms")
    elapsed = []
    correct = accepted = accepted_correct = tokens = 0
    for text, expected in CASES:
        start = time.perf_counter()
        (answer,), usage = await provider.decide(text, [question])
        ms = (time.perf_counter() - start) * 1000
        elapsed.append(ms)
        tokens += usage.input_tokens
        correct += answer.value == expected
        if answer.confidence >= spec.model.min_confidence:
            accepted += 1
            accepted_correct += answer.value == expected
        print(f"{ms:4.0f} ms  {answer.confidence:6.1%}  {answer.value}  预期 {expected}  {text}")
    print(
        f"命中 {correct}/{len(CASES)}，达到阈值 {accepted}，其中正确 {accepted_correct}，"
        f"中位数 {statistics.median(elapsed):.0f} ms，输入 {tokens} tokens"
    )
    results, usage = await provider.decide(
        "The app crashes on startup. Please refund my last payment.",
        [
            JevQuestion(kind="noul", instructions="The user explicitly requests a refund."),
            JevQuestion(
                kind="score",
                instructions="How severely is the app affected?",
                options=["usable", "partially impaired", "unusable"],
            ),
        ],
    )
    print("退款请求概率与影响程度", results, usage)
    with tempfile.TemporaryDirectory() as directory:
        async with AgentRuntime.open(directory, {spec.name: build_agent(spec)}) as rt:
            task = await rt.tasks.create(spec.name, CASES[0][0])
            run = await rt.runs.wait((await rt.runs.start(task.id)).id)
            if run.status != RunStatus.SUCCEEDED or run.output != CASES[0][1]:
                raise RuntimeError(run.error or run.output)
            print("AgentRuntime", run.output, run.usage)
    await check_employee(provider)


if __name__ == "__main__":
    asyncio.run(main())
