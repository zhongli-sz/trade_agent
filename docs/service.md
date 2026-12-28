# HTTP 服务与可观测性

通过 [Web Console](console.md) 可以直接在浏览器创建任务、审批和查看执行树。评测集和批量回归使用同一套认证，接口、离线示例和 CI 退出码见[评测与质量分析](evaluations.md)。

## 选择调用入口

| 目标 | 入口 | Bearer 凭据 |
| --- | --- | --- |
| 启动普通 Agent 任务 | `POST /v1/tasks`，再调用 `POST /v1/tasks/{id}/runs` | 操作员令牌 |
| 编辑、调试或发布岗位，管理授权与文档 | [工作台管理接口](digital-employees.md#管理接口)，前缀 `/v1/digital-employees` | 操作员令牌 |
| 同时提交业务字段和发票、简历等附件 | [`POST /v1/digital-employees/{id}/invoke`](digital-employees.md#业务系统一次提交字段和附件)，使用 multipart 表单提交 `input` 和 `files` | 该岗位为该系统签发的密钥 |
| 让业务系统调用已发布岗位 | `POST /v1/digital-employees/{id}/invoke`，同步返回交付结果和 `run_id` | 该岗位为该系统签发的密钥 |

操作员可通过 `POST /v1/digital-employees/{id}/test` 核对发布版本与输入。验证调用方密钥时应实际请求 `/invoke` 接口，无附件时正文直接提交岗位输入对象。两种凭据不能互换。参见[离线验证发布与调用](digital-employees.md#离线验证发布与调用)。

## 在本机跑通一次委派和审批

在项目根目录使用同一个终端运行以下命令。先启动服务，看到 Uvicorn 启动完成后再运行客户端。两者从同一个环境变量读取临时令牌。

```sh
uv sync --frozen
export QTRADE_API_KEY="$(openssl rand -hex 32)"
.venv/bin/python examples/service.py &
server_pid=$!
```

```sh
.venv/bin/python examples/service_client.py
```

[服务端](../examples/service.py) 只监听本机，默认使用 8000 端口和 `.qtrade/service/`。可以通过 `QTRADE_PORT` 和 `QTRADE_DATA_DIR` 覆盖。[客户端](../examples/service_client.py) 创建 Task，启动 Run，订阅整棵执行树的事件，然后展示待审批动作。输入 `y` 会执行只读样本检查，其他输入会拒绝。主管收到子任务结果后自动汇总。拒绝审批时检查工具不会执行，子 Run 为 `failed`。示例主管仍会完成汇报，所以根 Run 可为 `succeeded`。判断复核是否通过时应读取子 Run 的状态。

批准后应看到 3 条样本和差值 6。主管调用离线模型两次，模拟输入合计 200 Token，输出 40 Token。按示例单价估算合计 0.00028 美元。这次主管委派不会请求外部模型。该服务中的数字员工有[独立的模型配置](digital-employees.md#本地使用)。

查看 [Swagger UI](http://127.0.0.1:8000/docs) 或用命令查询。调试结束后停止本次启动的服务。

```sh
curl -fsS -H "Authorization: Bearer $QTRADE_API_KEY" http://127.0.0.1:8000/v1/runs
curl -fsS -H "Authorization: Bearer $QTRADE_API_KEY" http://127.0.0.1:8000/metrics
kill "$server_pid"
unset QTRADE_API_KEY
```

## 接入已有角色

将已经绑定工具、模型和技能的角色传入应用工厂。FastAPI 在 lifespan 内打开并关闭唯一的 Runtime。使用一个 Uvicorn worker，避免两个进程争用同一 SQLite 目录。

```python
import os

from qtrade_agent import Governance, ModelPrice
from qtrade_agent.service import create_app

app = create_app(
    ".qtrade/service",
    agents={"lead": lead, "reviewer": reviewer},
    entrypoints={"lead"},
    api_key=os.environ["QTRADE_API_KEY"],
    governance=Governance(max_depth=2, max_parallel=3),
    prices={("offline", "demo"): ModelPrice(input_per_million="1", output_per_million="2")},
)
```

默认只有未被其他角色列为子角色的 Agent 能直接启动。显式 `entrypoints` 可指定其他入口，全局 `deny_agents` 仍然生效。HTTP 只允许操作已注册的角色。暂停入口会阻止新建 Task、首次启动和重跑，已运行的任务、待审批任务及内部委派仍可继续。开关按角色名持久化，重新打开服务后仍有效。

## 请求约定

以下接口和 `/metrics` 使用 `Authorization: Bearer <操作员令牌>`。健康检查 `GET /healthz`、文档和 OpenAPI 描述公开。以下业务路由均省略 `/v1` 前缀。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /agents`、`GET /agents/{name}` | 查看版本、模型、工具、下属角色以及能否直接启动 |
| `PUT /agents/{name}/availability` | 发送 `{"enabled":false}` 暂停入口，发送 `{"enabled":true}` 恢复 |
| `POST /tasks` | 发送 `{"agent":"lead","input":"复核模拟样本"}`，可附加 `workspace_id`、`session_id` 和 `input_artifact_ids` |
| `GET /tasks`、`GET /tasks/{id}` | 列表按创建顺序排列，可按工作空间和会话过滤 |
| `POST /tasks/{id}/runs`、`POST /tasks/{id}/rerun` | 首次启动或对终态 Task 重跑，返回 202 和新 Run |
| `GET /runs`、`GET /runs/{id}` | 查看状态和结果，列表从新到旧，可按 `task_id`、`workspace_id`、`status` 过滤 |
| `POST /runs/{id}/cancel`、`POST /runs/{id}/recover` | 级联取消、显式恢复中断的运行 |
| `GET /pending`、`GET /runs/{id}/pending` | 全局或当前执行树的待审批、待对账 Run。全局可按工作空间过滤 |
| `POST /runs/{id}/resume` | 发送 `{"interrupt_id":"…","approved":true}`，必须使用真实布尔值 |
| `POST /runs/{id}/reconcile` | 确认外部写入成功后发送 `{"operation_id":"…","output":{"receipt":"…"}}` |
| `GET /runs/{id}/events`、`GET /runs/{id}/stream` | 读取事件历史、订阅 SSE |
| `GET /runs/{id}/trace`、`GET /runs/{id}/messages` | 查看嵌套执行树、当前主管的直属委派请求及回复 |
| `GET /runs/{id}/usage`、`GET /usage` | 当前执行树、全局或指定 `workspace_id` 的用量和费用 |
| `GET /metrics` | 返回 JSON 运行概览，完整路径为 `/v1/metrics` |

任务、运行和全局待办列表接受 `offset` 和 `limit`。默认返回 100 条，最多 500 条。401 表示令牌无效，403 表示权限不足，404 表示目标不存在，409 表示当前状态与操作冲突，422 表示请求参数无效。202 仅表示请求已接受。最终状态以 Run 为准。

## 请求幂等

创建任务、启动、重跑以及数字员工的 `debug`、`test`、`invoke` 均接受可选 HTTP 头 `Idempotency-Key`，SDK 对应参数为 `idempotency_key`。键长 1 至 200 个字符，不能全为空白。为一次业务提交生成一个键，响应丢失时带原键和原内容重试。控制台在这些请求遇到网络错误时自动用同一键重试一次。再次点击主动执行会生成新键。

| 操作 | 键的作用域 | 重试结果 |
| --- | --- | --- |
| `POST /tasks` | 工作空间 | 返回原 Task 的当前状态。角色、输入、会话、附件 ID 或验收条件不同会返回 409 |
| `POST /tasks/{id}/runs`、`rerun` | Task 与操作类型 | 返回原 Run 当前状态。首次启动和主动重跑分别计键 |
| 数字员工 | 岗位、调用系统和调用模式 | 共用执行中的 Run 或复用历史版本的交付结果。重新校验调用权限，同键修改内容返回 409 |

键摘要和目标记录在同一 SQLite 事务中提交，随数据目录保留，重启后仍有效。JSON 对象字段顺序不影响识别。附件按原始业务字段、上传顺序、表单字段名、文件名和文件内容摘要识别。未传键仍沿用原有行为。已提交的失败也会复用，主动重跑及换键重提可能再次写入外部系统。若数字员工执行进程中断，重试会返回带原 Run ID 的 409，操作员需先检查并恢复原 Run。

## 业务结果验收

普通角色可以在 `Agent` 或 `AgentSpec` 配置 `acceptance`。任务可追加条件，不能覆盖角色要求。数字员工自动按事项检查交付字段和配置的内置工具、知识检索及技能加载。以下示例假设已注册 `reporter` 及对应工具。

```python
from qtrade_agent import Acceptance

task = await rt.tasks.create(
    "reporter", "生成月报并投递",
    idempotency_key="report-2026-12",
    acceptance=Acceptance(
        required_fields=("summary",),
        required_tools=("query",),
        required_artifacts=("report.csv",),
        required_receipts={"send": {"sent": True}},
    ),
)
run = await rt.runs.start(task.id, idempotency_key="report-2026-12")
result = await rt.runs.wait(run.id)
```

HTTP 创建任务时可传同结构的 `acceptance` JSON 对象。各项均可选，至少指定一项。

- `required_fields` 检查最终 JSON 对象的非空顶层字段，允许数字 0 和布尔假。
- `required_tools` 要求本次 Run 有对应的成功工具步骤。`required_artifacts` 按名称检查本次 Run 的产物及内容完整性。
- `required_receipts` 仅采信标记为写入的工具结果或核实后补录的回执。同名写入至少执行一次，每次都必须匹配指定字段的类型和值。工具和对账方负责提供可信回执。
- `require_children: true` 要求至少一次委派且直属子 Run 全部成功。

验收条件在启动时保存，正常完成和检查点恢复共用同一验收逻辑。验收产生 `acceptance.passed` 或 `acceptance.failed` 事件。未通过时 Run 为 `failed`，`output` 为空，`acceptance_failures` 列出缺项。已发生的外部写入不会自动撤销。未配置条件的普通任务保持原有成功判定。

## 审批有效期与资源版本

审批默认有效 24 小时，可在启动时传入 `Settings(approval_ttl_seconds=3600)` 等配置。待审批 Run 的 `waiting_payload` 包含 UTC 截止时间 `expires_at`，以及和 `actions` 逐项对应的 `resource_versions`。未配置版本读取器的操作对应 `null`，仅检查有效期、权限和操作参数。

本地工具可以用只读异步回调读取版本。注册回调即启用审批。回调应返回稳定、非敏感的版本字符串，例如文件内容摘要或业务对象 ETag。以下示例中的 `store` 由业务系统提供。

```python
from qtrade_agent import Tool, current_tool_context

async def revision(args):
    return await store.etag(args["id"])

async def save(args, operation_id):
    return await store.update(
        args["id"], args["value"],
        if_match=current_tool_context().approved_version,
        idempotency_key=operation_id,
    )

tool = Tool(save, write=True, resource_version=revision)
```

发起审批时保存版本。提交批准时若已过期、资源变化或旧记录缺少绑定，接口返回 409，并在原 Run 内生成新 `interrupt_id` 与 `approval.renewed` 事件。重新查询待办、核对新版本并再次人工批准。到期检查在批准时触发，没有后台定时通知。版本读取失败时禁止放行。

工具实际执行前再核对一次。此时若版本又变化或审批失效，运行失败，工具不会发出。为避免检查后到实际提交之间的竞争，业务写入端还应原子校验获批版本，例如使用条件更新。

## 任务树预算与循环控制

控制台的「新建任务 → 任务树总预算」可单独限制 Token、美元费用和秒数。「运行详情 → 调试与回放」展示整棵树的消耗、未确认用量和截止时间。HTTP 的 `POST /v1/tasks` 接受相同的 `budget` 对象。

```python
from qtrade_agent import AgentRuntime, Budget, ModelPrice, Settings

# 单价仅为示例，按每百万 Token 的美元价格配置。
prices = {("example", "model-a"): ModelPrice(input_per_million=2, output_per_million=5)}
settings = Settings(
    budget=Budget(max_tokens=60_000, max_seconds=900, max_cost_usd="0.50"),
    max_repeated_calls=3,
    max_stagnant_rounds=5,
)
async with AgentRuntime.open(directory, agents, prices=prices, settings=settings) as rt:
    task = await rt.tasks.create("lead", "分析样本", budget=Budget(max_seconds=120))
    run = await rt.runs.start(task.id)
    result = await rt.runs.wait(run.id)
    print(rt.runs.budget(run.id))
```

- 总预算默认不设限。服务配置和任务配置逐项取较小值。每个根 Run 拥有独立账本，子 Run 共用根额度，重试、审批和恢复不重置。主动重跑另计。秒数从根 Run 入队起按自然时间计算，包括等待审批。等待期间没有轮询，恢复时检查截止时间。已发出且结果不明的外部写入仍须先对账。
- 模型请求出站前，在 SQLite 事务中预占输入估值和最大输出量。输入用完整请求的 UTF-8 字节数加 32 作保守估计，因此可能提前拦截。并行分支也要计入在途预留。模型返回后按用量结算，缺少用量、进程中断或请求异常时保留该次预留。无单价且启用了费用限制时拒绝请求。提供方报告实际消耗超限时保留账单，拒绝继续采用结果。供应商内部重试、额外计费和未通过模型适配器发出的调用不受本地账本控制。
- `GET /v1/runs/{id}/budget` 返回整棵树的预算及累计占用，包括未确认预留。`/usage` 仍统计提供方实际报告的用量。预算拦截可查 `budget.exceeded`。预算限制与每次调用超时、最大决策轮次、工具调用次数上限同时生效。
- 默认连续 3 轮执行相同动作且取得相同结果时，拦截下一次相同动作。连续 5 轮没有出现新的工具结果时，拦截下一批工具。仍可返回最终答案。节点内部重试不算新轮次，调用 ID、参数键顺序和批内排序不影响判定。产物比较名称和内容摘要，委派结果忽略新分配的任务 ID。事件 `loop.stopped` 记录轮次及原因。两项均可单独设为 `None` 关闭。检测按结构化结果判断，业务上需要重复轮询的角色应按实际频率调整。

## 输入快照与隔离回放

操作员可在「运行详情 → 调试与回放」查看单次模型尝试，并从指定步骤回放已结束的 Run。以下接口沿用操作员认证，返回快照或回放的响应禁止 HTTP 缓存。

| 入口 | 说明 |
| --- | --- |
| `GET /v1/runs/{id}/attempts/{attempt_id}/input` | 对应 SDK 的 `rt.runs.model_input(run_id, attempt_id)`，按 Run 和 Attempt 双重定位。没有快照时返回 404 |
| `POST /v1/runs/{id}/replay?from_step_id=…` | 对应 `rt.runs.replay(run_id, from_step_id=step_id)`，省略步骤时从头回放。运行未结束返回 409 |
| `POST /v1/runs/{id}/eval-case` | [将失败记录整理为可审阅的回归草稿](evaluations.md#从失败运行生成回归用例) |

默认按 Attempt 保存交给模型适配器的完整 `ModelRequest`，包括有序消息、工具定义、模型参数、输出 Schema 及返回的结构化响应。数字员工记录业务模板、计算结果和知识引用处理后的最终请求。适配器内部的 HTTP 头、CLI 环境变量和供应商私有推理不在快照中。普通 Python 回调和本地规则没有实际模型请求。请求失败时可能只有输入。

快照与其他业务数据一起保存在本地 SQLite 中，可能含原始业务信息。仅向受信操作员开放，常规 Trace 只带 `has_recording` 标志。可用 `Settings(capture_model_inputs=False)` 停止新请求的快照采集并保留预算记账。这个开关不清除历史记录，也不改变任务、步骤和检查点原有的存储行为。

回放只读已记录的决策、依赖、审批及工具结果，不启动新 Run，不连接模型或调用工具。指定起点时仍校验前缀，仅返回起点及后续步骤。结果中的 `frames` 可按顺序查看，`stopped_at` 和 `reason` 提示缺失、失败或不匹配的位置。子任务在父级以委派结果呈现，查看子任务内部步骤需打开相应的子 Run。

## 事件、审批与恢复

事件默认只包含当前 Run。设置 `tree=true` 可包括查询期间新增的子孙 Run。SSE 的 `id` 是全局事件序号，`event` 是事件类型，`data` 是完整事件 JSON。历史接口按 `after` 排他性续读，支持 `limit`。SSE 同时收到 `Last-Event-ID` 和 `after` 时从较大的值之后开始。游标允许有空隙。

```sh
curl -N -H "Authorization: Bearer $QTRADE_API_KEY" \
  -H "Last-Event-ID: 12" "http://127.0.0.1:8000/v1/runs/$RUN_ID/stream?tree=true"
```

示例中的 `RUN_ID` 和序号需替换为本次执行的 ID 和已消费的游标。SSE 每 15 秒发送心跳，目标 Run 暂停或结束后关闭。客户端断开不会取消执行。浏览器可用带授权头的 fetch 流式读取，避免把令牌放进 URL。

根 Run 在 `waiting / subagent` 时，查询它的 `pending`，对实际等待审批的子 Run 提交决定。相同审批 ID 可重复提交相同决定，冲突决定返回 409。服务在后台汇总完成的分支。其他分支仍在等待时，根 Run 保持暂停。可先跟踪子 Run，再用已有游标重新订阅根 Run。外部写入结果未知时保持暂停，核实回执后再对账。

服务重启不会自动重放未完成的操作。用原来的角色和配置打开目录，检查根 Run 的状态。对遗留的 running、queued、cancelling 或 waiting / subagent 调用 `recover`。普通审批和对账沿用原 ID。详见[多 Agent 协作](multi-agent.md)。

## 指标和费用口径

- Trace 展示 Run → Step → Attempt 及子 Run。通过 `parent_step_id` 关联委派。每层耗时从创建到完成，包含等待时间，未完成时为 `null`。Trace 省略模型指令、记忆快照、工具输入输出和错误正文。
- 费用按 Attempt 记录及运行时保存的模型标识汇总。调用次数统计已交给模型适配器的请求，包括重试和失败。预算在调用前拦截的尝试保留在 Trace 中，调用次数和费用均不增加。旧记录缺少派发标记时仍按尝试计数。员工的 `local_decision` 步骤保留在执行树中，不计模型用量。Python 回调内部自行调用的模型没有自动计量。计费采用当前传入的每百万 Token 美元单价，历史记录会随报价配置重新估算，不含缓存折扣、阶梯价等额外规则。
- `missing_usage` 是缺少用量的模型尝试数。缺少用量或价格时，`estimated_cost_usd` 为 `null`，`known_cost_usd` 只累计可计算部分。金额以十进制字符串返回。SDK 也可直接使用 `rt.observability.trace(run_id)`、`rt.observability.usage(run_id)` 和 `rt.observability.metrics()`。
- `/v1/metrics` 返回运行状态、等待原因、尝试状态、当前执行驱动数和已结束 Run 的平均耗时。根路径 `/metrics` 提供 Prometheus 文本格式，抓取时配置相同的 Bearer 认证。指标涵盖整个数据目录，对父子 Run 分别计数，标签只使用固定枚举。
- 当前使用单个操作员令牌，有权查看所有工作空间、批准操作和管理数字员工。Task、Run 详情和事件可能包含业务内容、审批参数或错误信息。仅在受信环境使用，外部部署需增加传输加密、用户身份、分级授权和敏感信息处理。
