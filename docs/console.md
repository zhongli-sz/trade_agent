# QTrade Agent Web Console

前端位于 [console](../console)，使用 React、TypeScript、Vite、Tailwind CSS、Radix UI、TanStack Query 和 Recharts。页面使用哈希路由，刷新深层链接无需配置额外的 URL 重写规则。以下命令都从项目根目录执行。推荐 Node.js 22.12+、npm、Python 3.12+ 和 uv。

## 独立演示

```sh
npm --prefix console ci
npm --prefix console run dev
```

在终端显示的本机地址打开页面，默认是 [127.0.0.1:5173](http://127.0.0.1:5173/)。未配置 `QTRADE_API_URL` 时，Vite 启动[演示后端](../examples/console_demo.py)，用随机端口、临时操作员令牌和临时 SQLite 目录。代理仅为未带认证头的演示管理请求添加凭据。`/invoke` 始终需要调用方提供岗位专用密钥。请勿将开发服务器对公网开放。

### 数字员工工作台

首页是[数字员工目录](http://127.0.0.1:5173/#people)。草稿、已发布的版本和系统授权都保存在服务端。使用 `QTRADE_STUDIO_DIR=.qtrade/studio npm --prefix console run dev` 可让开发服务保留这些数据。创建和调试岗位、启用模型、签发密钥和外部调用的方法见[数字员工接入指南](digital-employees.md)。

新目录中的样例取决于首次启动时的[生成模型配置](digital-employees.md#本地使用)。重启后会保留原有岗位。

| 体验目标 | 操作 |
| --- | --- |
| 规则核对 | 用[离线命令](../README.md#体验-agent-web-console)启动，打开[财务报销专员](http://127.0.0.1:5173/#people/expense-review/trial)。将报销金额改为 `1160`，在「已交凭证」补充行程单，再运行一次，核对两个疑点是否消失 |
| 制度检索 | 配置生成模型后用新目录启动，打开[财务专员](http://127.0.0.1:5173/#people/finance/trial)，运行差旅住宿报销样例。核对引用章节、每晚标准和申报差额。更多案例见[员工手册测试](handbook-tests.md) |
| 招聘 | 在[招聘专员](http://127.0.0.1:5173/#people/resume-review/trial)的规则样例里补充 Redis 经历，观察匹配词变化。Prompt 模板支持简历筛选、招聘需求整理和面试提纲 |

[能力库](http://127.0.0.1:5173/#library)展示只读工具和 Skills，[知识库](http://127.0.0.1:5173/#knowledge)管理制度版本。草稿试运行通过后，发布岗位并到[系统接入](http://127.0.0.1:5173/#connections)添加调用方。「查看执行树」可跳到开发控制台检查步骤和尝试。

### 开发控制台

点击右上角「开发控制台」或打开[运行概览](http://127.0.0.1:5173/#overview)，使用已有的 Agent 运行时。

- 预置历史是合成的终态记录，用来展示趋势和用量。演示价格和 Token 不对应真实账单。
- 新任务、委派、检查点、审批、文件和记忆操作通过运行时执行。离线模型给出确定的示例回复，不连接外部模型或市场数据。
- 选择 Supervisor 创建任务，打开「实时事件」观察子任务。回到详情批准检查，在「执行树」展开 Step 查看 Attempt。拒绝后子 Run 会失败，主管仍可成功完成状态汇报。
- 按 Ctrl+C 退出开发服务器。未指定持久化目录时，演示数据随临时后端退出而清除。

## 使用持久化服务

在同一个终端构建静态资源并启动示例服务。可以用已有的操作员令牌替代临时生成的值。

```sh
npm --prefix console ci
npm --prefix console run build
export QTRADE_CONSOLE_DIR="$PWD/console/dist"
export QTRADE_API_KEY="$(openssl rand -hex 32)"
printf '%s' "$QTRADE_API_KEY" | pbcopy
uv run --frozen python examples/service.py
```

在 macOS 上，`pbcopy` 把令牌复制到剪贴板，其他平台可通过自己的凭据管理工具传递令牌。登录 [127.0.0.1:8000/console/](http://127.0.0.1:8000/console/) 时直接粘贴令牌，不加 Bearer 前缀。示例服务默认使用 `.qtrade/service`，提供 lead 和 reviewer 两个角色。接入真实模型时，将应用方绑定好的角色传入自己的 FastAPI 工厂。

```python
app = create_app(directory, agents, api_key=key, console_dir="console/dist")
```

`console_dir` 只指向构建产物目录。Python wheel 不包含前端包，请单独部署 `console/dist/`。不指定目录时保持原有 API 行为。页面本身可以公开加载，业务请求需要认证。令牌仅在页面内存中保留。退出连接或刷新后须重新输入。当前使用单个受信操作员，工作空间切换用于筛选数据，操作员有权读取所有工作空间。对外部署前需要用户级授权和 HTTPS。每个数据目录只运行一个 worker。

开发前端时也可连接已运行的服务。在另一个终端执行以下命令后，浏览器会要求输入服务令牌。目标地址只填写信任的服务源地址。

```sh
QTRADE_API_URL=http://127.0.0.1:8000 npm --prefix console run dev
```

## 功能和数据口径

| 页面 | 操作与数据来源 |
| --- | --- |
| 运行概览 | 按当前空间查看 24 小时、7 天或 30 天的滚动统计，对比前一个等长周期。总数按创建时间计入父子 Run，成功率以终态 Run 为分母。报价或用量缺失时费用显示为横线 |
| 对话工作台 | 选择角色，发送消息或附加产物，重命名、归档或恢复会话。每次发送创建独立 Task，展示该 Task 最新一次运行的回答。上下文历史由角色的 `context.history_turns` 决定 |
| Agent 管理 | 查看角色、工具、委派关系和入口状态。暂停入口影响所有工作空间的新任务和重跑，已启动任务仍可继续 |
| 任务中心 | 搜索任务名、角色或最新运行 ID，按状态和角色筛选，可显示子任务。在详情切换 Run、重跑、取消或恢复遗留执行 |
| 执行树与实时事件 | 通过 `parent_step_id` 关联子树。SSE 使用带认证的 fetch 和全局事件游标，流断开后可续读，暂停和终态关闭。面板显示最近 500 条 |
| 审批中心 | 列出当前空间待审批、待对账的叶子 Run。仅在验证外部写入成功后勾选确认并提交 JSON 回执 |
| 工作空间 | 创建、重命名、切换空间，新建和下载工作文件。新文件使用相对路径，拒绝直接覆盖 |
| 记忆管理 | 按角色和范围检索、新增、编辑、置顶和删除。选择会话后包含可见的工作空间记忆，同键会话记忆优先 |
| 产物管理 | 查看版本、哈希和来源运行，下载、写入工作空间或附加到新任务 |
| [评测中心](evaluations.md) | 导入评测集、发布版本、选择回归基线、查看标签通过率和失败原因，从用例进入运行详情并导出报告 |
| 事件日志与用量 | 按游标翻看工作空间事件，展开查看载荷。用量页按模型汇总全部历史，执行详情只汇总所选 Run 及其子树 |

仪表盘和列表定时更新。运行详情的实时事件使用 SSE。快捷键 ⌘K 或 Ctrl+K 可搜索角色和当前空间的任务。

## 接口与测试

开发控制台使用 [HTTP API](service.md)。 `/v1/overview`、`/v1/activity`、`/v1/events`、`/v1/workspaces`、`/v1/sessions`、`/v1/memory` 和 `/v1/artifacts` 均受同一 Bearer 认证保护。完整参数和响应可以从服务的 `/docs` 查看。

```sh
uv run --frozen pytest -q -W error
npm --prefix console run build
npm --prefix console test
```

Playwright 测试默认使用本机 Chrome，并在端口 5180 启动独立演示，使用临时数据目录。若使用 Playwright 安装的 Chromium，可设置 `PW_CHANNEL=chromium`。测试覆盖岗位配置、试运行、系统密钥与外部调用、审批、实时事件、重跑、会话、记忆、产物、移动导航和入口开关。
