import { useState, useEffect, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  Bell,
  FlaskConical,
  Boxes,
  BrainCircuit,
  ChartPie,
  CheckCheck,
  ChevronRight,
  ChevronsUpDown,
  FolderOpen,
  LayoutDashboard,
  ListChecks,
  Menu,
  MessageSquareText,
  Package,
  PanelLeft,
  Search,
  Send,
  SquareActivity,
  X,
  LogOut,
  Server,
  KeyRound,
  Box,
} from "lucide-react";
import "@fontsource-variable/geist/index.css";
import "./style.css";
import {
  type Workspace,
  type Agent,
  type Artifact,
  type Activity,
  type Run,
  demo,
  api,
  enc,
  go,
  ConsoleContext,
  useApp,
  useData,
  useOp,
  setToken,
  createRun,
} from "./api";
import { Button, Modal, Select, Empty, IconButton, Role } from "./ui";
import { Studio } from "./studio/Studio";
import { Evaluations } from "./evaluations";
import { OverviewPage } from "./overview";
import { Tasks, Agents, Approvals, Detail, Events, Usage } from "./runs";
import { WorkspacePage, Artifacts, Memory, Chat } from "./resources";

const client = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: true, staleTime: 1000 },
  },
});
const nav = [
  [
    "工作台",
    [
      ["overview", "运行概览", LayoutDashboard],
      ["chat", "对话工作台", MessageSquareText],
      ["agents", "Agent 管理", Boxes],
      ["tasks", "任务中心", ListChecks],
      ["approvals", "审批中心", CheckCheck],
    ],
  ],
  [
    "资源管理",
    [
      ["workspaces", "工作空间", FolderOpen],
      ["memory", "记忆管理", BrainCircuit],
      ["artifacts", "产物管理", Package],
    ],
  ],
  [
    "监控分析",
    [
      ["evaluations", "评测中心", FlaskConical],
      ["events", "事件日志", SquareActivity],
      ["usage", "用量与成本", ChartPie],
    ],
  ],
] as const;
function Logo() {
  return (
    <div className="brand">
      <svg viewBox="0 0 40 40" fill="none">
        <path
          d="M19 2 35 11 35 26 29 22 29 15 19 9 9 15 9 25 19 31 22 29 28 33 19 38 3 29 3 11Z"
          fill="currentColor"
        />
        <path d="M19 16 37 28 37 35 19 23Z" fill="currentColor" />
      </svg>
      QTrade<span>Agent</span>
    </div>
  );
}
function NewTask({
  agent,
  attachment,
  close,
}: {
  agent?: string;
  attachment?: string;
  close: () => void;
}) {
  const { wid, agents } = useApp();
  const available = agents.filter((a) => a.can_start);
  const [role, setRole] = useState(agent || available[0]?.name || "");
  const [text, setText] = useState("");
  const [file, setFile] = useState(attachment || "");
  const [tokens, setTokens] = useState(""),
    [seconds, setSeconds] = useState(""),
    [cost, setCost] = useState("");
  const { act, busy } = useOp();
  const q = useData<Artifact[]>("artifacts?workspace_id=" + enc(wid));
  function submit(e: FormEvent) {
    e.preventDefault();
    act(async () => {
      const run = await createRun(
        wid,
        role,
        text.trim(),
        undefined,
        file ? [file] : [],
        tokens || seconds || cost
          ? {
              max_tokens: tokens ? Number(tokens) : undefined,
              max_seconds: seconds ? Number(seconds) : undefined,
              max_cost_usd: cost || undefined,
            }
          : undefined,
      );
      close();
      go("run/" + run.id);
    });
  }
  return (
    <Modal title="新建任务" close={close}>
      <form onSubmit={submit} className="fields">
        <label>
          执行 Agent
          <Select
            label="执行 Agent"
            value={role}
            onChange={(e) => setRole(e.target.value)}
          >
            {available.map((a) => (
              <option key={a.name}>{a.name}</option>
            ))}
          </Select>
        </label>
        {!available.length && <p>没有可用入口，请先启用 Agent。</p>}
        <label>
          任务描述
          <textarea
            required
            placeholder="输入要交给 Agent 的任务…"
            rows={5}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <label>
          输入产物（可选）
          <Select
            label="输入产物"
            value={file}
            onChange={(e) => setFile(e.target.value)}
          >
            <option value="">不附加产物</option>
            {q.data?.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name} · v{f.version} · {f.id.slice(0, 6)}
              </option>
            ))}
          </Select>
        </label>
        <details>
          <summary>任务树总预算（可选）</summary>
          <p className="tiny py-2">
            主任务和子任务共享额度，等待审批计时。限制费用需已配置模型单价。
          </p>
          <div className="grid grid-cols-3 gap-2">
            <label>
              Token 上限
              <input
                type="number"
                min="0"
                value={tokens}
                onChange={(e) => setTokens(e.target.value)}
              />
            </label>
            <label>
              总时长（秒）
              <input
                type="number"
                min="0.01"
                step="any"
                value={seconds}
                onChange={(e) => setSeconds(e.target.value)}
              />
            </label>
            <label>
              费用（美元）
              <input
                type="number"
                min="0"
                step="any"
                value={cost}
                onChange={(e) => setCost(e.target.value)}
              />
            </label>
          </div>
        </details>
        <div className="actions">
          <Button type="button" onClick={close}>
            取消
          </Button>
          <Button variant="primary" disabled={busy || !role || !text.trim()}>
            <Send />
            创建并运行
          </Button>
        </div>
      </form>
    </Modal>
  );
}
function SearchBox({ close }: { close: () => void }) {
  const { wid, agents } = useApp();
  const [text, set] = useState("");
  const q = useData<Activity[]>(
    "activity?workspace_id=" +
      enc(wid) +
      "&roots=false&limit=6&query=" +
      enc(text),
  );
  const filtered = agents.filter((a) =>
    a.name.toLowerCase().includes(text.toLowerCase()),
  );
  return (
    <Modal title="全局搜索" close={close}>
      <input
        placeholder="输入任务内容、ID 或 Agent 名称"
        value={text}
        onChange={(e) => set(e.target.value)}
      />
      <p className="muted mt-5 mb-2">Agent</p>
      <div className="row flex-wrap gap-2">
        {filtered.map((a) => (
          <Button
            key={a.name}
            size="sm"
            onClick={() => {
              go("agents/" + enc(a.name));
              close();
            }}
          >
            <Role name={a.name} />
            {a.name}
          </Button>
        ))}
      </div>
      <p className="muted mt-5 mb-2">任务</p>
      {q.data?.length ? (
        q.data.map(({ task, run }) => (
          <button
            className="row search-result"
            key={task.id}
            onClick={() => {
              go(run ? "run/" + run.id : "tasks");
              close();
            }}
          >
            <Role name={task.agent} />
            <span className="truncate">{task.input}</span>
            <ChevronRight size={14} />
          </button>
        ))
      ) : (
        <Empty loading={q.isLoading} error={q.error} />
      )}
    </Modal>
  );
}
function Login({ connect }: { connect: () => void }) {
  const [key, set] = useState(""),
    [error, fail] = useState(""),
    [busy, wait] = useState(false);
  return (
    <div className="login">
      <form
        className="panel fields"
        onSubmit={async (e) => {
          e.preventDefault();
          wait(true);
          setToken(key.trim());
          try {
            await api("agents");
            connect();
          } catch (err) {
            fail((err as Error).message);
          } finally {
            wait(false);
          }
        }}
      >
        <Logo />
        <h1>连接管理控制台</h1>
        <p className="muted">
          使用当前服务的操作员令牌，令牌仅保存在页面内存中。
        </p>
        <label>
          API 令牌
          <input
            type="password"
            value={key}
            required
            autoComplete="off"
            onChange={(e) => set(e.target.value)}
            placeholder="QTRADE_API_KEY"
          />
        </label>
        {error && <p className="negative">{error}</p>}
        <Button disabled={busy} variant="primary">
          <KeyRound />
          连接服务
        </Button>
      </form>
    </div>
  );
}
function Shell() {
  const [route, setRoute] = useState(location.hash.slice(1) || "overview");
  const [section, id] = route.split("/");
  const [wid, switchWorkspace] = useState("default");
  const [collapsed, toggle] = useState(false),
    [mobile, show] = useState(false);
  const [search, setSearch] = useState(false),
    [task, setTask] = useState<{ agent?: string; attachment?: string } | null>(
      null,
    );
  const [toast, notify] = useState("");
  useEffect(() => {
    if (toast) {
      const t = setTimeout(() => notify(""), 4200);
      return () => clearTimeout(t);
    }
  }, [toast]);
  useEffect(() => {
    const routeChange = () => {
      setRoute(location.hash.slice(1) || "overview");
      show(false);
      window.scrollTo(0, 0);
    };
    const keys = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearch(true);
      }
      if (e.key === "Escape") show(false);
    };
    window.addEventListener("hashchange", routeChange);
    window.addEventListener("keydown", keys);
    return () => {
      window.removeEventListener("hashchange", routeChange);
      window.removeEventListener("keydown", keys);
    };
  }, []);
  const agents = useData<Agent[]>("agents", 12000),
    ws = useData<Workspace[]>("workspaces");
  const pending = useData<Run[]>(
    "pending?limit=500&workspace_id=" + enc(wid),
    4000,
  );
  const count = pending.data?.length ?? 0;
  const active = section === "run" ? "tasks" : section;
  const group = nav.find((g) => g[1].some((n) => n[0] === active));
  const title = group?.[1].find((n) => n[0] === active)?.[1] || "运行概览";
  const error = agents.error || ws.error || pending.error;
  const view = () => {
    switch (section) {
      case "tasks":
        return <Tasks />;
      case "chat":
        return <Chat />;
      case "approvals":
        return <Approvals />;
      case "agents":
        return <Agents id={id} />;
      case "run":
        return <Detail id={id} />;
      case "evaluations":
        return <Evaluations id={id} />;
      case "events":
        return <Events />;
      case "usage":
        return <Usage />;
      case "workspaces":
        return <WorkspacePage />;
      case "memory":
        return <Memory />;
      case "artifacts":
        return <Artifacts />;
      default:
        return <OverviewPage />;
    }
  };
  return (
    <ConsoleContext.Provider
      value={{
        wid,
        switchWorkspace,
        agents: agents.data ?? [],
        workspaces: ws.data ?? [],
        pending: pending.data ?? [],
        newTask: (agent, attachment) => setTask({ agent, attachment }),
        notify,
      }}
    >
      <div
        className={
          "shell " +
          (collapsed ? "collapse-nav " : "") +
          (mobile ? "mobile-open" : "")
        }
      >
        {mobile && (
          <button
            className="scrim"
            aria-label="关闭菜单"
            onClick={() => show(false)}
          />
        )}
        <aside>
          <a href="#people" aria-label="QTrade">
            <Logo />
          </a>
          <div className="space">
            <Box size={18} />
            <span className="truncate">
              {ws.data?.find((w) => w.id === wid)?.name ?? "工作空间"}
            </span>
            <ChevronsUpDown size={15} />
            <select
              aria-label="切换工作空间"
              value={wid}
              onChange={(e) => {
                switchWorkspace(e.target.value);
                show(false);
                go("overview");
              }}
            >
              {ws.data?.map((w) => (
                <option value={w.id} key={w.id}>
                  {w.name}
                </option>
              ))}
            </select>
          </div>
          <nav>
            {nav.map(([group, links]) => (
              <div key={group}>
                <p>{group}</p>
                {links.map(([path, name, Icon]) => (
                  <a
                    href={"#" + path}
                    title={name}
                    key={path}
                    className={active === path ? "active" : ""}
                    onClick={() => show(false)}
                  >
                    <Icon size={18} />
                    <span>{name}</span>
                    {path === "approvals" && count > 0 && <b>{count}</b>}
                  </a>
                ))}
              </div>
            ))}
          </nav>
          <div className="side-bottom">
            <Server size={17} />
            <div>
              <strong>{demo ? "离线演示" : "本地服务"}</strong>
              <span>
                <i className={error ? "bad" : ""} />
                {error ? "连接异常" : "服务在线"}
              </span>
            </div>
            {!demo && (
              <IconButton
                label="断开连接"
                onClick={() => window.dispatchEvent(new Event("signout"))}
              >
                <LogOut />
              </IconButton>
            )}
          </div>
        </aside>
        <div className="content">
          <header>
            <IconButton
              className="desktop-toggle"
              label="折叠侧栏"
              onClick={() => toggle(!collapsed)}
            >
              <PanelLeft />
            </IconButton>
            <IconButton
              className="mobile-toggle"
              label="展开菜单"
              onClick={() => show(true)}
            >
              <Menu />
            </IconButton>
            <span className="divider" />
            <span className="muted crumb">{group?.[0] ?? "工作台"}</span>
            <ChevronRight size={14} className="crumb muted" />
            <span>{section === "run" ? "运行详情" : title}</span>
            <div className="spacer" />
            <a href="#people" className="positive">
              数字员工
            </a>
            <button
              className="search"
              onClick={() => setSearch(true)}
              aria-label="搜索"
            >
              <Search size={15} />
              <span>搜索任务、Agent…</span>
              <kbd>⌘ K</kbd>
            </button>
            <IconButton
              className="bell"
              label={"审批通知 " + count}
              onClick={() => go("approvals")}
            >
              <Bell />
              {count > 0 && <i />}
            </IconButton>
            <span className="divider" />
            <span className="avatar" title={demo ? "演示操作员" : "操作员"}>
              QT
            </span>
          </header>
          <main key={wid + route}>
            {error && (
              <div className="warning">
                服务连接异常 · {error.message}{" "}
                <button onClick={() => client.invalidateQueries()}>重试</button>
              </div>
            )}
            {ws.data && agents.data ? (
              view()
            ) : (
              <Empty loading={!error} error={error} />
            )}
          </main>
        </div>
        {search && <SearchBox close={() => setSearch(false)} />}
        {task && <NewTask {...task} close={() => setTask(null)} />}
        {toast && (
          <button role="alert" className="toast" onClick={() => notify("")}>
            {toast}
            <X size={14} />
          </button>
        )}
      </div>
    </ConsoleContext.Provider>
  );
}
function App() {
  const [connected, set] = useState(demo);
  const [route, setRoute] = useState(location.hash.slice(1) || "people");
  useEffect(() => {
    const sync = () => setRoute(location.hash.slice(1) || "people");
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);
  useEffect(() => {
    function logout() {
      setToken("");
      client.clear();
      set(false);
    }
    window.addEventListener("signout", logout);
    return () => window.removeEventListener("signout", logout);
  }, []);
  if (
    connected &&
    ["people", "connections", "library", "knowledge"].includes(
      route.split("/")[0],
    )
  )
    return <Studio route={route} />;
  return connected ? <Shell /> : <Login connect={() => set(true)} />;
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={client}>
    <App />
  </QueryClientProvider>,
);
