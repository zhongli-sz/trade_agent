# 跟着一次运行读源码

[返回首页](../README.md) · [开发与排障](development.md) · [生命周期设计草案](agent-lifecycle.md)

在项目根目录运行 `uv run --frozen python examples/demo.py`，对照[示例源码](../examples/demo.py)和终端末尾的步骤记录阅读。这个例子只用三个异步函数就能展示运行时的核心分工。应用用 `decide` 决定下一步，用 `quote` 查报价，用 `draft` 生成草稿。运行时负责安排调用、保存结果和处理暂停。

## 从哪里进入运行时

```mermaid
flowchart TD
    UI["Web Console"] -->|HTTP / SSE| API["FastAPI 服务"]
    API --> Employees[数字员工管理] --> RT
    API --> RT["AgentRuntime"]
    App["Python 应用或示例"] --> RT
    RT --> Graph["LangGraph 执行图"]
    Graph --> Decision["Python 回调或 ModelAgent"]
    Graph --> Actions["本地工具、技能、MCP 或子任务"]
    RT --> Life["Lifecycle 状态管理"]
    Graph --> Life
    Life --> DB[("lifecycle.sqlite")]
    Graph --> CP[("graph.sqlite")]
```

- **直接使用 SDK** 时，从 [AgentRuntime.open](../src/qtrade_agent/kernel/runtime.py) 看起。应用传入数据目录和角色映射。示例注册名是 `demo`，所以创建任务时使用 `rt.tasks.create("demo", ...)`。
- **通过浏览器提交任务** 时，从 [前端请求](../console/src/api.tsx) 跟到 [FastAPI 路由](../src/qtrade_agent/service/app.py)。服务持有 Runtime，负责认证、入口控制和事件推送。浏览器通过 API 读取状态。
- **换成模型决策** 时，[build_agent](../src/qtrade_agent/agents/factory.py) 把角色配置绑定到模型提供方和允许的工具。[上下文构建器](../src/qtrade_agent/context/builder.py) 准备消息。两种决策方式都返回 [Decision](../src/qtrade_agent/engine/contracts.py)，每轮给出一组动作或最终答案。

## 为什么一个任务有 7 个步骤、9 次尝试

`tasks.create` 保存目标，`runs.start` 启动一次后台执行。下表中的编号来自 `Step.sequence`，名称与示例输出一致。

| Step | 发生了什么 | Attempt 记录 |
| --- | --- | --- |
| 1 · demo | 第一轮决策还没有观察结果，提出两条查询 | 1 次成功 |
| 2 · quote | 查询 A，得到 12 | 1 次成功 |
| 3 · quote | 查询 B，第一次主动抛出 `TimeoutError`，第二次得到 18 | 超时后重试，共 2 次 |
| 4 · demo | 第二轮决策汇总两条结果，请求 `draft(total=30)` | 1 次成功 |
| 5 · approval | 草稿工具声明了 `requires_approval=True`，示例收到暂停后提交同意 | 中断后继续，共 2 次 |
| 6 · draft | 获批后生成草稿文本 | 1 次成功 |
| 7 · demo | 第三轮决策把草稿文本作为最终答案返回 | 1 次成功 |

这里有 **1 个 Task、1 个 Run、2 次图调用**。Task 记录目标，Run 记录一次独立执行。首次启动和审批后继续各分配一个 `invocation_id`，沿用同一个 Run 和 LangGraph 线程。Step 是一个逻辑动作，Attempt 是执行它的一次尝试。步骤 3 和 5 各多一次尝试，原因分别是 `retry` 和 `resume`。这些对象的字段见[领域模型](../src/qtrade_agent/domain/models.py)。

### 为什么 A 没有跟着 B 重试

在 [engine/graph.py](../src/qtrade_agent/engine/graph.py) 里按以下顺序阅读。

1. `build_graph` 定义节点和路由。`decide` 调用角色并校验动作。即便使用 Python 回调，决策步骤的类型也叫 `model_call`，这里只执行了本地函数。
2. `prepare` 调用 [Supervisor.authorize](../src/qtrade_agent/orchestration/supervisor.py) 检查整批权限和额度，再为每个动作规划独立的 Step。A、B 的 `depends_on` 都指向第一轮决策。编号先后只反映规划顺序。
3. `dispatch` 用两个 `Send` 分发到 `tool` 节点。`execute_tool` 通过 `tracked` 记录每次尝试。B 的瞬时错误触发该节点的重试，A 已成功的结果保留。
4. 两个分支返回的 `observations` 合并，进入下一轮 `decide`。可对照[并行与重试测试](../tests/test_runtime.py)中的 `test_parallel_retry_and_event_cursor` 查看调用次数和事件断言。

### 为什么审批后没有重复生成草稿

`approval` 用 `interrupt` 暂停图。此时 `draft` 已有 Step，还没有 Attempt。示例读取 `waiting_payload`，用本次的 `interrupt_id` 调用 `runs.resume`。[Runs._drive](../src/qtrade_agent/kernel/runtime.py) 把决定送回原线程，审批节点再次进入，[执行器](../src/qtrade_agent/tools/executor.py) 核对审批记录后才调用工具。

示例仅生成内存文本。接入有外部副作用的工具时须声明 `write=True`，独占一轮，使用 `operation_id` 关联外部回执。结果不明时保持暂停，核实成功后才能补入回执。详见[审批与外部写入](../README.md#审批与外部写入)。

## 数字员工怎样复用执行图

1. [工作台路由](../src/qtrade_agent/service/employees.py)将草稿调试、接入测试和外部调用交给 [Employees.execute](../src/qtrade_agent/employees/manager.py)。调试核对当前 `revision`，接入测试核对当前发布的 `version` 和系统名，外部调用从密钥确定系统身份。
2. [岗位装配](../src/qtrade_agent/employees/agent.py)把快照编译为 `ModelAgent`。内部注册名形如 `employee.<id>.draft-3` 或 `employee.<id>.v2`。这些角色不出现在普通 HTTP 入口列表里。新请求会创建 Task 和 Run，带同一幂等键的重试复用原执行，`employee.invoked` 事件记录岗位、修订号、发布版本、来源和模式。
3. 规则岗位的决策，以及预先安排内置能力、知识检索或加载 Skill 的首轮决策，标记为 `local_decision`。这些步骤仍有 Attempt，跳过 `model.completed`。后续工具和模型步骤沿用同一张图。
4. 岗位快照保存授权的文档 ID。[检索工具](../src/qtrade_agent/employees/knowledge.py)执行时读取文档最新版。因此比较两次调用时，既要看岗位 `version`，也要看 `citations` 中每份制度的版本。参见[员工手册示例](digital-employees.md#维护员工手册和其他制度)。

## 怎么查看一次运行

`start` 返回启动时的快照。以下片段可以放在示例的 `async with AgentRuntime.open(...)` 内，在原有审批循环结束后查看最终状态、各步骤依赖和尝试次数。

```python
result = await rt.runs.get(run.id)
print(result.status, result.output, result.error)
steps = await rt.steps.list(run.id)
numbers = {step.id: step.sequence for step in steps}
for step in steps:
    parents = [numbers[key] for key in step.depends_on]
    attempts = await rt.attempts.list(step.id)
    print(step.sequence, step.name, parents, len(attempts))
```

预期两次查询的依赖都是 `[1]`，第 4 步的依赖是 `[2, 3]`。如果关心事件发生的先后，用 `rt.events.history(run.id)`。事件的 `sequence` 在整个数据目录内递增，过滤到单次 Run 后可以跳号。实时订阅在暂停或结束时返回，继续执行后用上次收到的序号作为 `after` 重新订阅。见[事件实现](../src/qtrade_agent/kernel/events.py)。

多角色场景下，一次委派在主管侧占一个 Step，同时产生独立的子 Task 和 Run。用 `rt.observability.trace(run.id)` 展开执行树，或用 `rt.events.history(run.id, tree=True)` 查看整棵树的事件。主管可以成功汇报子任务的失败，判断复核结果时还要看子 Run 的状态。参见[多 Agent 协作](multi-agent.md)。

## 进度保存在哪里

以 `.qtrade/demo/` 为例，目录由 [Repository](../src/qtrade_agent/persistence/sqlite.py) 和运行时共同管理。

| 位置 | 保存的内容 | 何时用到 |
| --- | --- | --- |
| `lifecycle.sqlite` | 任务、运行、步骤、尝试、事件、记忆、产物、岗位草稿与快照、调用密钥摘要和知识库版本等业务数据 | [Lifecycle](../src/qtrade_agent/kernel/lifecycle/manager.py) 把状态变更和对应事件放在同一事务中，供查询和回放 |
| `graph.sqlite` | LangGraph 检查点 | 通过 `thread_id` 找回图进度，当前取值与 Run ID 相同 |
| `owner.sqlite` | SQLite 写锁 | 同一目录只允许一个 Runtime 持有，进程结束时释放 |
| `workspaces/<id>/files/` | 按需创建的可编辑工作文件 | [工作空间示例](../examples/research_workspace.py) 把 CSV 产物导出到这里，已发布的版本仍在业务库中 |

业务状态和图检查点分开提交。进程中断后，以原角色和配置打开同一目录，先检查 Run 状态。恢复原 Run 时，`tracked` 可以复用已成功步骤的输出。对终态任务执行 `tasks.rerun` 则会新建 Run 和操作标识。涉及外部写入时，先核实是否确实要再次执行。具体操作见[运行状态与排障](development.md#运行状态与排障)。
