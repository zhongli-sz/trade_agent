# 工作空间、会话、记忆和产物

在项目根目录运行 `uv run --frozen python examples/research_workspace.py`。这个[离线示例](../examples/research_workspace.py)用本地决策函数生成一份 CSV，关闭 Runtime，再打开同一目录，用新会话复核报告行数。全程使用模拟数据，无需模型密钥。

## 数据归属

```text
Workspace
├── 可编辑文件
├── 按 Agent 注册名区分的长期记忆
├── Session
│   ├── 按 Agent 注册名区分的会话记忆
│   └── Task → Run → Step → Attempt
│              └── Artifact
└── 无会话的独立 Task
```

框架通过工作空间 ID 组织项目。未指定工作空间或会话的任务属于 `default`。旧版任务、运行和会话可直接打开，首次使用的旧式字符串 session_id 会自动登记。一个会话 ID 在同一个 Runtime 数据目录内只能归属一个工作空间。提供会话时，任务会继承其工作空间，显式传入冲突的 ID 会报错。

下文的 `rt` 是在 `async with AgentRuntime.open(...)` 中取得的实例，`analyst` 是应用注册的 Agent 名称。

## 会话与历史

```python
space = await rt.workspaces.create("样本研究")
session = await rt.sessions.create("初次分析", workspace_id=space.id)
task = await rt.tasks.create("analyst", "生成报告", session_id=session.id)
run = await rt.runs.start(task.id)
result = await rt.runs.wait(run.id)
messages = await rt.sessions.messages(session.id)
```

- `rt.sessions.get / list / rename / archive / restore` 管理会话。默认只列出指定工作空间的未归档会话，`include_archived=True` 可包含已归档项。归档后不能创建新任务、启动或重跑任务，已经开始的 Run 仍可完成或恢复。
- 消息记录由 Task 输入和成功 Run 的答案按时间生成。重跑保留旧答案，不重复生成用户消息。可用 `messages(session.id, agent="analyst")` 按角色筛选。
- `await rt.tasks.list(workspace_id=space.id, session_id=session.id)` 查询任务，`rt.events.history(workspace_id=space.id, session_id=session.id)` 查询事件。工作空间或记忆管理事件可能没有 task_id。
- 配置式角色的 `history_turns` 控制近期问答。模型只收到同一会话、同一 Agent 注册名下其他任务的最近成功回答，每个任务最多一个。完整消息记录与模型上下文可以不同。

## 记忆

在角色配置中按需启用，默认不向模型注入记忆或历史问答。

```yaml
context:
  memory_items: 4
  history_turns: 2
  max_tokens: 8192
```

```python
await rt.memory.put("analyst", "报告格式", "CSV", workspace_id=space.id, pinned=True)
await rt.memory.put(
    "analyst", "范围", "只看样本 A 和 B", session_id=session.id, tags=("样本",), ttl_seconds=3600
)
matches = await rt.memory.search("analyst", "样本", session_id=session.id)
await rt.memory.forget("analyst", "范围", session_id=session.id)
```

- 应用显式写入记忆。传入 session_id 时仅在该会话使用，传入 workspace_id 且不指定会话时可跨会话复用。两类记忆都按 Agent 注册名隔离，并持久化到 SQLite。会话记忆默认随会话保留，可设置有效期。
- 同一范围内重复写入同一 key 时替换内容与选项、保留 ID 并递增 revision。会话项优先于同名的工作空间项。会话项过期或移除后，工作空间默认值恢复可见。
- 检索匹配键、正文和标签，使用子串、英文词和中文相邻字对。空查询返回当前可见项。自动召回会优先考虑 pinned 条目，随后按匹配度和新旧排序。显式 search 查询仍按关键词过滤。没有向量搜索或自动提炼。
- Run 启动时将候选记忆固定在 memory_snapshot 中。当前问题和最新工具批次优先，剩余预算先放入可容纳的完整记忆，再放历史问答。记忆进入用户消息的数据区。context.built 事件中的 memory_items 和 dropped_memories 给出实际使用量和舍弃量。
- 修改、过期和 forget 只影响后续 Run。已启动或暂停的 Run 按原快照继续，历史快照也不会被清除。此设计便于审计，不能用 forget 替代数据彻底删除。已启用记忆时，选中的信息可能发送至所选模型服务，请勿保存密钥。

## 工作文件和版本化产物

```python
await rt.workspaces.write(space.id, "drafts/report.md", "# 初稿")
files = await rt.workspaces.files(space.id)
original = await rt.artifacts.publish(run.id, "drafts/report.md")
await rt.workspaces.write(space.id, "drafts/report.md", "# 修订稿", overwrite=True)
updated = await rt.artifacts.publish(run.id, "drafts/report.md")
await rt.artifacts.checkout(original.id, "review/original.md")
versions = await rt.artifacts.list(task_id=task.id, name="report.md")
```

- 文件保存在运行时数据目录下的 `workspaces/<workspace_id>/files/`。支持嵌套目录，写入接受文本或 bytes，`read` 返回 bytes。默认禁止覆盖。文件 API 面向 macOS 和 Linux，使用目录描述符处理相对路径，拒绝路径穿越和跟随符号链接。
- `publish` 从 Run 所属工作空间获取文件。也可以用 `await rt.artifacts.create(run.id, "report.md", text)` 直接创建。版本按 Task 和文件名递增，跨重跑保留。文件名不含目录。工作文件后续修改不会影响已发布版本。
- 产物内容保存在 SQLite 独立二进制表，读取时校验 SHA-256。通过 `get` 查元数据，`read` 取 bytes，`checkout` 将某版本导出到所属工作空间。Run 的 artifact_ids 记录关联产物。按需用 `await rt.runs.get(run.id)` 刷新先前取得的快照。
- 返回 ArtifactDraft 的工具会将产物、步骤输出和 artifact.created 事件放在同一个事务中。Step 只保存 ID、名称、版本、类型、大小和摘要，LangGraph 回放成功步骤时复用该引用。手动发布发生在 Run 结束之后时，可从事件历史查询新增记录。

## 工具产出和跨任务复用

```python
from qtrade_agent import ArtifactDraft, current_tool_context


async def generate(arguments, operation_id):
    return ArtifactDraft("samples.csv", "symbol,value\nA,12\nB,18\n", media_type="text/csv")


async def summarize(arguments, operation_id):
    ctx = current_tool_context()
    data = ctx.read_artifact(ctx.inputs[0].id)
    return {"rows": len(data.decode().splitlines()) - 1}
```

创建后续任务时显式传递 `input_artifact_ids=(original.id,)`。仅允许同一工作空间内的引用。模型接收附件元数据，应用注册的本地工具通过 current_tool_context 获取当前步骤身份和附件，read_artifact 只接受本任务声明的附件。需要让模型看到的正文或统计数据由工具显式返回。MCP 服务不会自动取得本地文件访问权。

当前 SDK 面向可信应用。工作空间提供逻辑分隔，无法限制任意 Python 代码或替代服务端用户鉴权。应用对外提供接口时应校验用户与工作空间归属，限制数据目录权限。当前文件与产物均按完整内容读写，适合本地研究报告和中小型文件。
