# 配置式 Agent 与上下文

[完整示例](../examples/researcher.py) 演示从配置加载、工具绑定到输出最终答案。Python 回调型 Agent 的输入仍是问题和观察列表。只有配置式 ModelAgent 使用下面的消息构建和模型适配流程。

## 配置与装配

```yaml
name: researcher
version: "1.1"
instructions: instructions.md
model:
  provider: codex
  name: gpt-5.6-luna
  reasoning_effort: high
  max_output_tokens: 1024
tools:
  - lookup_sample
context:
  max_tokens: 8192
  history_turns: 2
  tool_rounds: 4
```

- `AgentSpec.load(path)` 从角色目录下的 Markdown 读取指令。直接用 Python 初始化 `AgentSpec` 时，`instructions` 是正文。版本号使用字符串。未知字段、重复键、重复工具以及指向目录外的指令文件会被拒绝。
- `model.provider` 默认为 `codex`。只填 `model.name` 就能指定 Codex 模型。省略整个 `model` 时使用 Codex CLI 的默认模型。其他服务需明确指定模型名。
- 支持在 `agent.yaml` 中直接配置 OpenAI 兼容接口（`provider: openai` 或 `openai_compatible`），通过 `base_url` 指定接口根路径、通过 `api_key_env` 指定读取密钥的环境变量名（省略 `api_key_env` 时依次读取 `QTRADE_API_KEY`、`OPENAI_API_KEY`；省略 `base_url` 时依次读取 `QTRADE_BASE_URL` 或默认 `https://api.openai.com/v1`）：

```yaml
model:
  provider: openai
  name: gpt-4.1-mini
  base_url: https://api.openai.com/v1
  api_key_env: OPENAI_API_KEY
  temperature: 0.2
  max_output_tokens: 1024
```

- 省略 `build_agent` 的 `providers` 时内置支持 `codex` 与 `openai` / `openai_compatible`。显式传入映射时只允许其中注册的服务，空映射也不会自动补入内置服务。未知服务会报错。
- 模型密钥和服务地址在应用侧注入。Run 快照保存角色指令、模型配置、工具定义和权限标记。恢复时校验快照。修改工具实现、模型后端或供应商逻辑时，请同步升级角色版本，运行时无法自动识别这些代码变更。
- `tools` 默认空。配置只能选取已注册的工具，名称由英文字母、数字、下划线和连字符组成，最长 64 个字符。模型工具需提供非空 description 和 Pydantic BaseModel 类型的 args_schema。模型返回的一批动作在分发前统一校验，未知工具、额外参数、错误类型和重复调用 ID 会让本轮失败。写入仍需独占一轮并经过审批。
- 输入、输出和指令会写入本地业务库或检查点。密钥应保存在服务端凭据配置中，切勿写入角色文件或工具参数。外部模型和工具需由应用自行控制数据访问范围。

## 模型请求

`ModelProvider` 约定一个异步方法。下面的例子可用作无需网络的决策桩。

```python
from qtrade_agent import Decision, ModelRequest, ModelResponse


class LocalProvider:
    async def generate(self, request: ModelRequest) -> ModelResponse:
        return ModelResponse(decision=Decision(answer="本地模型已接入"))
```

`request.model` 给出模型参数，`request.messages` 和 `request.tools` 分别为消息与工具定义。决策必须包含非空答案或至少一个工具动作。需要工具时返回 `Decision(actions=[Action(tool="lookup_sample", arguments={"symbol": "A"})])`。可以使用服务返回的 call_id，也可以让运行时为自定义适配器生成 ID。模型再次决策时会收到配对的 assistant 和 tool 消息。

内置 `OpenAICompatibleProvider` 发送非流式 POST 请求到 API 根路径下的 `/chat/completions`。HTTP 408、429、5xx 以及传输故障交给 LangGraph 的节点重试策略。拒绝、截断、格式错误或永久 HTTP 错误会结束当前 Run。适配器错误不携带 HTTP 响应正文。

## 用 Codex CLI 调试

在本机通过 `codex login` 登录 ChatGPT 后，直接运行 `uv run --frozen python examples/researcher.py`。修改角色的 `model.name` 后重新启动即可使用新模型。

```python
from qtrade_agent import AgentSpec, build_agent

spec = AgentSpec.load("agents/researcher/agent.yaml")
agent = build_agent(spec, tools=tools)
```

- 默认从 PATH 查找 `codex`，也可显式传入 `providers={"codex": CodexCLIProvider(executable="/path/to/codex")}`。指定模型名时传给 CLI 的 `--model`，选择 `default` 时省略该参数。
- `model.reasoning_effort` 默认为 `high`。每轮决策都会通过 `-c model_reasoning_effort="high"` 这样的参数传入实际配置值。角色配置接受 `none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`max` 和 `ultra`，可用档位取决于[模型和 CLI 版本](https://developers.openai.com/codex/config-reference/)。使用 `--codex` 临时切换模型时保留角色的推理强度。
- 研究员和分析员示例都可用 `--offline` 临时切换到离线模拟。研究员示例还支持 `--live` 切换到 API，或用 `--codex` 配合 `QTRADE_CODEX_MODEL` 临时覆盖模型名。无参数启动时环境变量不会覆盖 YAML 中的模型名。
- 适配器使用本机登录凭据，跳过用户 `config.toml`，并从子进程环境移除 `QTRADE_API_KEY`、`OPENAI_API_KEY` 和 `CODEX_API_KEY`。父进程环境保持不变。
- 每次决策在独立临时目录中运行 [`codex exec`](https://developers.openai.com/codex/noninteractive/)，使用只读沙箱和临时会话，通过标准输入传入消息和工具定义。推理需要联网。CLI 返回结构化答案或动作，运行时负责工具白名单、入参校验、审批和执行。
- CLI 模式不传 `temperature`。`max_output_tokens` 用于本地预算和提示词，无法强制限制实际输出。CLI 自带的指令等额外上下文不计入本地估算，实际用量以 `turn.completed` 上报为准。
- 已用 Codex CLI 0.147.0 验证。如启动或执行失败，请检查 `codex --version`、`codex login status` 和模型权限。适配器不会把 CLI 原始输出写入错误信息。运行时超时或取消时会终止子进程。

## 上下文与用量

1. 固定系统指令、当前问题和工具定义，预留 `max_output_tokens`。
2. 从新到旧选择当前 Run 的工具轮次，最多保留 `tool_rounds` 轮。一次并行调用及其全部结果作为整体。最新一轮或固定部分放不下时抛出 `ContextOverflow`，本次不请求模型。
3. 剩余预算优先考虑 [显式写入的记忆](workspace-memory.md)，再按时间倒序容纳完整历史问答，最终消息按时间正序发送。历史只包含用户输入和最终答案，不包含旧任务的中间结果。
4. `history_turns` 默认为 0。启用后还须在创建 Task 时传入非空 `session_id`。仅取相同会话和 Agent 注册名下其他任务最近一次运行成功的问答。Run 启动时固定历史 Run ID，审批期间的新消息不会进入原任务。多用户应用应自行隔离不同用户的会话标识。

`context.max_tokens` 是本地估算预算。当前按紧凑 JSON 的 UTF-8 字节数加固定余量估算，通常偏保守，无法替代供应商分词器。`context.built` 事件包含估算值、纳入和舍弃的历史及工具轮数。裁剪只影响模型请求，原始 Step 和检查点仍然保留。

`model.completed` 记录适配器返回的用量。`attempt.usage` 表示单次已解析响应的输入和输出 token，`run.usage` 汇总这些响应，供应商没有返回时为 None。发生网络失联、无效响应或供应商漏报时，汇总可能不完整，不能直接用作计费凭证。
