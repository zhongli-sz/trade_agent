# 工具、技能与 MCP

在项目根目录执行 `uv run --frozen python examples/capabilities.py --offline`。离线决策函数会调用本机 MCP 子进程和 Python 工具，最后输出 `A=12，B=18，B−A=6`。去掉 `--offline` 后使用分析员角色中指定的 Codex CLI 模型，需要本机已登录并联网。

[示例程序](../examples/capabilities.py) 从 [角色配置](../agents/analyst/agent.yaml) 选择 [sample-comparison](../skills/sample-comparison/SKILL.md)，加载计算口径，并行查询 A、B，最后计算 B−A。模拟数据来自 [本地服务](../examples/sample_mcp.py)。

## 1. 注册和授权

```python
from pydantic import BaseModel

from qtrade_agent import ToolRegistry


class Pair(BaseModel):
    a: int
    b: int


tools = ToolRegistry()


@tools.tool("difference", description="计算 B 减 A", args_schema=Pair)
async def difference(arguments, operation_id):
    return arguments["b"] - arguments["a"]
```

也可使用 `tools.register(name, Tool(...))` 或 `register_many(mapping)`。注册前检查名称和冲突，批量注册失败不会覆盖已有工具。通过 `list(tools)` 枚举名称，通过 `tools[name]` 查询定义。删除注册项使用 `unregister(name)`。已经装配的角色保留自己的工具映射。

- `build_agent(spec, providers=..., tools=tools, skills=skills)` 仅选择角色中明确允许的工具和技能。回调型 `Agent(decide, tools)` 使用传入的全部工具，传入前要按角色筛选。
- 本地工具使用 Pydantic 校验，MCP 工具使用服务端 inputSchema 校验。工具名、参数、调用 ID 在分发前校验。角色不允许的动作会终止本轮。不要在工具参数验证器中产生副作用。
- `requires_approval=True` 可对读取操作增加人工审批。`write=True` 表示可能产生外部副作用，每次只能单独分发且必须审批。执行器会检查持久化审批记录的 Run、依赖步骤、工具名和参数。已批准的工具仍需在服务端验证调用者身份和权限。
- 从 LangGraph 执行时，工具沿用 Step 和 Attempt 生命周期。直接调用 Python handler 会绕开框架的校验、审批和审计。

## 2. 按需加载技能

`SkillRegistry.discover("skills")` 枚举一级子目录的 SKILL.md，通过 `catalog()` 查看元数据。角色的 `skills` 字段是允许使用的技能名列表。示例角色包含以下配置。

```yaml
skills: [sample-comparison]
tools: [demo__sample_lookup, difference]
```

技能采用 YAML 头部和 Markdown 正文。

```markdown
---
name: sample-comparison
description: 比较两个模拟样本并注明来源
version: "1.0"
requires:
  tools: [demo__sample_lookup, difference]
resources: [references/method.md]
---

先阅读 references/method.md，再调用已授权的工具查询和计算。
```

1. **发现**。发现时读取本地文件计算摘要。初始系统消息仅加入所选技能的名称和描述。缺失的技能或未获角色授权的工具依赖会导致装配失败。
2. **激活**。模型调用 `load_skill(name)`，产生 `skill_load` 步骤和 `skill.loaded` 事件。从下一轮开始，技能正文固定加入当前 Run 的系统消息并参与预算计算。旧工具观察被裁剪后，已激活指令仍有效。重跑会清空激活状态。
3. **参考资料**。已激活的技能可通过 `read_skill_resource(name, path)` 读取声明过的 UTF-8 文件。路径限于技能目录内的 `references/`，允许 md、txt、json、csv。单文件上限为 256 KiB。参考资料以工具结果返回，仍受上下文预算限制。

角色启用技能后请为内置工具保留 `load_skill` 和 `read_skill_resource` 两个名称。只加载可信的技能包，技能正文会进入系统消息。Skill 不会自动执行目录内脚本，执行代码需要另行注册工具。Run 快照包含技能文件摘要，恢复时检查配置，读取时再次核对内容。修改技能后可启动新 Run。

## 3. 连接 MCP

在应用启动阶段建立连接，然后创建 Agent 和 Runtime。MCP 管理器应作为外层异步上下文，并在同一 asyncio 任务中依次连接、退出。图内的工具调用可以并行。

```python
import sys

from qtrade_agent import MCPClientManager


async def inspect_server(tools):
    async with MCPClientManager(tools) as clients:
        names = await clients.connect_stdio(
            "demo",
            command=sys.executable,
            args=["examples/sample_mcp.py"],
            read_only={"sample.lookup"},
        )
        print(names)
        print(await clients.list_resources("demo"))
        print(await clients.read_resource("demo", "samples://demo/about"))
        print(await clients.list_prompts("demo"))
        print(await clients.get_prompt("demo", "compare", {"symbol": "A"}))
```

Streamable HTTP 使用 `await clients.connect_http("market", url=endpoint, headers=headers, read_only={"quotes"})`。连接参数由应用注入，禁止从模型输出拼接进程命令、服务地址或认证头。管理器不向角色自动公开资源或提示词，应用可通过上面的接口自行筛选。

| 项目 | 约定 |
| --- | --- |
| 工具名 | 使用服务别名、双下划线和规范化工具名。例如 sample.lookup 在 demo 服务下为 demo__sample_lookup。名称最长 64 个字符，冲突或超长会拒绝整批注册 |
| 读写策略 | `read_only` 填服务端原始工具名。默认按写操作处理。只把已确认无副作用的工具列入只读集合 |
| 结果 | 优先返回 structuredContent，其次为单个文本块或序列化内容块列表。isError 进入失败处理 |
| 外部写入 | 将 operation_id 放进 MCP 请求的 `_meta["qtrade/operation_id"]`。服务端需自行支持去重与对账。结果未知时沿用运行时的 reconciliation 流程 |
| 版本与恢复 | 同一服务的地址、实现或访问范围改变时更新 connect 方法的 version 参数。重启后先重连并重新装配 Agent，再恢复 Run。快照包含来源、版本、输入定义和审批策略 |
| 连接生命周期 | 连接时分页发现工具，关闭时移除本次注册项。当前没有自动重连和动态工具刷新，重新连接后应重新装配角色 |

### 数字员工的能力库

普通角色用 `AgentSpec.tools` 和 `AgentSpec.skills` 指定权限。数字员工只能使用应用显式共享的能力。参考[示例注册表](../examples/capabilities.py)中的 `sample_capabilities`，它在同一个异步上下文中注册本地 `difference`、连接示例 MCP 服务并发现 Skills。

- 通过 HTTP 服务接入时，传入 `create_app(..., employee_capabilities=sample_capabilities)`。传入工厂函数，服务会在启动和关闭时管理连接。直接使用 SDK 时，在注册表有效期内将 `employee_tools=tools, employee_skills=skills` 传给 `AgentRuntime.open`。
- 在 `GET /v1/digital-employees/catalog` 查看可选项。工具或 Skill 的 `reason` 非空时，先检查它是否仅授权给其他角色、依赖缺失、需要审批或受策略限制。只读的本地工具也可作为 Skill 的依赖。
- 岗位的 `mcp_tools` 存放单独授权的 MCP 调用名，`agent_skills` 存放需要预加载的 Skill 名，`skills` 存放内置规则。选择 `sample-comparison` 时会一并绑定 `demo__sample_lookup` 和 `difference`。实际操作见[能力库指南](digital-employees.md#从能力库增强数字员工)。

## 4. 观测与测试

`context.built` 中的 active_skills 记录当前激活技能。普通工具每次尝试产生 `tool.started` 和 `tool.completed`，后者包含状态和耗时，可用 attempt_id 与步骤关联。外部写入失联时，查看 operation_id 进行业务核实。

```sh
uv run --frozen pytest -q tests/test_skills_tools.py tests/test_mcp.py tests/test_employee_library.py
```

[技能和工具测试](../tests/test_skills_tools.py) 覆盖文件边界、按需加载、审批与恢复。[MCP 测试](../tests/test_mcp.py) 使用真实 stdio 子进程与进程内 ASGI 服务，覆盖工具调用、命名冲突、资源、提示词和写入审批。
