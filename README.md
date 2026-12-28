# QTrade Agent

QTrade Agent 是一个基于 Python、Pydantic 和 LangGraph 的本地 Agent 运行时。应用提供角色、决策逻辑和工具，运行时负责并行执行、失败重试、人工审批和进度保存。你可以用 Python SDK 嵌入应用，也可以启动 HTTP 服务，在 Web Console 中跟踪任务。通过数字员工工作台，还可以把岗位发布成业务系统可调用的接口，按约定的字段返回结果。

以样本研究为例，主管可以同时安排分析和质检，再把生成的报告交给复核员。每次调用、重试和审批都有记录，方便定位哪一步出了问题。仓库示例使用模拟数据，项目不包含实盘交易网关。

**阅读路线**　[版本更新说明](CHANGELOG.md) · [数字员工接入指南](docs/digital-employees.md) · [跟着一次运行读源码](docs/architecture.md) · [开发、测试与排障](docs/development.md) · [Web Console](docs/console.md) · [HTTP API](docs/service.md) · [评测与回归测试](docs/evaluations.md)

## 快速开始

准备 Python 3.12+ 和 [uv](https://docs.astral.sh/uv/)，在项目根目录执行以下两条命令。首次安装可能需要联网，运行[报价示例](examples/demo.py)无需模型账号、API Key 或 Node.js。

```sh
uv sync --frozen
uv run --frozen python examples/demo.py
```

看到「两条模拟报价合计 30，草稿已生成。」和 7 个步骤就跑通了。重点看下面两行。

```text
Step 3  quote      initial/timed_out → retry/succeeded
Step 5  approval   initial/interrupted → resume/succeeded
```

示例故意让报价 B 第一次超时，运行时只重试 B。生成草稿前，示例自动批准了这次仅在内存中执行的操作。每次启动都会创建新任务，历史保存在 `.qtrade/demo/`。想亲自审批，可以试试下面的控制台。

### 按目标选示例

以下命令都使用本地模拟数据和离线决策。研究员、分析员示例去掉 `--offline` 后会按 YAML 配置调用本机 Codex CLI，推理需要联网。

| 想了解什么 | 在项目根目录运行 | 预期结果 |
| --- | --- | --- |
| [配置角色和模型](docs/model-agents.md) | `uv run --frozen python examples/researcher.py --offline` | [研究员](examples/researcher.py)调用两次 `lookup_sample`，得到差值 6 |
| [技能、MCP 和本地工具](docs/capabilities.md) | `uv run --frozen python examples/capabilities.py --offline` | [分析员](examples/capabilities.py)加载[技能](skills/sample-comparison/SKILL.md)，通过本机 MCP 子进程取数，再计算 B−A |
| [跨会话复用报告](docs/workspace-memory.md) | `uv run --frozen python examples/research_workspace.py` | [工作空间示例](examples/research_workspace.py)重新打开运行时，从上次生成的 CSV 读到 2 条记录 |
| [多 Agent 协作](docs/multi-agent.md) | `uv run --frozen python examples/supervisor.py` | [主管](examples/supervisor.py)并行委派分析和质检，复核员确认差值为 6 |

### 体验 Agent Web Console

在项目根目录安装前端依赖并启动隔离演示。额外需要 Node.js（推荐 22.12+）和 npm。使用临时后端时请保持 `QTRADE_API_URL` 未设置。

```sh
npm --prefix console ci
QTRADE_EMPLOYEE_CODEX_MODEL= QTRADE_EMPLOYEE_OLLAMA_MODEL= \
  QTRADE_EMPLOYEE_CHAT_MODEL= QTRADE_EMPLOYEE_JEV_MODEL= \
  npm --prefix console run dev
```

上面的命令临时禁用数字员工的模型后端，退出后清除演示数据。打开[数字员工工作台](http://127.0.0.1:5173/#people)，选择「财务报销专员 → 试运行」。把报销金额改为 `1160`，已交凭证改为「发票、行程单」，再点「运行样例」，检查金额和凭证是否都通过核对。在「系统接入 → 测试调用」可[一次提交业务字段和发票或简历](docs/digital-employees.md#业务系统一次提交字段和附件)，核对票面金额或提取简历正文。也可以[在本机验证发布、签发密钥和外部调用](docs/digital-employees.md#离线验证发布与调用)。

要体验 Prompt 岗位、知识库和 MCP 工具，可用 `QTRADE_STUDIO_DIR=.qtrade/studio npm --prefix console run dev` 保留数据。示例会检测本机 Codex CLI 和 Ollama，模型试运行可能发送输入并消耗额度。详见[模型配置](docs/digital-employees.md#本地使用)。从[开发控制台](http://127.0.0.1:5173/#overview)可查看任务与执行树。连接已有服务及部署方法见 [Web Console 使用指南](docs/console.md)。

### 运行回归测试

在离线控制台打开[评测中心](http://127.0.0.1:5173/#evaluations)，查看同一份[评测集](examples/eval_samples.json)上 Researcher 的 3/3 和 Analyst 的 2/3。点击「新增回归」可定位到 `signature` 的回答差异。自定义断言、设定基线、通过 CLI 接入 CI 的方法见[评测与质量分析](docs/evaluations.md)。

### 启动本地 HTTP 服务

如果要从自己的应用调用 Agent，可以单独启动[示例服务](examples/service.py)。这里的 `QTRADE_API_KEY` 是本地服务的操作员令牌。请与下文 `--live` 使用的模型密钥分开，在独立终端运行。

```sh
export QTRADE_API_KEY="$(openssl rand -hex 32)"
uv run --frozen python examples/service.py
```

服务监听 `127.0.0.1:8000`。打开 [API 文档](http://127.0.0.1:8000/docs) 查看接口。示例中的主管使用离线模型和模拟用量，委派的检查需要人工审批。数字员工单独读取[模型配置](examples/employee_models.py)，业务系统使用岗位专用密钥。完整请求、SSE 续读、Trace、计费和 Prometheus 配置见 [服务化与可观测性](docs/service.md)。

## 用角色配置驱动 Agent

[研究员示例](examples/researcher.py) 加载 [agent.yaml](agents/researcher/agent.yaml) 和 [instructions.md](agents/researcher/instructions.md)，查询模拟数据 A 和 B，得到差值 6。示例中的 `LookupArgs` 用 Pydantic 声明工具入参，运行时会据此生成工具定义并校验模型请求。

在项目根目录可直接复用示例中的工具和离线模型，检查角色能否装配成功。

```python
from examples.researcher import make_agent
from qtrade_agent import AgentSpec

spec = AgentSpec.load("agents/researcher/agent.yaml")
agent = make_agent(spec, mode="offline")
print(spec.name, list(agent.tools))
```

预期输出为 `researcher ['lookup_sample']`。`make_agent` 是示例的装配函数，内部用 `build_agent` 注入工具和模型提供方。省略 `providers` 时，`build_agent` 内置 Codex CLI 和 [Tiny-Jev 本地分类](docs/model-agents.md#用-tiny-jev-做本地分类)。把 `{spec.name: agent}` 传给 `AgentRuntime.open` 即可使用下文的 SDK。配置参数、上下文策略和扩展方式见 [模型与上下文指南](docs/model-agents.md)。

### 用本机 Codex CLI 调试

安装 [Codex CLI](https://developers.openai.com/codex/cli/) 并执行 `codex login`，无需配置模型 API Key。在角色的 `agent.yaml` 中填写账号可用的模型名。把 `name` 改为 `default` 可让 CLI 自选模型。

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

## 源码导航

第一次读代码可以先看[报价示例的执行过程](docs/architecture.md)，再按下表定位具体模块。准备改代码时，参阅[开发指南](docs/development.md)中的测试和构建命令。

| 模块 | 源码 | 职责 |
| --- | --- | --- |
| AgentSpec | [spec.py](src/qtrade_agent/agents/spec.py) · [factory.py](src/qtrade_agent/agents/factory.py) | 角色加载、工具筛选、模型绑定 |
| Model Provider | [base.py](src/qtrade_agent/models/base.py) · [codex_cli.py](src/qtrade_agent/models/codex_cli.py) · [openai_compatible.py](src/qtrade_agent/models/openai_compatible.py) · [ollama.py](src/qtrade_agent/models/ollama.py) · [jev.py](src/qtrade_agent/models/jev.py) | 异步请求、结构化决策与用量 |
| Context | [builder.py](src/qtrade_agent/context/builder.py) | 角色指令、会话历史、工具消息和预算 |
| Tool Registry | [registry.py](src/qtrade_agent/tools/registry.py) · [executor.py](src/qtrade_agent/tools/executor.py) | 工具注册、参数校验与执行前审批检查 |
| Skills | [registry.py](src/qtrade_agent/skills/registry.py) | 技能发现、激活和参考资料读取 |
| MCP | [manager.py](src/qtrade_agent/mcp/manager.py) | stdio 和 Streamable HTTP 客户端、工具发现、资源与提示词 |
| Domain | [models.py](src/qtrade_agent/domain/models.py) | Task、Run、Step、Attempt、AgentEvent 和枚举 |
| Lifecycle | [manager.py](src/qtrade_agent/kernel/lifecycle/manager.py) · [transitions.py](src/qtrade_agent/kernel/lifecycle/transitions.py) | 状态迁移、编号、审计和故障处理 |
| Event | [events.py](src/qtrade_agent/kernel/events.py) | 事务提交后通知订阅者，支持历史回放和游标续读 |
| Engine | [contracts.py](src/qtrade_agent/engine/contracts.py) · [graph.py](src/qtrade_agent/engine/graph.py) | 决策循环、Send 并行分发、RetryPolicy、interrupt 和 checkpoint |
| SDK | [runtime.py](src/qtrade_agent/kernel/runtime.py) | 注册 Agent、管理任务与执行、查询历史 |
| 数字员工 | [工作台](console/src/studio/Studio.tsx) · [接口](src/qtrade_agent/service/employees.py) · [岗位管理](src/qtrade_agent/employees/manager.py) · [角色装配](src/qtrade_agent/employees/agent.py) | 草稿与发布、系统授权、试运行和外部调用 |
| 能力库与知识库 | [能力授权](src/qtrade_agent/employees/library.py) · [制度检索](src/qtrade_agent/employees/knowledge.py) · [文件解析](src/qtrade_agent/service/documents.py) | 只读工具与 Skill 依赖、文档版本和章节引用 |
| Web Console | [前端](console/src/main.tsx) · [资源接口](src/qtrade_agent/service/resources.py) | 运行概览、对话、审批、任务追踪与资源管理 |
| Service | [HTTP API](src/qtrade_agent/service/app.py) | 角色入口管理、任务控制、审批、事件订阅 |
| Observability | [查询](src/qtrade_agent/observability/queries.py) | 执行树、模型用量、预估费用和运行指标 |
| Evaluation | [评测管理](src/qtrade_agent/evaluation/manager.py) · [评分规则](src/qtrade_agent/evaluation/scoring.py) | 版本化数据集、按用例执行和[基线对比](docs/development.md#用同一组输入比较两个角色) |
| Supervisor | [委派与消息](src/qtrade_agent/orchestration/supervisor.py) | 父子 Run、并行委派、结果汇总和审批查询 |
| Governance | [权限策略](src/qtrade_agent/governance/policy.py) | 角色限制、审批和整棵任务树的额度 |
| Workspace | [工作文件](src/qtrade_agent/workspace/manager.py) | 按项目隔离文件、原子写入和目录访问 |
| Session | [会话管理](src/qtrade_agent/session/manager.py) | 会话归档、恢复和消息记录 |
| Memory | [记忆管理](src/qtrade_agent/memory/manager.py) | 会话与工作空间记忆、检索、过期和快照 |
| Artifact | [产物管理](src/qtrade_agent/artifacts/manager.py) | 版本、完整性校验、发布和跨任务复用 |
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
- `await rt.runs.cancel(run.id)` 请求取消，已成功的操作会保留。`await rt.tasks.rerun(task.id)` 对已结束的普通根任务创建新的 Run、线程和操作标识，旧记录可从 `await rt.runs.list(task.id)` 查询。子任务由主管管理，评测用例通过新评测重复执行。
- 进程异常退出后，使用相同目录、Agent 版本、工具配置和 Settings 重新打开。通过 `await rt.tasks.list()` 查找 `latest_run_id`，用 `await rt.runs.get(run_id)` 检查状态。对遗留的 running、queued、cancelling 调用 `await rt.runs.recover(run_id)`，然后调用 wait。若根 Run 停在 `waiting / subagent`，可对根调用 `recover`，再通过 `await rt.supervisor.pending(run.id)` 找到需要审批或对账的子 Run。处理后调用 `await rt.runs.wait(run.id)` 汇总结果。

### 审批与外部写入

[请求幂等、业务结果验收和审批有效期](docs/service.md#请求幂等)包含 SDK 示例与 HTTP 重试约定。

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

- 默认 `Settings(max_rounds=12, max_attempts=3, timeout_seconds=60, retry_delay=0.1)`。轮数含最终决策。仅决策和读取中的 TimeoutError、ConnectionError 启用节点重试，尝试上限包含首次。审批等待不占用执行中的超时时间。启用 `single_attempt=True` 的模型适配器将多次尝试的时间合并到一次调用，见[模型指南](docs/model-agents.md#用-codex-cli-调试)。
- 每个数据目录由一个 Runtime 独占。业务状态与事件共用 `lifecycle.sqlite` 事务，图检查点由 `graph.sqlite` 单独提交，`owner.sqlite` 提供进程锁。适用于本机开发和测试，尚未实现分布式租约、PostgreSQL 适配与迁移。请保管好本地数据，输入、工具结果和错误可能包含敏感信息。
- Agent 版本由接入方维护。决策或工具实现变更时应更新版本。配置式 Agent 可以按 `session_id` 注入近期成功对话，默认关闭。通过 `context.memory_items` 启用显式写入的记忆，默认值为 0。
- [生命周期设计草案](docs/agent-lifecycle.md) 描述长期目标。[运行时测试](tests/test_runtime.py) 、[进程故障测试](tests/test_recovery.py) 和 [模型测试](tests/test_model_agents.py) 展示已实现的行为。
