# 评测集、回归测试与质量分析

评测集定义输入和断言。一轮评测绑定一个评测集版本和一个 Agent，按顺序为每条用例创建独立的 Task 和 Run。质量报告同时记录用例结果和整轮是否满足发布条件。评分采用确定性规则，无需额外的裁判模型。

## 从失败运行生成回归用例

在「运行详情 → 调试与回放」里，对失败的 Run 或断言没有通过的评测记录填写正确结果应包含的文本，生成草稿。核对业务输入、工具返回值和预期断言后再发布。可以在 JSON 编辑器中改用精确匹配、工具约束或耗时上限等其他断言。新版本保留来源 Run ID、角色与版本。

```python
from qtrade_agent import DatasetSpec, Expectations

case = rt.evaluations.from_trace(
    failed_run_id,
    case_id="report-total",
    expect=Expectations(contains=("合计 30",), required_tools=("quote",)),
    tags=("report", "regression"),
)
# 审阅 case 时，特别检查输入和 read_fixtures 中是否仍有敏感业务信息。
dataset = rt.evaluations.publish(
    DatasetSpec(name="月报回归", cases=(case,)), workspace_id=workspace_id
)
baseline = await rt.evaluations.start(dataset.id, "old_agent")
old_report = await rt.evaluations.wait(baseline.id)
candidate = await rt.evaluations.start(dataset.id, "new_agent", baseline_id=baseline.id)
report = await rt.evaluations.wait(candidate.id)
```

HTTP 入口为 `POST /v1/runs/{id}/eval-case`。发送 `{"expect":{"contains":["合计 30"]}}` 即可获取草稿，支持追加 `case_id`、`tags` 或用 `input` 替换原输入。草稿不自动发布。审阅后放入 `POST /v1/datasets` 的 `cases` 数组，在来源工作空间内发布。错误输出不会自动成为期望值。

- 草稿保留本次 Run 已成功且免审批的只读工具记录。常见凭证、邮箱、手机号等按规则遮盖，无法保证识别所有姓名、业务编号、自由文本或文件内容。发布前需人工复核，必要时同步编辑参数与返回值。
- 评测会执行候选 Agent，可能实际调用模型并计费。读取工具按名称、参数和相同请求的出现次序匹配 `read_fixtures`。缺失或参数不匹配即失败，不回退到真实工具。禁用写入、审批动作、委派及技能加载。原始会话、长期记忆和附件不会自动复制。需要额外读取结果时，在草稿中补充经审核的模拟记录。
- 仅查看历史决策时使用隔离回放。若要验证修复，先在旧版本复现，再用同一评测集比较新版本。

## 在控制台定位一次回归

从项目根目录执行 `uv sync --frozen`、`npm --prefix console ci` 和 `npm --prefix console run dev`。保持 `QTRADE_API_URL` 未设置，打开[评测中心](http://127.0.0.1:5173/#evaluations)。

1. 离线演示用同一份[样本分析评测集](../examples/eval_samples.json)实际执行两轮。Researcher 通过 3/3，Analyst 通过 2/3。演示刻意检查角色署名，用来展示输出格式改变引起的回归。
2. 点击「新增回归 1」，打开 `signature`，查看输入、实际回答、基线回答和失败断言。通过「查看执行树」进入运行详情，检查 Step 和 Attempt。
3. 点击「返回评测」，选择「设为基线重测」，将被测 Agent 改为 Researcher。完成后能看到修复 1 条。用「导出报告」保存 JSON。
4. 通过「新建评测集」粘贴或导入 JSON。在「评测集」页可查看、导出和发布新版本。「评测历史」提供旧报告，任一完成的报告均可作为重测基线。

开发服务器默认使用临时目录。需要跨重启保留评测时，用下文的持久化示例服务。评测会计入普通运行概览和用量统计，任务中心会标出评测任务。

## 编写用例

```json
{
  "name": "样本分析",
  "description": "校验计算结果和用量",
  "cases": [
    {
      "id": "mean",
      "input": "给出样本 10、13、16 的均值",
      "tags": ["数值计算"],
      "expect": {
        "contains": ["均值为 13"],
        "excludes": ["无法计算"],
        "max_tokens": 800,
        "max_duration_ms": 5000
      }
    }
  ]
}
```

同一工作空间内按名称编号，从 v1 开始。重复发布与最新版相同的内容会复用该版本，修改说明、顺序或用例均会生成新版本。每个版本包含 1–100 条用例，ID 必须唯一。每条用例至少设置一项有效断言，所有断言均满足才通过。

| 字段 | 判定方式 |
| --- | --- |
| `exact` | 根 Run 最终回答与指定字符串完全相等，保留大小写、空格和换行 |
| `contains` / `excludes` | 前者要求包含数组中全部子串，后者要求全部不出现 |
| `required_tools` | 根 Run 和子树中列出的工具或技能加载步骤均有成功记录 |
| `forbidden_tools` | 工具或技能加载步骤中不出现所列名称，包含失败的尝试。该断言只做事后检查，工具权限由运行时策略控制 |
| `max_tokens` | 子树内模型调用的输入与输出 Token 总和不超过上限。没有可计量的模型调用或用量不完整时该断言失败 |
| `max_duration_ms` | 根 Run 从创建到结束的时间不超过上限，包括重试与等待子任务。这个断言在运行结束后计算，运行时超时仍由 Settings 控制 |

### 如何解读质量报告

- `evaluation.status` 表示执行进度，`summary.gate_passed` 表示质量门禁。只有 `completed` 有门禁结果，`running`、`cancelled`、`interrupted` 和整轮 `error` 均为 null。
- 每条用例分为 `passed`、`failed`（断言未满足）和 `error`（执行异常）。子 Run 失败也算异常，即使主管最终返回了回答。单条用例异常后会继续执行后续用例。
- 通过率分母为已完成的用例数，包含执行异常。标签分别计数，单条用例可有多个标签，多个断言失败也会分别计数。P95 按耗时升序取第 ⌈0.95 × 已执行数⌉ 项。
- 费用按执行时配置的每百万 Token 单价估算。无模型调用、缺失用量或未配置对应模型单价时费用为 null。任一用例的数据不完整，对应总量与差值也会标为未知。
- 基线必须已完成且与本轮的 `dataset_id` 一致，允许更换 Agent 或 Agent 版本。按用例 ID 对比，基线通过而本轮未通过计为回归，反向计为修复。各项差值均为本轮减基线。
- 门禁要求通过率达到 `min_pass_rate`（默认 1），同时没有执行异常或新增回归。例如 A 从通过变失败、B 从失败变通过，即使总通过率不变也会阻止发布。

## 在 CI 中执行

在项目根目录启动[离线评测服务](../examples/evaluation_service.py)。以下命令使用同一终端，令牌由进程环境传递。服务只在本机监听，默认数据目录为 `.qtrade/evaluations`，可用 `QTRADE_DATA_DIR` 覆盖。使用独立服务时可额外设置 `QTRADE_CONSOLE_DIR="$PWD/console/dist"` 加载构建后的控制台。

```sh
export QTRADE_API_KEY="$(openssl rand -hex 32)"
uv run --frozen python examples/evaluation_service.py &
server_pid=$!
```

等服务就绪后执行以下命令。第二次故意选用会触发回归的 Agent，预期退出码为 1。

```sh
uv run --frozen python -m qtrade_agent.evaluation examples/eval_samples.json \
  --agent Researcher --output .qtrade/baseline.json
baseline=$(uv run --frozen python -c 'import json; print(json.load(open(".qtrade/baseline.json"))["evaluation"]["id"])')
uv run --frozen python -m qtrade_agent.evaluation examples/eval_samples.json \
  --agent Analyst --baseline "$baseline" --min-pass-rate 0.6 --output .qtrade/candidate.json
```

使用完毕后执行 `kill "$server_pid"` 停止该示例服务。实际 CI 应保留已验收的基线 ID 和服务数据目录，运行候选版本时引用该 ID。控制台最低通过率填写 0–100，CLI 和 API 使用 0–1。服务地址用 `--url http://127.0.0.1:8000` 指定，不含 `/v1`。工作空间默认 `default`，可用 `--workspace` 切换。

| 退出码 | 含义 |
| --- | --- |
| 0 | 整轮完成且通过门禁 |
| 1 | 整轮完成且未通过门禁，包括用例执行异常 |
| 2 | 参数、文件或请求错误，整轮异常终止、取消、中断或等待超时 |

CLI 把报告 JSON 输出到标准输出，`--output` 额外保存文件。默认等待 600 秒，`--timeout` 到期会请求取消。若连接中断，可用标准错误打印的评测 ID 查询状态。

## Python 与 HTTP

在已有的 `async with AgentRuntime.open(...) as rt` 中，使用已注册且适合离线评测的角色。

```python
from pathlib import Path
from qtrade_agent import DatasetSpec

spec = DatasetSpec.model_validate_json(Path("examples/eval_samples.json").read_bytes())
dataset = rt.evaluations.publish(spec, workspace_id="default")
base = await rt.evaluations.start(dataset.id, "Researcher")
await rt.evaluations.wait(base.id)
job = await rt.evaluations.start(dataset.id, "Analyst", baseline_id=base.id)
report = await rt.evaluations.wait(job.id)
print(report.summary.model_dump_json(indent=2))
```

所有接口沿用[服务端 Bearer 认证](service.md)。发起评测遵守 HTTP Agent 入口范围和暂停状态。

| 请求 | 用途 |
| --- | --- |
| `POST /v1/datasets?workspace_id=default` | 提交评测集 JSON，返回版本 ID |
| `GET /v1/datasets?workspace_id=default`、`GET /v1/datasets/{id}` | 查询版本列表和具体定义 |
| `POST /v1/evaluations` | 提交 `dataset_id`、`agent` 以及可选的 `baseline_id`、`min_pass_rate`，返回 202 和评测记录 |
| `GET /v1/evaluations?workspace_id=default&limit=50&offset=0` | 从新到旧分页返回摘要，省略用例回答 |
| `GET /v1/evaluations/{id}` | 获取进度或完整报告。附加 `?baseline_id=...` 可临时重新对比，不会改写记录或再次调用模型 |
| `POST /v1/evaluations/{id}/cancel` | 取消正在执行的用例与子任务，保留已完成用例 |

## 执行边界

评测任务及子任务携带 `evaluation_id` 和 `case_id`，不绑定会话，不注入历史记忆。模型和工具仍会真实执行，可能消耗额度。运行时会阻止标记为写入或需要审批的工具，包括子 Agent 的调用。自定义代码、错误标记的工具和外部数据源仍需由应用方隔离。建议使用受信任的离线工具和专用工作空间，并妥善保管包含输入与回答的数据库和导出文件。

评测使用现有单进程 SQLite 运行时。进程异常退出后再次打开目录会停止残留执行，将未完成的评测标记为 `interrupted`，保留已落库的结果。需要重测时新建一轮评测，单独重跑某条评测任务会被拒绝。评测生命周期可在事件日志按 `dataset.published` 和 `evaluation.*` 查看。
