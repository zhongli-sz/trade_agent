# 多 Agent 协作

用 `uv run --frozen python examples/supervisor.py` 运行[离线示例](../examples/supervisor.py)。主管同时派出分析员和质检员。分析员生成报告，质检员统计缺失值。两者返回后，主管仅把报告的 Artifact ID 交给复核员。每次运行的记录保存在 `.qtrade/supervisor/`。

## 角色与委派

同一个 Agent 可以接收上级任务，也可以继续委派。把可委派的直属角色写进 `subagents`，名称对应 `AgentRuntime.open` 的注册键。所有被引用的角色都要在打开 Runtime 时注册。没有下属的角色默认看不到委派工具。

```yaml
name: lead
version: "1"
instructions: instructions.md
subagents: [analyst, quality, reviewer]
permissions:
  allow_writes: false
  require_approval: [delegate]
```

用 `AgentSpec.load` 和 `build_agent` 加载配置。模型会看到内置的 `delegate` 工具，不用在 `tools` 重复声明。请求包含 `agent`、`task` 和可选的 `artifact_ids`。角色指令应说明各下属的专长、需要传递的数据，以及遇到失败时如何处理。

回调 Agent 使用相同的接口。将下列决策函数绑定为 `Agent(decide, {}, subagents=("analyst", "quality"))`。

```python
from qtrade_agent import Action, Decision


async def decide(question, observations):
    if not observations:
        return Decision(
            actions=[
                Action.delegate("analyst", "计算样本差值"),
                Action.delegate("quality", "检查缺失值"),
            ]
        )
    results = [item["result"] for item in observations]
    if any(item["status"] != "succeeded" for item in results):
        return Decision(answer="子任务未全部完成，请检查运行记录")
    return Decision(answer="；".join(item["output"] for item in results))
```

同一轮的委派通过 LangGraph `Send` 并行分发。普通工具和委派需要分轮执行。每条委派在父 Run 里对应一个 `StepType.SUBAGENT`，并创建独立的子 Task、Run 和检查点。父 Step 的 ID 唯一关联子 Task。恢复时沿用已有子 Run。外部应用可以重跑根 Task，不能单独重跑子 Task。

结果按请求顺序进入下一轮决策。每条结果包含 `agent`、`task_id`、`run_id`、`status`、`output` 和 `artifacts`。子任务失败或被单独取消时，主管仍可根据状态做决定。父 Step 成功表示收到结果，业务是否成功要检查子 Run 的 `status`。子任务的异常详情保留在其自身的 Run 中。

## 数据与通信

- 子任务继承 Workspace，使用独立的执行上下文，`session_id` 为空。它不会自动获得父角色的会话历史、记忆快照、模型消息或工具轨迹。子角色可按自身配置召回该工作空间里属于自己的记忆。
- 主管可转交当前任务的输入附件、本次运行中工具生成的产物和先前成功委派返回的产物。用 `Action.delegate("reviewer", "复核", artifact_ids=(key,))` 显式传递。子任务通过 `current_tool_context()` 读取所附文件。委派结果只附成功子任务的产物引用。正文、敏感数据仍可能经角色主动填写的任务描述或答案传递。
- `await rt.supervisor.children(root.id)` 返回直属子 Run。用 `parent_run_id`、`parent_step_id` 和 `root_run_id` 追踪来源。根 Run 的这些字段为空。Token 用量分别记在各自 Run 上。
- `await rt.supervisor.messages(root.id)` 根据已持久化的直属任务和结果按时间生成 `AgentMessage`，包括发送方、接收方、内容和附件 ID。通信采用请求和回复，兄弟角色通过主管转交信息。没有独立消息队列或任意角色之间的广播。
- `rt.events.history(root.id)` 包含 `delegation.started` 和 `delegation.completed`。子任务的工具、审批和模型事件使用子 Run ID 查询。执行策略会记录 `policy.evaluated` 或 `policy.denied`。

## 权限与额度

在 `AgentRuntime.open(..., governance=Governance(...))` 设置全局策略。角色在 YAML 或 `Agent(..., permissions=Permissions(...))` 中追加限制。子角色使用自己绑定的工具。全局、所有祖先和当前角色的显式限制共同生效，任何一层禁止的操作都无法由下一层重新启用。

| 配置 | 默认值 | 范围 |
| --- | --- | --- |
| `deny_tools` | 空 | 按注册名禁用工具，包括 `delegate`、技能工具和 MCP 工具 |
| `deny_agents` | 空 | 限制目标角色。全局配置也适用于直接启动的根角色 |
| `allow_writes` | `True` | 关闭时拒绝声明为 `write=True` 的工具 |
| `require_approval` | 空 | 按工具名为整批动作增加审批。原有的写入和工具审批仍然生效 |
| `max_depth` | 3 | 根深度为 0，同时禁止沿祖先链递归委派同名角色 |
| `max_parallel` | 4 | 单个角色每轮最多同时委派的数量 |
| `max_children` | 16 | 整棵 Run 树累计计划的委派数 |
| `max_tool_calls` | `None` | 整棵 Run 树累计计划的普通工具和技能调用数，默认不限 |

最后四项仅在全局设置。运行时在分发前检查整批动作，违规会让发起该轮的 Run 失败。额度按已计划的 Step 计数，拒绝审批也占用额度，同一 Step 的重试或恢复不会重复计数。这里的权限作用于已注册的调用路径。仍需信任 Python 回调和工具实现，正确标注写操作，并在外部系统实施授权。

## 等待、恢复与取消

子任务遇到审批或写入对账时，父 Run 暂停在 `waiting / subagent`。同批次可有多个暂停的子任务。先查出待处理的 Run，向操作人展示每个请求。

```python
from qtrade_agent import WaitingReason

root = await rt.runs.wait(root.id)
for item in await rt.supervisor.pending(root.id):
    if item.waiting_reason == WaitingReason.APPROVAL:
        print(item.id, item.waiting_payload["interrupt_id"], item.waiting_payload["actions"])
    elif item.waiting_reason == WaitingReason.RECONCILIATION:
        print(item.id, item.waiting_payload["operation_id"])
```

针对具体请求调用 `await rt.runs.resume(item.id, interrupt_id=interrupt_id, approved=user_decision)`。对账时，只有确认外部操作成功后才调用 `await rt.runs.reconcile(item.id, operation_id=operation_id, output=verified_receipt)`。随后调用 `root = await rt.runs.wait(root.id)`，它会逐层汇总已完成的分支。如果仍在等待，再查询 `pending`。

- 取消根 Run 会向下取消未完成的分支。若任一分支存在执行中或结果未知的外部写入，整次取消都会被拦截，先核实该操作。
- 重启后以相同配置打开数据目录。对遗留的运行中、排队中、取消中或正在等待子任务的根 Run 调用 `await rt.runs.recover(root.id)`，随后调用 `wait`。普通审批和对账可直接按原 ID 处理。恢复会比对治理配置和可达角色的快照，回调或工具实现变化时需主动更新版本。
- 运行时沿用单进程独占 SQLite 目录的方式。父子 Run 在同一事件循环并发执行。模型和工具调用分别受超时限制，主管等待子任务的时间不计入单次工具超时。
