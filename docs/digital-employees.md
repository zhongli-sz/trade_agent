# 数字员工工作台

工作台管理岗位、能力、输入和交付约定。费控、招聘等系统在需要时调用数字员工，收到结构化结果后自己决定下一步。业务审批、付款、候选人流转和面试安排仍由业务系统负责。

[本地使用](#本地使用) · [创建岗位](#创建岗位并调试) · [能力库](#从能力库增强数字员工) · [系统接入](#独立服务与外部调用) · [业务附件](#业务附件) · [知识库](#维护员工手册和其他制度) · [管理接口](#管理接口)

## 离线验证发布与调用

在项目根目录执行以下命令。它通过 FastAPI 的测试客户端访问真实路由，使用临时 SQLite 目录，无需另起服务、安装前端或配置模型。退出时清除本次数据。

```sh
uv run --frozen python - <<'PY'
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from qtrade_agent.service import create_app

profile = json.loads(Path("examples/expense_approver.json").read_text(encoding="utf-8"))
payload = {field["name"]: field["value"] for field in profile["inputs"]}
root = "/v1/digital-employees"
operator = {"Authorization": "Bearer local-test"}

with TemporaryDirectory() as directory:
    with TestClient(create_app(directory, {}, api_key="local-test")) as client:
        def post(path, body, headers=operator):
            response = client.post(path, json=body, headers=headers)
            response.raise_for_status()
            return response.json()

        employee = post(root, profile)
        path = f"{root}/{employee['id']}"
        post(path + "/publish", {"revision": employee["revision"]})
        grant = post(path + "/systems", {"system": "费控演示"})
        caller = {"Authorization": "Bearer " + grant["token"]}
        for amount in ("600.00", "500.00"):
            reply = post(path + "/invoke", {**payload, "申报金额": amount}, caller)
            print(reply["version"], reply["status"], reply["result"]["decision"])
PY
```

[差旅住宿审批专员](../examples/expense_approver.json)按请求中的 `单位限额` 乘以 `计费数量` 核对金额。两次调用的限额都是 500 元，预期依次输出 `1 succeeded RETURN` 和 `1 succeeded APPROVE`。`status` 表示运行是否成功，业务结论在 `result.decision`。下文的 Prompt 岗位「财务专员」从员工手册取标准，调用时省去 `单位限额`。

## 本地使用

在仓库根目录执行以下命令，保持 `QTRADE_API_URL` 未设置。

```sh
uv sync --frozen
npm --prefix console ci
QTRADE_STUDIO_DIR=.qtrade/studio npm --prefix console run dev
```

[演示后端](../examples/console_demo.py)和[独立示例服务](../examples/service.py)共用[模型配置](../examples/employee_models.py)。启动前设置环境变量。普通模板按下表顺序选择第一个可用的生成模型，未配置生成模型时使用规则与模板。

| 后端 | 环境变量 | 默认行为与检查方法 |
| --- | --- | --- |
| Codex CLI | `QTRADE_EMPLOYEE_CODEX_MODEL` | 找到 `codex` 时使用 `default`，由 CLI 选模型。用 `codex login status` 检查登录。推理会把指令和输入发送到模型服务并消耗账号额度 |
| Ollama | `QTRADE_EMPLOYEE_OLLAMA_MODEL` | 找到 `ollama` 时使用 `mistral`。确认 `ollama list` 中有该模型，且后端所在机器的 `127.0.0.1:11434` 已启动服务 |
| Chat Completions | `QTRADE_EMPLOYEE_CHAT_MODEL` | 指定模型名后启用，同时设置 `OPENAI_API_KEY`。`OPENAI_BASE_URL` 默认为 `https://api.openai.com/v1`，可指向可信的兼容 API 根路径 |

[Tiny-Jev](model-agents.md#用-tiny-jev-做本地分类) 单独提供「工单分流」模板。示例检测到仓库内的 `.qtrade/tiny-jev/model.safetensors` 时启用，也可以设置 `QTRADE_EMPLOYEE_JEV_MODEL=lostargon/Tiny-Jev`。它只从给定选项中选择结果，不作为普通模板的默认生成模型。

将对应变量显式设为空字符串可关闭该后端。[首页的离线命令](../README.md#体验-agent-web-console)会同时关闭这些后端。Codex CLI 和 Ollama 的自动检测只检查命令是否存在，无法确认登录状态或模型是否已安装。

在每个岗位的「执行模型」单独切换模型。试运行使用草稿，外部系统使用发布版本。更改服务端默认项不迁移已有岗位，模型调用失败也不会自动切换供应商。重启服务时请保留已发布岗位需要的模型配置。

数字员工的 Codex CLI 适配器在独立临时目录中执行，禁用插件、应用和 shell 等工具，使用岗位输出结构接收结果。CLI 内部处理网络重试。工作台把每步超时时长与最大尝试次数的乘积作为单次 CLI 预算，默认为 180 秒。收到完整的 `turn.completed` 后，只为 CLI 正常退出额外保留最多 1 秒。若仍超时，请检查运行记录中的 Attempt、CLI 登录与网络连接。

打开[工作台](http://127.0.0.1:5173/#people)。目录中没有 `lifecycle.sqlite` 时，演示后端初始化员工手册、开发控制台数据和一套岗位。有生成模型时加载 [Prompt 模板](../console/src/studio/prompts.json)，否则加载[规则模板](../console/src/studio/templates.json)。重用目录不会重新导入示例，想比较两套模板可指定两个不同的新目录。省略 `QTRADE_STUDIO_DIR` 时后端使用退出即清理的临时目录。每个目录同时只能由一个运行时打开。

开发代理会为本机管理操作添加临时操作员凭据。它只适合本机开发，请勿将开发端口提供给其他系统。独立服务的配置见下文。旧原型在同一浏览器和源地址下保存的自定义岗位可从「创建数字员工」逐个导入为新草稿。导入不带旧的发布状态和系统授权。

## 创建岗位并调试

1. 点击「创建数字员工」，选择模板或从空白开始。填写名称、部门、岗位职责、边界和执行方式。草稿自动保存到服务端，看到「已保存」后即可离开。多窗口编辑发生修订冲突时，先保留未提交内容，再刷新读取最新版。
2. 已配置模型时，从空白开始可直接写岗位 Prompt，展开「岗位信息」设置名称和部门。只有采用规则和工具时才需要选择岗位能力。服务端会把每项能力绑定成只读工具，通过 LangGraph 执行。编辑器自动补充必要的输入字段。移除能力后检查交付模板中的引用。
3. 在「高级 · 输入与交付」定义字段。输入和交付都使用扁平 JSON 对象，字段值为字符串。输入默认值仅用于样例，实际调用需要提供全部字段，部分字段可由[附件解析](#业务系统一次提交字段和附件)补齐。相同方向的字段名必须唯一。交付文本可引用 `{{输入字段名}}` 和 `{{能力名}}`。
4. 运行草稿样例。调试使用最新保存的修订，每次新建 Task 和 Run。点击「查看执行树」检查 Step、Attempt、错误和模型用量。调试区输入只用于这次调用，修改默认样例需在「高级 · 输入与交付」中完成。
5. 点击「发布」生成只读快照。继续编辑不会影响已发布版本。后续发布会保留现有系统授权，既有请求仍使用启动时的版本。更改字段会影响调用方，发布前应与接入方核对请求与响应。

### 复制和删除数字员工

点击卡片右上角的「⋯」可编辑、复制或删除岗位。「复制」以当前草稿创建独立副本，不复制发布状态、系统授权和运行记录。

草稿和已发布岗位均可删除。选择「删除」后，核对员工名称、发布版本和接入系统，再点击「确认删除」。删除无法撤销。已发布岗位的所有调用密钥立即失效，已开始的调用可以继续完成。历史运行记录和执行树保留，可在「开发控制台 → 任务中心」查看。如果只想放弃未发布的修改，请在配置页选择「撤销修改」。

### 从能力库增强数字员工

打开[能力库](http://127.0.0.1:5173/#library)，按 MCP 工具或 Skills 筛选。工具卡片列出服务名、调用名和参数，Skill 卡片列出版本、参考文件数量和依赖工具。点击「添加到数字员工」选择已有 Prompt 岗位或新建草稿。也可以在员工编辑器的「MCP 工具与 Skills」里增删。选择 Skill 会一起授权其列出的依赖。移除 Skill 后，独立勾选或其他 Skill 仍需要的工具会保留。

运行时先加载已选 Skill 的说明，再由模型按需调用工具、读取已声明的参考文件。工具请求及结果进入执行记录，可能发送给模型或所接入的 MCP 服务。请核实数据范围，选用支持工具调用的模型，试运行检查执行树后再发布。仅使用固定引用或精确规则即可确定全部输出时，系统直接交付结果。

本地开发工作台使用[示例注册表](../examples/capabilities.py)和本机 MCP 子进程，数据为模拟样本。可给 Prompt 岗位添加 `sample-comparison`，在工作要求中填写「查询模拟样本 A 和 B，计算 B 减 A，并注明来源」。独立示例服务默认不启动此子进程，设置 `QTRADE_SAMPLE_CAPABILITIES=1` 后可启用。

接入自己的服务时，向 `create_app` 传入 `employee_capabilities` 异步上下文管理器工厂。它需要在应用启动时建立连接，并在运行时退出后关闭。示例中的路径、地址和只读名单应替换为本系统配置。

```python
from contextlib import asynccontextmanager
from qtrade_agent import MCPClientManager, SkillRegistry, ToolRegistry
from qtrade_agent.service import create_app


@asynccontextmanager
async def capabilities():
    tools = ToolRegistry()
    skills = SkillRegistry.discover("company_skills")
    async with MCPClientManager(tools) as clients:
        await clients.connect_http(
            "company", url="http://127.0.0.1:8900/mcp", read_only={"lookup"}, version="1"
        )
        yield tools, skills


app = create_app(directory, agents, api_key=key, employee_capabilities=capabilities)
```

只有显式共享的只读工具可用于员工。其他角色私有的工具和 Skill、写入或需审批的工具、依赖缺失或被策略限制的 Skill 会显示受限。服务启动时读取注册表，更改配置后重启。已发布版本会核对工具来源、定义及技能文件摘要，请为升级保留旧注册名和版本，或修改草稿后重新发布。

管理接口 `GET /v1/digital-employees/catalog` 返回 `mcp_tools`、`skills` 和独立的内置规则 `rule_tools`。岗位配置使用 `mcp_tools` 保存工具调用名，`agent_skills` 保存 Skill 名。旧岗位的 `skills` 字段继续表示内置规则。

### 规则与模型

- **规则与模板** 在本地执行选定工具并替换交付模板变量。填写的岗位职责用作说明，不参与推理。此模式不需要模型账号。示例的简历技能匹配使用关键词，适合演示字段对接。
- **模型生成** 在工具执行后把岗位职责、边界、交付要求、输入和工具结果发给选定的模型。可以不选任何工具。例如，给客服岗位添加输入「客户问题」和输出「回复草稿」，在输出内容中填写「请依据岗位边界回复客户，说明还需补充哪些信息」。系统要求模型返回约定字段的 JSON 对象，并检查键和值类型。调用会使用模型额度。模型生成的文本需要业务方复核。

自建服务可通过 `create_app(..., employee_models={"company": (spec, provider)})` 注入自己的 `ModelSpec` 和 `ModelProvider`。发布时保存模型配置，不会把供应商凭据写入岗位。改变已使用的模型配置时，保留原别名，为新配置增加别名，编辑岗位后重新发布。

## 独立服务与外部调用

以下命令构建静态资源并启动带操作员认证的服务。若已有业务服务，可在其 `create_app` 配置中启用相同功能。

```sh
uv sync --frozen
npm --prefix console ci
npm --prefix console run build
export QTRADE_CONSOLE_DIR="$PWD/console/dist"
export QTRADE_DATA_DIR="$PWD/.qtrade/service"
export QTRADE_API_KEY="$(openssl rand -hex 32)"
```

先保存 `QTRADE_API_KEY` 供浏览器登录。macOS 可用 `printf '%s' "$QTRADE_API_KEY" | pbcopy` 复制到剪贴板。然后在同一终端启动服务。

```sh
uv run --frozen python examples/service.py
```

访问[工作台登录页](http://127.0.0.1:8000/console/#people)，使用操作员令牌登录。独立服务的目录默认与本地演示分开。新目录没有预发布岗位，可以从模板创建。示例服务仅监听本机，公司系统访问需在受控网络中部署服务并配置 HTTPS。不要向业务系统分发操作员令牌。

1. 在「系统接入」选择已发布岗位，添加业务系统。系统返回的专用密钥只显示一次，存入调用方的密钥管理系统。重置或撤销会立即阻止旧密钥发起新调用。预置岗位若已有调用方，可重置密钥获得可使用的新密钥。
2. 「测试调用」由操作员发起，验证所选调用方的已发布版本。要验证实际身份认证，请使用「复制 cURL」并在调用端设置 `EMPLOYEE_TOKEN`。调用方身份由密钥确定，不接受正文指定的系统名、角色、版本或工作空间。
3. 打开「最近调用」查看调试、接入测试和外部调用的执行树。运行记录使用默认工作空间，会计入运行统计。输入、回答、工具结果和检查点会落库，请管理数据目录的访问及保留期限。

### 调用关联员工手册的财务专员

先启用一个生成模型。在独立服务中，先到「知识库」导入并发布[示例员工手册](../examples/employee_handbook.md)，再从模板创建「财务专员」。如果「关联知识库」中有未找到的 `employee-handbook`，取消该项并勾选刚发布的文档。确认试运行中能看到「差旅住宿报销」的引用后再发布岗位并添加调用方。

将 `EMPLOYEE_ID` 设为接入页中的员工 ID，`EMPLOYEE_TOKEN` 设为该系统专用密钥。以下纯 JSON 请求演示住宿限额试算。要同时核对票面金额，请[随请求提交发票](#业务系统一次提交字段和附件)。

```sh
curl -sS -X POST "http://127.0.0.1:8000/v1/digital-employees/$EMPLOYEE_ID/invoke" \
  -H "Authorization: Bearer $EMPLOYEE_TOKEN" \
  -H 'Content-Type: application/json' \
  --data-binary '{"事项":"差旅住宿报销","业务单号":"BX-86","员工职级":"普通员工","出差城市":"上海","城市等级":"一线城市","申报金额":"600.00","计费数量":"1"}'
```

下列响应节选展示岗位版本、文档版本与财务意见。文档 ID、版本号和生成的说明以实际返回为准。调用方还应核对 `status`、`result.reference`、`result.decision` 并保存 `run_id`。

```json
{
  "version": 4,
  "citations": [{"id":"employee-handbook","version":1,"title":"员工手册","section":"差旅住宿报销"}],
  "facts": {"每晚标准":"500","本次限额":"500","申报差额":"100.00"},
  "result": {"reference":"BX-86","decision":"RETURN","reason":"超出本次限额 100 元，退回修改。"}
}
```

外部接口只接受岗位定义的非空字符串字段，金额、数量也用字符串传递。单个值最多 16,384 字符，业务字段值合计最多 32,768 字符，不计用于选择事项的 `事项` 字段。没有引用或计算明细时，响应会省略 `citations` 或 `facts`。

外部接口同步等待运行结束。每个有效请求都会创建独立运行，当前没有幂等去重。调用方应为模型耗时预留足够超时，连接中断后在工作台核对执行记录。未提供凭据返回 401，密钥无效或不属于该员工返回 403，字段不符合约定返回 422，执行失败返回 502 并附运行 ID。完整的内部错误只对操作员可见。

## 用 Prompt 配置各类岗位

启用生成模型后，「从空白开始」和[岗位模板](../console/src/studio/prompts.json)使用同一个编辑器。可直接用自然语言写职责、审核标准、例外和答复要求。标准岗位可自定义交付字段，纯引用如 `{{业务单号}}` 由系统直接复制。字段的 `choices` 可限制模型结果，例如 `["APPROVE", "RETURN"]`。输入形式支持短文本、长文本、编号、文件正文、发票明细和发票合计。定义输入与交付时注意与调用方保持一致。只修改岗位 Prompt 时，调用方可以继续使用原来的地址、字段和密钥。

## 一个岗位办理多种事项

「财务专员」使用同一份岗位职责、模型和交付字段。试运行或系统接入可切换差旅住宿报销、办公用品报销、市内交通报销和工资核算。外部系统以 `事项` 指定所需输入。省略时使用默认事项，兼容原住宿审核的六字段请求。未知事项、漏填和多传字段均会被拒绝。工资示例仅作试算，个人扣缴合计由业务方提供。

在「高级 · 输入与交付」设置默认事项及输入，再点「添加事项」设置其他事项。标准事项默认共用交付字段，也可以点「单独设置交付字段」。每个事项只能引用该事项已有的字段。若默认事项使用评分报告，新增事项会单独定义交付字段。事项和授权文档的变动随岗位发布。当前接入密钥授权整个岗位，若不同业务系统的授权范围不同，应隔离调用权限后再开放真实数据。

## 业务附件

已发布岗位请查看[一次提交业务字段和附件](#业务系统一次提交字段和附件)。以下介绍草稿试运行时的预览和手动填入方式。

在「输入与交付」选择输入形式。新建岗位可直接使用下表中的模板。已有岗位保留原配置，修改输入形式后可先试运行，再发布给外部系统。原有 JSON 字段名和字符串格式不变。

| 输入形式 | 模板与字段 | 试运行时的处理 |
| --- | --- | --- |
| 文件或正文 `document` | 招聘专员的「简历正文」或规则版「简历摘要」 | 上传一份简历，检查提取出的正文，可直接编辑或粘贴 |
| 发票明细 `invoice` | 财务报销专员、财务专员的「办公用品报销」中的「发票金额明细」 | 一次选择最多 10 份文件，每份一张发票。逐张核对价税合计，点「填入明细」生成如 `200.00, 160.00` 的字符串。另填申报金额和凭证清单 |
| 发票合计 `invoice_total` | 财务专员的差旅住宿、市内交通报销「申报金额」 | 点击「填入合计」后才会替换原金额。仅在全部票款均属本次申报时使用，部分报销请按实际金额修改 |

发票识别按“价税合计”“小写”等标记提取候选金额。草稿试运行无法确定唯一金额时可手填。识别没有验真、查重功能，请对照原票检查重复、漏识和小数点。试运行只提交确认后的字段值。原件不入库，运行输入和结果会保存，Prompt 岗位会向配置的模型发送输入，请使用脱敏资料。

- 每份文件最多 4 MiB，正文最多 16,000 字符。支持未加密 PDF（最多 20 页）、DOCX、UTF-8 TXT 和 MD。超出文件大小返回 413，无法提取、正文过长或格式错误返回 422。
- 工作台演示服务默认安装 OCR 依赖。独立服务如需处理 JPG、PNG 和扫描 PDF，使用 `uv run --frozen --extra ocr python examples/service.py`，或安装 `qtrade-agent[ocr]`。RapidOCR 在服务端本地运行，首次识别需加载模型。静态图片最多 1600 万像素，长宽比不超过 6 倍。PDF 逐页优先读文字层，只有无可提取文字的内容页才用 OCR。含页码、水印或不完整文字层的页面可能需要单独上传图片。
- 操作员向 `POST /v1/digital-employees/document-text?ext=pdf` 直接发送文件字节，发票追加 `&mode=invoice`。使用 OCR 时响应包含 `"ocr": true`。知识库导入仍使用独立的 `knowledge-text` 接口。

### 业务系统一次提交字段和附件

在「系统接入」选择已发布的岗位和办理事项。在「请求正文」保留申报金额等业务字段，在下方选择附件，点击「测试调用」。选文件时不会发送请求。回执显示核对摘要及完整 JSON。「复制 cURL」使用正式调用地址和 `EMPLOYEE_TOKEN`，请在附件所在目录运行，或修改命令中的相对路径。切换事项、重置样例会清空附件。

业务系统向 `POST /v1/digital-employees/{id}/invoke` 发送一次 `multipart/form-data` 请求。使用岗位为该系统签发的 Bearer 密钥。把业务字段序列化为 JSON 字符串放进 `input`，文件放进 `files`，多张发票重复 `files`。由 HTTP 客户端生成带边界的 Content-Type。每次最多 10 份，每份最多 4 MiB，发票每份一张，简历一次一份。

**财务报销**　使用「财务专员」的差旅住宿事项，传入原申报金额。办公用品报销或规则版「财务报销专员」需按对应事项提供其他字段，上传发票时可省略「发票金额明细」。请另行填写实际提供的凭证清单。

```sh
curl -sS "http://127.0.0.1:8000/v1/digital-employees/$EMPLOYEE_ID/invoke" \
  -H "Authorization: Bearer $EMPLOYEE_TOKEN" \
  --form-string 'input={"事项":"差旅住宿报销","业务单号":"TR-1001","员工职级":"普通员工","出差城市":"上海","城市等级":"一线城市","申报金额":"600.00","计费数量":"1"}' \
  -F 'files=@hotel-1.pdf' -F 'files=@hotel-2.jpg'
```

若两张发票分别为 300 元、200 元，回执的 `facts` 包含以下核对结果。

```json
{
  "发票张数": "2",
  "发票金额明细": "300.00, 200.00",
  "发票合计": "500.00",
  "申报金额": "600.00",
  "票据差额": "100.00",
  "发票核对": "发票不足 100.00 元，请补票或调整申报金额"
}
```

`票据差额` 等于申报金额减发票合计，独立于住宿限额的 `申报差额`。票据不足时，标准财务审批模板的 `result.decision` 固定为 `RETURN`，规则版报销专员保留原有「金额核对」意见。票面合计高于申报时提示核实部分报销，金额一致时仍需检查限额、其他凭证和制度要求。发票无法识别到唯一价税合计时整笔返回 422，不按部分发票运行，也不使用请求内的样例金额代替。

**招聘筛选**　将环境变量换成招聘岗位的 ID 和密钥。服务直接提取 PDF 并填入「简历正文」。规则版招聘专员会填入「简历摘要」，其余字段按规则版样例提交。

```sh
curl -sS "http://127.0.0.1:8000/v1/digital-employees/$EMPLOYEE_ID/invoke" \
  -H "Authorization: Bearer $EMPLOYEE_TOKEN" \
  --form-string 'input={"事项":"简历筛选","投递编号":"CV-101","岗位JD":"后端开发，熟悉 Python、SQL 和 Redis"}' \
  -F 'files=@resume.pdf'
```

- 上传文件后，提取结果优先于同名正文或发票明细。「申报金额」「报销金额」始终由调用方填写。原文件不入库，运行记录会保存提取出的简历正文或票据金额。请按业务权限管理运行记录。
- 如果同一事项有多个附件输入，按 `files.字段名` 指定目标，例如 `files.简历正文`。可用字段见管理接口返回的 `release.attachment_fields`，按事项名分组，无事项名时用空字符串。仅支持已发布版本的附件字段，兼容旧版内置财务报销和招聘模板。
- 工作台「测试调用」使用操作员令牌请求 `POST /v1/digital-employees/{id}/test`，表单另含 `system` 和 `version`。正式调用由密钥确定系统身份，不能传这两个参数。没有附件时两个端点都保留原有 JSON 请求方式。
- 只想预览识别结果时，仍可使用岗位密钥向 `POST /v1/digital-employees/{id}/document-text?ext=pdf&field=简历正文` 发送单份原始文件字节，按需加 `topic` 选择事项。此接口只返回 `text` 等识别信息，发票另含 `amount`（无法确定时为 `null`），不会运行岗位。

## 维护员工手册和其他制度

[长文档测试题与参考结果](handbook-tests.md)覆盖财务、招聘和自然语言查询。长文档阅读页可通过章节导航跳到对应条款。

1. 在[知识库](http://127.0.0.1:5173/#knowledge)新增文档，粘贴文字或导入 PDF、DOCX、TXT、MD。导入后检查正文和表格。演示库首次初始化会发布[示例员工手册](../examples/employee_handbook.md)。独立部署可自行导入该文件并在岗位中勾选实际发布的文档。
2. 用 `## 差旅住宿报销` 这样的标题单独一行标出适用事项。关键制度选「OKF · 精确读取制度条目」，资料库选「RAG · 检索相关章节」。新文档默认 RAG。旧版已发布文档沿用 RAG，需要切换时编辑并发布新版本。演示库首次初始化已为员工手册选择 OKF 并配置[章节别名](../examples/employee_handbook_aliases.json)。
3. 维护人员点击「编辑文档」并发布新版本。下一次检索使用最新版本，无需重新发布岗位。历史版本只读，可从历史版发起修订。回执引用检索当时的文档版本。执行树中的 `knowledge_search` 标记检索步骤。通过回执中的 `citations` 核对文档、版本与章节，外部响应不返回原始段落。被检索的片段会提供给执行模型并写入运行记录，请限制文档授权范围。
4. 可在独立测试库将普通员工一线城市住宿标准由 500 改成 650，再次提交同一笔 600 元申请。对比两次 `citations`、`facts` 和审核意见。岗位版本应保持不变。

### 选择读取方式

每个岗位最多关联 256 份文档。读取方式跟随文档版本，文档变长或关联数量变化不会改变选择。两个路径都在本地运行，只检索该岗位勾选文档的最新发布版。

| 场景 | 指定办理事项 | 自由问答 |
| --- | --- | --- |
| OKF 员工手册、审批标准 | 事项必须与条目标题或别名一致 | 问句中须出现完整的标题或别名。多个别名指向同一条目时只取一次 |
| RAG 产品资料、操作指南 | 优先同名章节，其次匹配包含事项名的标题或未分节正文。并列时停止 | SQLite FTS5 按中文相邻双字和英文关键词检索，BM25 选出最多 24 个候选，再按标题和正文的匹配词数排序。保留最高分一半以上的结果，最多 3 个片段，共 2,400 个字符 |

同时关联两类文档时，优先使用唯一命中的 OKF 条目。若多个条目命中，停止并提示明确事项。若未命中，只查已关联的 RAG 资料。两路均无依据时停止交付。关键审批若只能以手册为准，请只勾选适用的 OKF 文档。RAG 采用关键词检索，不调用向量服务。运行环境的 SQLite 需支持 FTS5。

[Open Knowledge Format 0.3](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md) 定义知识包的结构。工作台根据 Markdown 标题生成独立条目，每个条目保留原文和 YAML 元数据。未分节时用文档标题。单个条目正文最多 4,000 个字符。标题与别名经全半角、大小写和空白归一化后须在文档内唯一，改名时要同步更新别名。比如，在「章节别名」中填写以下一行，就能用“出差住宿标准是多少”找到对应条目。

```text
差旅住宿报销 = 酒店报销 | 住宿标准
```

选择对应版本后点击「导出 OKF」，ZIP 中包含根目录 `index.md` 和 `concepts/*.md`。导入入口接收单份原始文档，暂不接收外部 OKF 压缩包。检索策略由工作台实现。试运行结果的 `knowledge_mode` 标识实际路径，`knowledge_path` 对应 OKF 包内的条目文件，`knowledge_chars` 只计算注入模型的依据正文字符数。实际 token 消耗请查看模型用量。

岗位配置和知识库目录通过 `GET /v1/digital-employees/knowledge?summary=true` 获取编号、标题、版本、读取方式和发布时间，不含正文。可加 `q` 搜索。发布时同步更新章节索引，已有文档在升级后首次启动时补建。指定事项的标准交付会在本地核对完整数值表，只向模型提供命中行、表头和该节其余条文。评分报告保留完整匹配章节。

制度可直接写成自然语言。命名事项还支持精确计算。Markdown 表格最后一列为数值，前面的列名需与输入字段一致。等式单独一行，支持加、减、乘和 `求和（明细字段）`。上限可单独写成「申报金额不得超过本次限额。」岗位输出字段 `on_violation` 指定超限时锁定的选项，财务模板使用 `RETURN`。示例以外的自由文字由模型理解，修改后需测试边界情况。原有标准岗位仍兼容 Prompt 的取值、计算和约束指令。

文档解析与发布分两步。解析接口用 `ext` 指定 `pdf`、`docx`、`txt` 或 `md`，请求体直接发送文件字节，返回 `text`。文件最多 4 MiB，超出返回 413。PDF 需未加密、有可提取的文字且不超过 20 页。知识库正文上限为 64,000 字符。解析失败、文本为空或过长返回 422。

## 招聘专员的日常工作

启用生成模型后，从创建菜单选择「招聘专员」。[招聘岗位模板](../console/src/studio/prompts.json) 将通用职责写在「工作要求」，把具体评分标准放在「简历筛选 · 评分规则」。试运行与系统接入使用同一组事项，试运行读取草稿，系统接入读取已发布版本。规则模式的示例只演示技能匹配和面试追问。

| 办理事项 | 输入 | 交付 |
| --- | --- | --- |
| 简历筛选（默认） | 投递编号、岗位JD、简历正文 | 初筛建议、分数、依据和建议追问等 |
| 招聘需求整理 | 需求编号、岗位名称、用人部门需求 | 需求编号、岗位描述草稿、待确认事项 |
| 面试提纲 | 面试编号、岗位JD、面试重点 | 面试编号、面试提纲、考察要点 |

例如，用同一岗位的调用地址和密钥提交下面的请求。返回的 `result` 包含 `reference`、`jd` 和 `questions`。选择「面试提纲」时则返回 `reference`、`outline` 和 `focus`。这两项均不要求简历，也不计算匹配分。

```json
{
  "事项": "招聘需求整理",
  "需求编号": "REQ-102",
  "岗位名称": "后端开发工程师",
  "用人部门需求": "负责订单服务和接口优化，必须有 Python 和 SQL 调优经验。到岗时间待定。"
}
```

### 简历筛选

在「简历筛选 · 评分规则」中说明硬性条件、软匹配维度和推荐门槛，右侧填写 JD 并上传脱敏简历或粘贴正文。已有单项评分岗位可在「高级 · 输入与交付」添加事项，原评分规则会单独保留。补充通用工作要求并核对各事项的交付字段后再发布。

- 分项写成「技能匹配，40 分」，每行一项，总分为 100。无分项时使用一个综合匹配分。用「软匹配低于 70% 不推荐」指定门槛，支持修改百分比。若明确要求「每缺一项按比例扣分」且 JD 用「熟悉 Python、SQL、Redis」列举技能，单一技能维度会按明确提及的比例计分。
- 模型提供分项证据，程序校验分数范围、计算总分，对 JD 和简历中能直接比较的单一年限做复核。硬性条件不满足或软匹配低于门槛时不推荐。软匹配达标但硬性证据不足时进入人工复核。不要把年龄等个人属性作为条件。模型可能误读否定语境、时间区间或隐含经验，建议用多个示例校准后再发布。
- 试运行文件经受操作员认证的 `POST /v1/digital-employees/document-text?ext=docx` 提取正文。只保存运行时的文本及结果，不保留原始附件。文件格式和大小见[业务附件](#业务附件)。模型上下文不足时请缩短正文。
- 调用方以 Bearer 密钥请求已发布的 `POST /v1/digital-employees/{id}/invoke`，可[直接附带简历 PDF](#业务系统一次提交字段和附件)，或使用纯 JSON 传入 `投递编号`、`岗位JD` 和 `简历正文` 三个字符串。可显式指定 `"事项":"简历筛选"`，省略事项时沿用原三字段请求。返回的 `result` 中，`reference` 是投递编号，`advice` 为 `RECOMMEND`、`BELOW_BAR` 或 `REVIEW`。另有 `score`、`threshold`、`hard`、`soft`、`evidence`、`question`。得分和门槛以不带百分号的整数字符串返回。招聘状态和面试安排由人事系统维护。

## 管理接口

以下路径以 `/v1/digital-employees` 为前缀，使用操作员 Bearer 令牌。外部专用密钥用于 `POST /{id}/invoke` 和 [`POST /{id}/document-text`](#业务系统一次提交字段和附件)。完整结构见运行服务的 `/docs`。

| 请求 | 用途 |
| --- | --- |
| `GET /`、`GET /{id}`、`GET /catalog` | 查询岗位、当前草稿及发布版本、可用模型和工具。列表请求直接使用前缀，不带尾斜杠 |
| `POST /` | 以岗位 Profile 创建草稿。创建请求同样直接使用前缀 |
| `POST /document-text?ext=docx`、`POST /knowledge-text?ext=md` | 分别提取输入文件或知识库文件的正文，解析本身不会发布文档 |
| `GET /knowledge`、`POST /knowledge` | 查询各文档最新版，或提交 `title`、`body` 创建文档。可指定 `mode` 为 `okf` 或 `rag`，OKF 还可附带 `aliases`（章节名到别名数组）。查询参数 `key` 指定文档 ID |
| `GET /knowledge/{id}`、`PUT /knowledge/{id}` | 按版本倒序查看历史，或提交 `title`、`body` 和当前 `version` 发布新版。省略读取方式及别名时沿用原配置，切换到 RAG 时清除别名。版本冲突返回 409 |
| `GET /knowledge/{id}/okf?version=3` | 下载该版本的 OKF 知识包，需要操作员权限 |
| `PUT /{id}/draft` | 提交 `revision` 和 `draft`，修订过期返回 409 |
| `POST /{id}/debug` | 提交 `revision` 和 `input`，调试指定草稿 |
| `POST /{id}/publish` | 提交 `revision` 发布。重复发布同一配置复用最新版本 |
| `POST /{id}/systems`、`POST /{id}/systems/rotate`、`POST /{id}/systems/revoke` | 提交 `system` 添加、轮换或撤销授权 |
| `POST /{id}/test` | 以 `version`、`system`、`input` 测试当前发布版本。有附件时使用 multipart 表单追加 `files`。调试和接入测试需检查响应中的 `status` |
| `GET /{id}/calls?limit=10` | 查询最近调用，按时间倒序返回。岗位删除后仍可查询已有调用 |
| `DELETE /{id}?revision=1` | 删除未发布的草稿 |
| `DELETE /{id}?revision=2&version=1&system=OA&system=ERP` | 删除已发布岗位，提交草稿修订号、发布版本和所有接入系统名称。每个系统对应一个 `system` 参数，无接入时省略。任一项已变化则返回 409，刷新后重新确认 |
