# QTrade Agent 生命周期设计草案

> 本文保留最初的设计目标。了解当前实现请先看[报价示例的执行过程](architecture.md)和[运行状态与排障](development.md#运行状态与排障)。例如，当前运行时依靠 SQLite 锁独占数据目录，尚未实现分布式租约。

适用于 Python + LangGraph Graph API。第一版以独立任务为执行单位，支持工具并行、失败重试、人工审批和进程恢复。以下状态和编号是应用层约定。

## 1. 对象和归属

```text
Session（可选，会话）
└── Task（目标与验收条件）
    └── Run（一次独立执行，冻结配置）
        ├── Invocation（一次调用图，含启动或恢复）
        └── Step（一次逻辑动作，可有多个前置步骤）
            └── Attempt（该动作的一次实际执行，关联 Invocation）
```

| 对象 | 标识 | 创建时机 | 保持不变的边界 |
| --- | --- | --- | --- |
| Session | session_id | 创建会话 | 可以包含多个独立目标，定时任务可无会话 |
| Task | task_id | 用户或调度器提出目标 | 同一目标与验收口径可重跑，改变目标则建关联任务 |
| Run | run_id | 开始一次独立执行 | 等待、审批和故障恢复保留原 Run，终态后重跑创建新 Run |
| Invocation | invocation_id | 每次调用图 | 用于关联一次 invoke 或一整次 stream 的日志，可跨多个 Step |
| Step | step_id | 调度一个逻辑动作 | 相同输入与意图的重试沿用，循环下一轮、修改参数或并行分支各自新建 |
| Attempt | attempt_id | 每次进入受追踪的动作节点 | 每次进入都有新记录，以 reason 区分 initial、retry、resume 和 recover |

Run 内的 Step 用依赖关系表示先后。展示序号只用于排序，不用于判断并发、因果关系或去重。第一版每个 Task 最多一个活跃 Run，每个 Run 最多一个持有有效执行租约的 Invocation，图内允许并行。

## 2. 运行时边界

| 模块 | 职责 |
| --- | --- |
| agent | 加载 AgentSpec，解析角色、技能版本、工具权限和模型配置 |
| kernel/lifecycle | 校验状态迁移，分配业务 ID，处理启动、恢复、取消和重跑 |
| runtime/langgraph | 构图、条件路由、并行分发、节点重试、interrupt 和 checkpoint |
| context | 按会话、任务、角色与 token 预算选取上下文 |
| capabilities | 按需加载 Skill，统一执行本地工具及 MCP 工具 |
| governance | 工具授权、审批、预算、审计和外部操作去重 |

由 LangGraph 驱动循环。建议图结构为 START → 装配上下文 → 模型决策 → 路由。路由选择结束、调用技能、请求审批或分发工具，执行结果回到上下文装配。审批节点与实际写操作分离。

只有需要独立展示、恢复、计费或重试的动作才建 Step，例如一次模型决策、一次工具调用、一次审批。纯路由和模板渲染可仅记录 trace。Skill 是方法和资源包，MCP 是接入协议，两者都不固定对应一个 Step。

## 3. 状态与控制命令

| 对象 | 状态迁移 |
| --- | --- |
| Task | created → active → succeeded / failed / cancelled。显式重跑时重新进入 active，保留历史 Run。展示等待原因时读取活跃 Run |
| Run | queued → running ↔ waiting。成功验收进入 succeeded，确定不可恢复进入 failed。活跃状态可进入 cancelling → cancelled |
| Step | pending → running → succeeded / failed。运行中可进入 waiting 或 retrying，再回到 running。未执行可 skipped，确认停止可 cancelled |
| Attempt | running → succeeded / failed / timed_out / interrupted / cancelled / unknown。unknown 表示执行失联且结果待核实，核实后追加对账事件 |

- **start** 创建 Run，冻结输入、角色、图、Skill 和模型配置版本。运行时仍要检查当前有效权限。
- **retry** 同一 Step 创建新 Attempt。仅对认可的瞬时故障启用节点 RetryPolicy。重试用尽后才判 Step 失败，图可选择降级、重新规划或结束。不同参数的新动作使用新 Step。
- **resume** 审批完成后用相同 thread_id 和 Command(resume=...) 继续。触发 interrupt 的 Attempt 记 interrupted，再入节点记 resume，不消耗应用的失败重试预算。审批通过或拒绝均可成功完成审批步骤，后续路由依据决策。并发审批按 interrupt_id 匹配。
- **recover** 进程丢失后先取得新租约，核对 checkpoint、未完成 Attempt 和外部操作，确认可安全继续后用原线程从已保存进度恢复。仅重入的动作增加 Attempt。失联期间不直接判 Run 失败。
- **cancel** 停止分发新动作，向活跃执行请求取消，核对在途副作用后才完成取消。取消不撤销已成功的外部操作。
- **rerun** 在原 Task 下创建新 Run 和干净线程，记录 source_run_id。需要复用旧产物时显式传入引用。重跑含写操作的任务必须重新核实业务意图。

并行时由图的整体进度决定 Run 状态。只有图暂停且有待处理的中断时才进入 waiting。单个 Step 失败不会直接决定 Run 失败。图到达 END 后仍需校验业务结果，不能只凭函数正常返回报告成功。

## 4. LangGraph 映射

| 应用概念 | 实现约定 |
| --- | --- |
| Task | 自有业务实体。LangGraph 的 task_id 单独记为 lg_task_id |
| Run | 默认每个 Run 一个根 thread_id，可直接取业务 run_id。跨 Run 的对话和记忆由 Session 与 Store 显式注入 |
| Invocation | 记录本次图调用和可用的引擎 run_id，命名为 lg_run_id |
| Step | 在上游规划或分发时生成 step_id，随状态或 Send 载荷传递，在进入可重试节点前持久化。一个 super-step 可包含多个并行 Step |
| Attempt | 节点包装器独立落库。runtime.execution_info.node_attempt 记录为引擎局部序号，应用单独分配 step 内递增的 attempt_no |
| Checkpoint | 由 checkpointer 保存图状态，业务日志只记录关联的 thread_id、checkpoint_ns、checkpoint_id |

采用一个工具调用一个可重试节点实例的分发方式，避免一个工具超时导致整批工具重做。若改用批量节点，应在工具调用边界另做追踪与去重。SDK 内部网络重试记为 trace 细节，不重复计入节点 Attempt。

## 5. 存储和一致性

- 业务库保存 tasks、runs、steps、attempts、审批与生命周期事件。Invocation 初期可只在事件中记录。约束包括唯一的 (task_id, run_no)、(step_id, attempt_no) 和命令去重键。创建 Attempt 时原子分配序号。
- Checkpointer 保存恢复所需状态，包括已分配的动作标识、消息、计划、待审批项与结果引用。长期记忆使用 Store，大文件只传引用。避免将完整日志、连接对象或密钥写入图状态。
- 在节点包装器中先持久化 Attempt 开始，再执行动作。捕获中断时记录 interrupted 并原样抛回 LangGraph，普通异常记录后同样交还引擎。失败节点的图状态更新可能被丢弃，不能仅靠 GraphState 保存失败历史。
- 业务状态和事件同事务写入。图检查点与业务数据库可能分开提交，恢复时按动作 ID 对账。已成功且具备可复用输出的动作可直接读取结果，避免重复执行。
- 外部写操作先持久化 operation_id，同一业务意图在重试和恢复中复用，禁止使用 attempt_id 去重。若外部系统既不支持幂等也无法查询结果，超时后进入 waiting 等待核实，禁止自动重发。

## 6. 第一版验收场景

| 场景 | 期望 |
| --- | --- |
| 同一轮并行查询 A、B，B 超时一次后成功 | 2 个查询 Step，A 有 1 个 Attempt，B 有 2 个，A 不重做 |
| 先审批后写入 | 审批前后同一 Run 和审批 Step，2 个 Invocation，审批 Attempt 分别为 interrupted 和 succeeded，写入只执行一次 |
| 模型第二轮调用同名工具但变更参数 | 创建新 Step，首次 Attempt 序号为 1 |
| 外部写入后进程崩溃，未收到回执 | 恢复后按 operation_id 核对，结果未知时暂停 |
| 已失败任务重新执行 | Task 不变，新 Run、新线程，原失败记录保留 |
| 同一审批回调重复投递 | 只有一次有效恢复，重复请求返回已处理结果 |

## 参考

- [LangGraph 持久化与线程](https://docs.langchain.com/oss/python/langgraph/persistence)
- [Checkpointer 与并行写入](https://docs.langchain.com/oss/python/langgraph/checkpointers)
- [节点重试、执行信息与幂等](https://docs.langchain.com/oss/python/langgraph/fault-tolerance)
- [中断与恢复](https://docs.langchain.com/oss/python/langgraph/interrupts)
