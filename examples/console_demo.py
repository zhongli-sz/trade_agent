"""Disposable console sandbox. Synthetic history, real runtime for interactive operations."""

import asyncio
import json
import os
import random
import socket
import tempfile
from datetime import timedelta
from pathlib import Path

import uvicorn
from pydantic import BaseModel

from qtrade_agent import (
    Action,
    AgentRuntime,
    AgentSpec,
    Attempt,
    AttemptReason,
    AttemptStatus,
    DatasetSpec,
    Decision,
    ModelPrice,
    ModelResponse,
    Run,
    RunStatus,
    Step,
    StepStatus,
    StepType,
    Task,
    TaskStatus,
    TokenUsage,
    Tool,
    build_agent,
)
from qtrade_agent.domain.models import new_id, now
from qtrade_agent.employees.knowledge import Publication
from qtrade_agent.employees.models import Profile
from qtrade_agent.service import create_app

if __package__:
    from .capabilities import sample_capabilities
    from .employee_models import employee_models
else:
    from capabilities import sample_capabilities
    from employee_models import employee_models

ROLES = {
    "Researcher": ("市场研究与行业信息整理", "分析半导体行业近一周市场动态"),
    "Analyst": ("量化指标计算与数据分析", "计算沪深 300 成分股波动率"),
    "RiskGuard": ("风险检查与人工审批", "复核投资组合风险敞口"),
    "Reporter": ("汇总研究结果并输出报告", "生成每日市场观察报告"),
    "Supervisor": ("协调分析与复核任务", "汇总策略回测结果与风险分析"),
}


class Empty(BaseModel):
    pass


async def inspect_samples(args, key):
    await asyncio.sleep(0.4)
    return {"samples": 3, "missing": 0}


class Offline:
    def __init__(self, name):
        self.name = name

    async def generate(self, request):
        await asyncio.sleep(0.65)
        last = request.messages[-1]
        if last["role"] == "tool":
            data = json.loads(last["content"])
            decision = Decision(
                answer=data.get("output")
                or (
                    "复核未通过"
                    if data.get("status") == "failed"
                    else "样本检查已完成，3 条模拟数据均无缺失。"
                )
            )
        elif self.name == "Supervisor":
            decision = Decision(actions=[Action.delegate("RiskGuard", "检查离线样本完整性")])
        elif self.name == "RiskGuard":
            decision = Decision(actions=[Action(tool="inspect_samples")])
        else:
            decision = Decision(
                answer=f"{self.name} 已收到任务。当前为离线演示，模拟样本为 10、13、16，均值为 13，首尾差值为 6。"
            )
        return ModelResponse(
            decision=decision, usage=TokenUsage(input_tokens=480, output_tokens=92)
        )


def roles():
    result = {}
    for role, (description, _) in ROLES.items():
        tools = (
            {
                "inspect_samples": Tool(
                    inspect_samples,
                    requires_approval=True,
                    description="读取离线样本并检查缺失值",
                    args_schema=Empty,
                )
            }
            if role == "RiskGuard"
            else {}
        )
        spec = AgentSpec(
            name=role,
            version="1.0",
            description=description,
            instructions=description,
            model={"provider": "offline", "name": "demo"},
            context={"history_turns": 4, "memory_items": 5},
            tools=tuple(tools),
            subagents=("RiskGuard",) if role == "Supervisor" else (),
        )
        result[role] = build_agent(spec, providers={"offline": Offline(role)}, tools=tools)
    return result


async def seed(directory, agents):
    models = employee_models()
    # Only terminal fixtures are inserted directly. Waiting runs need real checkpoints.
    async with AgentRuntime.open(
        directory,
        agents,
        employee_models=models,
        prices={("offline", "demo"): ModelPrice(input_per_million=5, output_per_million=15)},
    ) as rt:
        rt.employees.knowledge.publish(
            Publication(
                title="员工手册",
                mode="okf",
                aliases=json.loads(
                    Path(__file__)
                    .with_name("employee_handbook_aliases.json")
                    .read_text(encoding="utf-8")
                ),
                body=Path(__file__).with_name("employee_handbook.md").read_text(encoding="utf-8"),
            ),
            "employee-handbook",
        )
        template_path = Path(__file__).resolve().parents[1] / "console/src/studio/templates.json"
        templates = json.loads(template_path.read_text(encoding="utf-8"))
        systems = {t["id"]: t["systems"] for t in templates}
        generative = [k for k in models if k != "jev"]
        if generative:
            templates = json.loads(
                template_path.with_name("prompts.json").read_text(encoding="utf-8")
            )
        for item in reversed(templates):
            draft = item["draft"]
            if generative:
                draft["model"] = generative[0]
            emp = rt.employees.create(Profile.model_validate(draft), employee_id=item["id"])
            if systems.get(item["id"]):
                rt.employees.publish(emp.id, emp.revision)
                for system in systems[item["id"]]:
                    rt.employees.grant(emp.id, system)
        await rt.workspaces.rename("default", "量化研究")
        await rt.workspaces.create("策略实验室")
        session = await rt.sessions.create("市场分析与研究")
        await rt.memory.put(
            "Researcher", "报告语言", "使用中文，优先列出数据来源和日期。", pinned=True
        )
        await rt.workspaces.write("default", "samples.csv", "sample,value\n1,10\n2,13\n3,16")
        end = now()
        rng = random.Random(19)
        current = [
            5,
            7,
            12,
            9,
            6,
            8,
            14,
            12,
            17,
            22,
            18,
            14,
            17,
            12,
            11,
            16,
            24,
            19,
            13,
            16,
            20,
            17,
            19,
            17,
        ]
        prior = [3, 5, 7, 5, 4, 6, 9, 8, 13, 11, 9, 11, 7, 6, 8, 11, 14, 12, 8, 9, 13, 10, 12, 11]
        with rt.lifecycle.atomic():
            for hour, count in enumerate(prior + current):
                for slot in range(count):
                    role = rng.choices(list(ROLES), [34, 26, 19, 13, 8])[0]
                    if hour == 47 and slot >= count - 4:
                        role = ["Reporter", "RiskGuard", "Analyst", "Researcher"][slot - count + 4]
                    stamp = end - timedelta(hours=48 - hour - slot / count)
                    finish = stamp + timedelta(seconds=rng.uniform(2, 55))
                    fail = rng.random() < (0.08 if hour < 24 else 0.04) and hour < 47
                    status = "failed" if fail else "succeeded"
                    run_id = new_id()
                    task = Task(
                        agent=role,
                        input=ROLES[role][1],
                        status=TaskStatus(status),
                        created_at=stamp,
                        latest_run_id=run_id,
                        session_id=session.id if hour == 47 and slot == count - 1 else None,
                    )
                    usage = TokenUsage(
                        input_tokens=rng.randint(800, 5200), output_tokens=rng.randint(400, 2200)
                    )
                    run = Run(
                        id=run_id,
                        task_id=task.id,
                        run_no=1,
                        created_at=stamp,
                        started_at=stamp,
                        finished_at=finish,
                        config_snapshot=rt.runs._snapshot(task),
                        invocation_id=new_id(),
                        status=RunStatus(status),
                        usage=usage,
                        output=None
                        if fail
                        else "离线示例分析完成。3 条样本均值为 13，首尾差值为 6。",
                        error="模拟数据源不可用" if fail else None,
                    )
                    step = Step(
                        run_id=run.id,
                        name=role,
                        type=StepType.MODEL_CALL,
                        sequence=1,
                        input={"round": 1},
                        depends_on=[],
                        created_at=stamp,
                        finished_at=finish,
                        status=StepStatus(status),
                    )
                    attempt = Attempt(
                        step_id=step.id,
                        invocation_id=run.invocation_id,
                        attempt_no=1,
                        reason=AttemptReason.INITIAL,
                        status=AttemptStatus(status),
                        created_at=stamp,
                        finished_at=finish,
                        usage=usage,
                        lg_task_id=new_id(),
                        lg_checkpoint_id=new_id(),
                        lg_node_attempt=1,
                    )
                    for item in (task, run, step, attempt):
                        rt.repo.save(item)
                    for kind, when in [
                        ("run.started", stamp),
                        ("model.completed", finish),
                        ("run." + status, finish),
                    ]:
                        rt.repo.append_event(
                            event_type=kind,
                            task_id=task.id,
                            run_id=run_id,
                            created_at=when,
                            step_id=step.id,
                        )
        await rt.artifacts.create(run.id, "市场观察.md", "# 离线演示\n\n" + run.output)
        dataset = rt.evaluations.publish(
            DatasetSpec.model_validate_json(
                (Path(__file__).parent / "eval_samples.json").read_text(encoding="utf-8")
            )
        )
        baseline = await rt.evaluations.start(dataset.id, "Researcher")
        await rt.evaluations.wait(baseline.id)
        candidate = await rt.evaluations.start(dataset.id, "Analyst", baseline_id=baseline.id)
        await rt.evaluations.wait(candidate.id)
        for agent, text in [
            ("Supervisor", "复核周度策略回测结果"),
            ("RiskGuard", "检查组合风险指标与异常样本"),
        ]:
            task = await rt.tasks.create(agent, text)
            await rt.runs.wait((await rt.runs.start(task.id)).id)


async def main():
    agents = roles()
    with tempfile.TemporaryDirectory(prefix="qtrade-console-") as temp, socket.socket() as sock:
        directory = Path(os.environ.get("QTRADE_STUDIO_DIR") or temp)
        if not (directory / "lifecycle.sqlite").exists():
            await seed(directory, agents)
        app = create_app(
            directory,
            agents,
            api_key=os.environ["DEMO_KEY"],
            employee_models=employee_models(),
            employee_capabilities=sample_capabilities,
            entrypoints=set(agents),
            prices={("offline", "demo"): ModelPrice(input_per_million=5, output_per_million=15)},
        )
        sock.bind(("127.0.0.1", 0))
        print(sock.getsockname()[1], flush=True)
        await uvicorn.Server(uvicorn.Config(app, log_level="warning")).serve(sockets=[sock])


if __name__ == "__main__":
    asyncio.run(main())
