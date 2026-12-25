# QTrade Agent

基于 Python、Pydantic 和 LangGraph 的本地 Agent 运行时。支持从 YAML 和 Markdown 加载角色，使用模型或 Python 回调驱动工具调用，并持久化执行历史。配置式 Agent 默认使用本机 Codex CLI，无需配置 API Key。

## 快速开始

在项目根目录使用 Python 3.12+ 和 uv。研究员和分析员示例默认联网，请先安装 [Codex CLI](https://developers.openai.com/codex/cli/) 并执行 `codex login`。如需离线运行，给这两个示例加上 `--offline`，无需安装或登录 Codex。

```sh
uv sync --frozen
uv run --frozen python examples/capabilities.py
uv run --frozen python examples/researcher.py
uv run --frozen python examples/demo.py
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv build
```

[能力演示](examples/capabilities.py) 使用 [分析员角色](agents/analyst/agent.yaml)，从 [SKILL.md](skills/sample-comparison/SKILL.md) 获取方法，启动本地 MCP 子进程读取两个样本，再调用本地工具计算差值。接入说明和审批约定见 [工具、技能与 MCP](docs/capabilities.md)。

[演示程序](examples/demo.py) 并行查询两条模拟报价，第二条超时一次，重试后得到合计 30。演示程序自动批准一次仅在内存中生成草稿的请求，最后打印 7 个 Step 的尝试记录。数据保存在当前目录的 `.qtrade/demo/`，每次启动都会新建 Task。

## 用角色配置驱动 Agent

[研究员示例](examples/researcher.py) 加载 [agent.yaml](agents/researcher/agent.yaml) 和 [instructions.md](agents/researcher/instructions.md)，查询模拟数据 A 和 B，得到差值 6。示例中的 `LookupArgs` 用 Pydantic 声明工具入参，运行时会据此生成工具定义并校验模型请求。

```python
from qtrade_agent import AgentSpec, build_agent

spec = AgentSpec.load("agents/researcher/agent.yaml")
agent = build_agent(spec, tools={"lookup_sample": lookup_tool})
```

`lookup_tool` 由应用注入。省略 `providers` 时，`build_agent` 自动注册 Codex CLI。把 `{spec.name: agent}` 传给 `AgentRuntime.open` 即可沿用原来的 SDK。配置参数、上下文策略和扩展方式见 [模型与上下文指南](docs/model-agents.md)。

### 用本机 Codex CLI 调试

在角色的 `agent.yaml` 中填写账号可用的模型名。把 `name` 改为 `default` 可让 CLI 自选模型。

```yaml
model:
  provider: codex
  name: gpt-5.6-luna
  reasoning_effort: high
```

`model.reasoning_effort` 设置 Codex 的推理强度，省略时默认为 `high`。可按模型支持情况改为 `low`、`medium`、`xhigh` 等。

```sh
codex login status
uv run --frozen python examples/researcher.py
```

无参数启动时直接使用 YAML 配置。CLI 在本机启动，推理仍会把角色指令、问题、工具定义和模拟查询结果发给模型服务，并消耗账号额度。研究员示例保留互斥的 `--codex`、`--live` 和 `--offline` 选项。只有显式传入 `--codex` 时，`QTRADE_CODEX_MODEL` 才会临时覆盖配置中的模型名。

### 使用兼容 OpenAI 的 API

使用 `--live` 时，请在运行环境中设置 `QTRADE_MODEL` 和 `QTRADE_API_KEY`。可选的 `QTRADE_BASE_URL` 默认为 `https://api.openai.com/v1`，使用其他服务时填写可信的 API 根路径。示例不会自动加载 .env。

```sh
uv run --frozen python examples/researcher.py --live
```

在线模式会把角色指令、当前问题、工具定义和模拟查询结果发给所选服务，可能产生费用。示例不会提交交易。适配器使用 [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) 的非流式工具调用格式，要求服务支持 `tools` 和 `max_completion_tokens`。

## 使用 Python 回调定义 Agent

```python
import asyncio

from qtrade_agent import Action, Agent, AgentRuntime, Decision, Tool


async def decide(question, observations):
    if not observations:
        return Decision(actions=[Action(tool="length", arguments={"text": question})])
    return Decision(answer=f"输入长度为 {observations[0]['result']}")


async def length(arguments, operation_id):
    return len(arguments["text"])


async def main():
    agent = Agent(decide, {"length": Tool(length)}, version="1")
    async with AgentRuntime.open(".qtrade/local", {"assistant": agent}) as rt:
        task = await rt.tasks.create(agent="assistant", input="测试")
        run = await rt.runs.start(task.id)
        async for event in rt.runs.stream(run.id):
            print(event.sequence, event.event_type)
        result = await rt.runs.wait(run.id)
        print(result.status, result.output, result.error)


asyncio.run(main())
```

决策函数每轮接收原始输入和累计的 `observations`。每条观察包含 `tool`、`arguments`、`result`。函数每次返回一组动作或一条非空最终答案。可在函数内部调用模型并校验结构化输出。只注册可信的异步工具，参数和结果应为 JSON 数据。回调不要阻塞事件循环，工具需要自行验证参数和访问权限。

| 模块 | 源码 | 职责 |
| --- | --- | --- |
| AgentSpec | [spec.py](src/qtrade_agent/agents/spec.py) · [factory.py](src/qtrade_agent/agents/factory.py) | 角色加载、工具筛选、模型绑定 |
| Model Provider | [base.py](src/qtrade_agent/models/base.py) · [codex_cli.py](src/qtrade_agent/models/codex_cli.py) · [openai_compatible.py](src/qtrade_agent/models/openai_compatible.py) | 异步请求、结构化决策与用量 |
| Context | [builder.py](src/qtrade_agent/context/builder.py) | 角色指令、会话历史、工具消息和预算 |
| Tool Registry | [registry.py](src/qtrade_agent/tools/registry.py) · [executor.py](src/qtrade_agent/tools/executor.py) | 工具注册、参数校验与执行前审批检查 |
| Skills | [registry.py](src/qtrade_agent/skills/registry.py) | 技能发现、激活和参考资料读取 |
| MCP | [manager.py](src/qtrade_agent/mcp/manager.py) | stdio 和 Streamable HTTP 客户端、工具发现、资源与提示词 |
| Domain | [models.py](src/qtrade_agent/domain/models.py) | Task、Run、Step、Attempt、AgentEvent 和枚举 |
| Lifecycle | [manager.py](src/qtrade_agent/kernel/lifecycle/manager.py) · [transitions.py](src/qtrade_agent/kernel/lifecycle/transitions.py) | 状态迁移、编号、审计和故障处理 |
| Event | [events.py](src/qtrade_agent/kernel/events.py) | 事务提交后通知订阅者，支持历史回放和游标续读 |
| Engine | [contracts.py](src/qtrade_agent/engine/contracts.py) · [graph.py](src/qtrade_agent/engine/graph.py) | 决策循环、Send 并行分发、RetryPolicy、interrupt 和 checkpoint |
| SDK | [runtime.py](src/qtrade_agent/kernel/runtime.py) | 注册 Agent、管理任务与执行、查询历史 |
| Storage | [sqlite.py](src/qtrade_agent/persistence/sqlite.py) | 本地业务库和目录独占锁 |

## 执行和恢复

```mermaid
flowchart LR
    Start --> decide
    decide -->|最终答案| End
    decide -->|动作| prepare
    prepare -->|需要审批| approval
    approval -->|拒绝| Failed
    approval -->|通过| tool
    prepare -->|无需审批| tool
    tool -->|汇总并行结果| decide
```

- `await rt.runs.start(task.id)` 启动后台执行，返回 Run 快照。用 `await rt.runs.wait(run.id)` 等到暂停或结束。退出上下文时会等待当前图调用完成。图执行异常记录在 `run.error`，非法控制命令抛出 `LifecycleError`。
- `await rt.steps.list(run.id)` 查询步骤，`await rt.attempts.list(step.id)` 查询实际尝试。图的每次启动或恢复分配新的 `invocation_id`。同一 Task 仅允许一个活跃 Run。
- `rt.events.history(run.id, after=cursor)` 同步读取历史。异步迭代 `rt.runs.stream(run.id, after=cursor)` 回放并跟随，暂停或结束时返回。游标取上一次收到的全局 `sequence`，恢复后重新订阅。未关联 Run 的 `task.created` 可通过 `rt.events.history()` 查看。
- `await rt.runs.cancel(run.id)` 请求取消，已成功的操作会保留。`await rt.tasks.rerun(task.id)` 对终态任务创建新的 Run、线程和操作标识，旧记录可从 `await rt.runs.list(task.id)` 查询。
- 进程异常退出后，使用相同目录、Agent 版本、工具配置和 Settings 重新打开。通过 `await rt.tasks.list()` 查找 `latest_run_id`，用 `await rt.runs.get(run_id)` 检查状态。对遗留的 running、queued、cancelling 调用 `await rt.runs.recover(run_id)`，然后调用 wait。已处于 waiting 的 Run 直接处理审批或对账。

### 审批与外部写入

`Tool(handler, requires_approval=True)` 会暂停当前批次。应用向操作人展示 `run.waiting_payload["actions"]`，收到真实布尔决定后调用下列接口。相同审批 ID 和决定可重复投递，冲突决定会被拒绝。拒绝审批会终止当前 Run 并记录失败。

```python
await rt.runs.resume(
    run.id, interrupt_id=run.waiting_payload["interrupt_id"], approved=user_decision
)
run = await rt.runs.wait(run.id)
```

有外部副作用的工具必须声明 `Tool(handler, write=True)`，单独占一轮且强制审批。将收到的 `operation_id` 传给外部系统用于去重和查询。外部写入出现超时、异常或失联时，运行进入 `waiting / reconciliation`，不会自动重发。只有在外部系统确认成功后，才能调用以下接口补入回执。

```python
await rt.runs.reconcile(
    run.id, operation_id=run.waiting_payload["operation_id"], output=verified_receipt
)
run = await rt.runs.wait(run.id)
```

结果仍未知时保持暂停。本版本没有外部交易网关，也不保证外部系统恰好执行一次。生产接入需补齐真实授权、脱敏、外部拒单处理和业务对账。

## 运行边界

- 默认 `Settings(max_rounds=12, max_attempts=3, timeout_seconds=60, retry_delay=0.1)`。轮数含最终决策。仅决策和读取中的 TimeoutError、ConnectionError 启用节点重试，尝试上限包含首次。审批等待不占用执行中的超时时间。
- 每个数据目录由一个 Runtime 独占。业务状态与事件共用 `lifecycle.sqlite` 事务，图检查点由 `graph.sqlite` 单独提交，`owner.sqlite` 提供进程锁。适用于本机开发和测试，尚未实现分布式租约、PostgreSQL 适配与迁移。请保管好本地数据，输入、工具结果和错误可能包含敏感信息。
- Agent 版本由接入方维护。决策或工具实现变更时应更新版本。配置式 Agent 可以按 `session_id` 注入近期成功对话，默认关闭。长期记忆尚未实现。
- [生命周期设计草案](docs/agent-lifecycle.md) 描述长期目标。[运行时测试](tests/test_runtime.py) 、[进程故障测试](tests/test_recovery.py) 和 [模型测试](tests/test_model_agents.py) 展示已实现的行为。
