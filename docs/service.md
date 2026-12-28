# HTTP 服务与可观测性

通过 [Web Console](console.md) 可以直接在浏览器创建任务、审批和查看执行树。评测集和批量回归使用同一套认证，接口、离线示例和 CI 退出码见[评测与质量分析](evaluations.md)。

## 选择调用入口

| 目标 | 入口 | Bearer 凭据 |
| --- | --- | --- |
| 启动普通 Agent 任务 | `POST /v1/tasks`，再调用 `POST /v1/tasks/{id}/runs` | 操作员令牌 |
| 编辑、调试或发布岗位，管理授权与文档 | [工作台管理接口](digital-employees.md#管理接口)，前缀 `/v1/digital-employees` | 操作员令牌 |
| 让业务系统调用已发布岗位 | `POST /v1/digital-employees/{id}/invoke`，同步返回交付结果和 `run_id` | 该岗位为该系统签发的密钥 |

操作员可通过 `POST /v1/digital-employees/{id}/test` 核对发布版本与输入。验证调用方密钥时应实际请求 `/invoke` 接口，正文直接提交岗位输入对象。两种凭据不能互换。参见[离线验证发布与调用](digital-employees.md#离线验证发布与调用)。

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
- 费用按 Attempt 记录及运行时保存的模型标识汇总。调用次数统计配置式角色的 `model_call` 尝试，包括重试和失败。员工的 `local_decision` 步骤保留在执行树中，不计模型用量。Python 回调内部自行调用的模型没有自动计量。计费采用当前传入的每百万 Token 美元单价，历史记录会随报价配置重新估算，不含缓存折扣、阶梯价等额外规则。
- `missing_usage` 是缺少用量的模型尝试数。缺少用量或价格时，`estimated_cost_usd` 为 `null`，`known_cost_usd` 只累计可计算部分。金额以十进制字符串返回。SDK 也可直接使用 `rt.observability.trace(run_id)`、`rt.observability.usage(run_id)` 和 `rt.observability.metrics()`。
- `/v1/metrics` 返回运行状态、等待原因、尝试状态、当前执行驱动数和已结束 Run 的平均耗时。根路径 `/metrics` 提供 Prometheus 文本格式，抓取时配置相同的 Bearer 认证。指标涵盖整个数据目录，对父子 Run 分别计数，标签只使用固定枚举。
- 当前使用单个操作员令牌，有权查看所有工作空间、批准操作和管理数字员工。Task、Run 详情和事件可能包含业务内容、审批参数或错误信息。仅在受信环境使用，外部部署需增加传输加密、用户身份、分级授权和敏感信息处理。
