# 版本更新说明

## v0.9.0 · 数字员工工作台

- 工作台使用服务端草稿和不可变的发布快照。可调试岗位、查看执行树和最近调用、为调用方签发或撤销密钥。
- 规则和模型共用 LangGraph 核心。新增 `local_decision` 步骤，区分本地规则与模型调用。内部版本角色使用 `employee.` 前缀。
- Prompt 岗位可选择 Codex CLI、Ollama 或兼容 Chat Completions 的服务。[Tiny-Jev](docs/model-agents.md#用-tiny-jev-做本地分类) 支持本地工单分流。一个岗位可处理多种事项，分别定义输入和交付字段。示例包含财务核对、简历评分和面试提纲。
- [能力库](docs/capabilities.md#数字员工的能力库)展示可共享的只读 MCP 工具、Skills 和依赖。[知识库](docs/digital-employees.md#维护员工手册和其他制度)支持按版本发布文档，调用结果可返回引用章节与计算明细。

### 从 v0.8.0 升级

1. 在仓库根目录运行 `uv sync --frozen`，安装新增的 PDF 和 DOCX 解析依赖。使用控制台的部署还需运行 `npm --prefix console ci` 和 `npm --prefix console run build`，更新 `console/dist/`。
2. 检查已有角色注册名，避免占用 `employee.` 前缀。控制台首页改为 `#people`，原运行概览仍在 `#overview`。开发演示默认使用临时目录，保留岗位请设置 `QTRADE_STUDIO_DIR`。
3. 先用[离线示例](docs/digital-employees.md#离线验证发布与调用)验证接入。演示后端会自动检测本机模型，按需[启用或禁用](docs/digital-employees.md#本地使用)。操作员令牌与岗位调用密钥分开管理。

## v0.8.0 · 2026-12-25

从仓库初始版本 `0.4.0` 升级后，可以把一个任务分给多个 Agent，在浏览器中审批和追踪每个分支，再用同一组用例检查角色调整是否引入回归。原有的 Python SDK 和离线示例仍可独立运行。

### 新增功能

- **多 Agent 协作**　主管可以并行委派任务、转交指定产物并汇总结果。子任务有独立的运行记录和检查点。应用可以限制委派深度、并行数、工具调用次数和写入权限。详见[委派与权限](docs/multi-agent.md)。
- **HTTP 服务与可观测性**　通过 FastAPI 创建任务、提交审批、取消或恢复运行。客户端可以按事件序号续读 SSE，查看整棵执行树的用量和预估费用，或通过 Prometheus 采集指标。详见[服务接入指南](docs/service.md)。
- **Web Console**　在浏览器中查看运行趋势、发起对话、处理审批和对账，展开步骤查看每次尝试。支持管理工作空间、会话、记忆和产物。详见[控制台指南](docs/console.md)。
- **评测与回归测试**　按版本保存评测集，对回答、工具调用、Token 用量和耗时设置断言。报告会列出相对基线退步和修复的用例。可通过控制台、SDK、HTTP 或命令行运行，详见[评测与 CI](docs/evaluations.md)。

### 升级与验证

使用 Python 3.12+ 和 uv，在项目根目录更新依赖并运行[离线协作示例](examples/supervisor.py)。

```sh
uv sync --frozen
uv run --frozen python examples/supervisor.py
```

看到「复核通过，差值为 6」即表示分析、质检和产物复核已完成。该示例无需模型账号。要体验网页审批和评测，另需 Node.js（推荐 22.12+）和 npm。在未设置 `QTRADE_API_URL` 的终端中运行以下命令。

```sh
npm --prefix console ci
npm --prefix console run dev
```

开发服务器默认启动临时后端，退出后数据清除。持久化部署需单独构建控制台，Python wheel 不包含前端资源。

### 接入注意事项

- 同一数据目录只允许一个 Runtime，HTTP 服务使用单个 worker。升级前若有待审批或待对账的任务，请保留原角色、工具版本与运行配置，以便恢复。
- 主管成功返回汇总时，子任务仍可能失败。判断业务结果时请检查子 Run 的状态。评测会将任一分支执行失败记为用例异常，并拒绝写入或需要审批的动作。
- 示例服务使用单个操作员令牌，可访问所有工作空间。只在受信环境中使用。服务令牌与 `researcher.py --live` 的模型密钥使用同名环境变量 `QTRADE_API_KEY`，请在不同进程环境中分别配置。
