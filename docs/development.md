# 开发、测试与排障

[返回首页](../README.md) · [跟着一次运行读源码](architecture.md)

以下命令从仓库根目录执行。Python 开发需要 Python 3.12+ 和 uv。只有运行或构建 Web Console 时才需要 Node.js 和 npm。

```sh
uv sync --frozen
uv run --frozen python examples/demo.py
```

`uv sync --frozen` 按 [uv.lock](../uv.lock) 安装依赖。看到合计 30 和 7 个步骤后，可以按改动类型选择入口。

## 从哪儿改起

| 目标 | 对照的文件 | 重点检查 |
| --- | --- | --- |
| 创建角色 | [研究员配置](../agents/researcher/agent.yaml)、[角色指令](../agents/researcher/instructions.md)、[应用装配](../examples/researcher.py) | YAML 中的 `instructions` 相对角色目录解析。应用要显式加载、绑定并注册角色 |
| 接入模型 | [ModelProvider](../src/qtrade_agent/models/base.py)、[OfflineProvider](../examples/researcher.py) | 实现异步 `generate`，再用 `providers` 注入。先用固定回答验证工具调用和上下文 |
| 增加工具或技能 | [分析员角色](../agents/analyst/agent.yaml)、[技能包](../skills/sample-comparison/SKILL.md)、[工具装配](../examples/capabilities.py) | 核对应用注册名、角色授权列表、技能工具依赖。MCP 连接要覆盖整个 Runtime 生命周期 |
| 让角色协作 | [主管示例](../examples/supervisor.py)、[治理策略](../src/qtrade_agent/governance/policy.py) | 把下属注册名列入 `subagents`，检查子任务状态和需要转交的产物 |
| 在服务中开放角色 | [示例服务](../examples/service.py)、[应用工厂](../src/qtrade_agent/service/app.py) | 将角色加入服务的 `agents` 映射，核对 `entrypoints`。前端独立演示使用[另一组角色](../examples/console_demo.py) |
| 修改数字员工 | [岗位约束](../src/qtrade_agent/employees/models.py)、[岗位管理](../src/qtrade_agent/employees/manager.py)、[工作台](../console/src/studio/Studio.tsx) | 对照[管理接口](digital-employees.md#管理接口)，分别验证草稿修订、发布版本和调用方权限 |
| 修改知识库或能力库 | [文件解析](../src/qtrade_agent/service/documents.py)、[检索与计算](../src/qtrade_agent/employees/knowledge.py)、[能力授权](../src/qtrade_agent/employees/library.py) | 验证文档换版、同名章节冲突、Skill 依赖和服务重启后的配置检查 |
| 修改控制台 | [页面入口](../console/src/main.tsx)、[请求封装](../console/src/api.tsx)、[运行详情](../console/src/runs.tsx) | 对照 [HTTP 接口](service.md)，验证登录、审批、断线续读和页面刷新 |

## 给 Agent 接入一个只读工具

下面的测试让 Agent 调用 `difference` 计算 B−A。第一次传入两个整数，应得到 6。第二次把 B 换成字符串，运行时应在调用工具前拒绝这次请求。两次测试都使用 pytest 的临时目录，无需模型账号。

将以下内容保存为 `tests/test_difference.py`。项目已在 [pyproject.toml](../pyproject.toml) 启用 pytest-asyncio 的自动模式。

```python
import pytest
from pydantic import BaseModel

from qtrade_agent import Action, Agent, AgentRuntime, Decision, RunStatus, Tool


class Pair(BaseModel):
    a: int
    b: int


@pytest.mark.parametrize("b", [18, "18"])
async def test_difference(tmp_path, b):
    calls = []

    async def difference(arguments, operation_id):
        calls.append(arguments)
        return arguments["b"] - arguments["a"]

    async def decide(question, observations):
        if observations:
            return Decision(answer=str(observations[0]["result"]))
        return Decision(actions=[Action(tool="difference", arguments={"a": 12, "b": b})])

    tool = Tool(difference, description="计算 B 减 A", args_schema=Pair)
    agent = Agent(decide, {"difference": tool}, version="1")
    async with AgentRuntime.open(tmp_path, {"analyst": agent}) as rt:
        task = await rt.tasks.create("analyst", "比较两个样本")
        run = await rt.runs.start(task.id)
        result = await rt.runs.wait(run.id)

    if isinstance(b, int):
        assert result.status == RunStatus.SUCCEEDED, result.error
        assert result.output == "6"
        assert calls == [{"a": 12, "b": 18}]
    else:
        assert result.status == RunStatus.FAILED
        assert "Invalid arguments for difference" in result.error
        assert calls == []
```

```sh
uv run --frozen pytest -q tests/test_difference.py
```

预期为 `2 passed`。这里用 Python 回调固定决策，方便单独验证工具。要让模型选择这个工具，可以保留 `Pair` 和 `Tool`，在角色 YAML 的 `tools` 列表中加入 `difference`，再将同名工具传给 `build_agent`。完整做法见[分析员示例](../examples/capabilities.py)。示例的 `--offline` 模式使用预先写好的调用顺序，修改角色指令不会改变该顺序。

有外部副作用的工具要声明 `write=True`，并把 `operation_id` 传给外部系统用于去重和查询。测试时用可控的模拟实现验证审批拒绝、超时和回执核实，参考[运行时测试](../tests/test_runtime.py)中的 `test_uncertain_write_never_replayed`。

## 用同一组输入比较两个角色

单元测试可以验证工具是否按约定执行。要检查角色的最终回答是否仍符合预期，可以用同一版本的[样本数据集](../examples/eval_samples.json)分别运行两个角色。下面的命令使用[控制台演示](../examples/console_demo.py)里的离线角色和临时目录，无需启动前端或 HTTP 服务。

```sh
uv run --frozen python - <<'PY'
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.console_demo import roles
from qtrade_agent import AgentRuntime, DatasetSpec


async def compare(directory):
    spec = DatasetSpec.model_validate_json(Path("examples/eval_samples.json").read_bytes())
    async with AgentRuntime.open(directory, roles()) as rt:
        dataset = rt.evaluations.publish(spec)
        base = await rt.evaluations.start(dataset.id, "Researcher")
        baseline = await rt.evaluations.wait(base.id)
        job = await rt.evaluations.start(dataset.id, "Analyst", baseline_id=base.id)
        report = await rt.evaluations.wait(job.id)
        print(baseline.summary.passed, report.summary.passed)
        print(report.summary.comparison.regressions, report.summary.gate_passed)


with TemporaryDirectory() as directory:
    asyncio.run(compare(directory))
PY
```

预期第一行是 `3 2`，第二行是 `['signature'] False`。两者都能回答均值和差值，但第三个用例要求回答包含「Researcher 已收到任务」。Analyst 使用自己的名字回复，因此这项检查失败。这个例子也说明，比较不同角色时要先确认用例中的身份要求是否适用。

[评分逻辑](../src/qtrade_agent/evaluation/scoring.py)区分执行异常和断言失败。评测完成后，只有通过率达到设定值、没有执行异常且相对基线没有退步的用例，`gate_passed` 才为真。基线必须已完成并使用同一个数据集版本。评测会拒绝声明为外部写入或需要审批的动作，请使用可信的只读工具。

## 如何验证改动

按需选取测试文件，例如只验证执行流程和进程恢复可以运行 `uv run --frozen pytest -q tests/test_runtime.py tests/test_recovery.py`。

| 功能 | 现有测试 |
| --- | --- |
| 状态、重试、审批、进程中断 | [运行时](../tests/test_runtime.py) · [恢复](../tests/test_recovery.py) |
| 角色、上下文、模型适配 | [模型](../tests/test_model_agents.py) · [Codex CLI](../tests/test_codex_cli.py) · [Tiny-Jev](../tests/test_jev.py) |
| 参数校验、技能和 MCP | [工具与技能](../tests/test_skills_tools.py) · [MCP](../tests/test_mcp.py) |
| 数据隔离和跨任务复用 | [会话与记忆](../tests/test_sessions_memory.py) · [工作空间与产物](../tests/test_workspace_artifacts.py) |
| 岗位发布、制度检索、外部调用 | [岗位与知识库](../tests/test_employees.py) · [能力库](../tests/test_employee_library.py) · [工作台](../console/tests/studio.spec.ts) |
| 委派、服务和前端 | [主管](../tests/test_supervisor.py) · [HTTP](../tests/test_service.py) · [Playwright](../console/tests/console.spec.ts) |

改动数字员工时可先运行以下测试。浏览器测试需先安装前端依赖，见[控制台测试说明](console.md#接口与测试)。手动核对文档导入、事项匹配和公式时，可使用[员工手册测试题](handbook-tests.md)。

```sh
uv run --frozen pytest -q tests/test_employees.py tests/test_employee_library.py tests/test_codex_cli.py
npm --prefix console test -- studio.spec.ts
```

完整 Python 测试、静态检查和构建命令如下。构建产物在 `dist/`，前端需要[单独构建和测试](console.md#接口与测试)。

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv build
```

## 运行状态与排障

`rt` 代表已打开的 `AgentRuntime`。先用 `run = await rt.runs.get(run_id)` 刷新状态，查看 `status`、`waiting_reason` 和 `error`。下表针对普通任务，子任务的审批和对账要在实际等待的子 Run 上处理。

| 现象 | 检查和处理 |
| --- | --- |
| `waiting / approval` | 展示 `waiting_payload["actions"]`，拿到操作人决定后，用当前 `interrupt_id` 调用 `rt.runs.resume`。拒绝会结束该 Run |
| `waiting / subagent` | 用 `await rt.supervisor.pending(run.id)` 找到待处理的子 Run，处理后调用 `await rt.runs.wait(run.id)` 汇总。详见[多 Agent 协作](multi-agent.md) |
| `waiting / reconciliation` | 根据 `operation_id` 向外部系统核实。结果仍未知时保持暂停，确认成功后用 [reconcile](../README.md#审批与外部写入) 补入真实回执 |
| 进程中断后遗留 `running`、`queued` 或 `cancelling` | 确认原进程已退出。用相同目录和配置重新打开，调用 `await rt.runs.recover(run.id)`，再调用 `wait`。若根 Run 正等待子任务，也可对根调用 `recover` |
| `failed` | 查看 `run.error` 和 `rt.observability.trace(run.id)`，定位失败的步骤和尝试。修正问题并确认可以重新执行后，对普通根任务调用 `await rt.tasks.rerun(run.task_id)` |
| `Runtime directory already in use` | 检查是否另有脚本或服务占用目录。关闭原实例或换用独立目录，HTTP 服务每个目录只启动一个 worker |
| `Restore the saved agent version and settings before continuing` | 比对 `run.config_snapshot` 和当前角色、可达子角色、工具、技能、治理策略及 Settings。恢复原配置后继续，后续修改实现时同步更新角色版本 |
| 离线示例成功，在线调用失败 | 先确认启动参数。使用 Codex 时检查登录和 YAML 中的模型名，使用 `--live` 时检查模型环境变量。注意模型密钥与本地 HTTP 服务令牌共用变量名 `QTRADE_API_KEY`，请分开使用。见[模型指南](model-agents.md) |

### 数字员工排障

| 现象 | 检查和处理 |
| --- | --- |
| 切换模型配置后仍是原来的示例 | 演示数据只在新目录初始化。先检查 `/v1/digital-employees/catalog`，再新建岗位或换用空的 `QTRADE_STUDIO_DIR`，保留原目录 |
| 草稿通过，外部请求却失败 | 比对当前 `release.profile` 的字段及事项，核对系统授权。用「测试调用」验证发布版本，再用该系统的密钥验证 `/invoke`。执行失败时按 `run_id` 查看执行树 |
| 重启后提示模型或能力配置已变化 | 核对模型别名、模型配置、工具来源和定义、Skill 文件。恢复原配置，或修改岗位配置并重新发布。重复发布同一草稿会复用旧版本 |
| 岗位版本没变，计算结果变了 | 检查返回的 `citations` 与 `facts`。关联文档按检索时的最新版读取，先核对引用版本与章节 |

反馈问题时可提供运行命令、角色版本、Run ID、失败的步骤和经过脱敏的错误信息。输入、工具参数、审批载荷及 SQLite 文件可能包含业务数据，分享前请检查内容。
