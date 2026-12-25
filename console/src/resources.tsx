import { useEffect, useRef, useState } from "react";
import {
  Archive,
  ArrowUp,
  ArrowUpRight,
  Download,
  FileText,
  FolderOpen,
  MessageSquare,
  Paperclip,
  Pencil,
  Pin,
  Plus,
  RotateCcw,
  Trash2,
  UserRound,
} from "lucide-react";
import {
  api,
  createRun,
  date,
  download,
  enc,
  go,
  useApp,
  useData,
  useOp,
  type Artifact,
  type Activity,
  type Session,
  type Workspace,
} from "./api";
import {
  Button,
  Empty,
  Heading,
  IconButton,
  Modal,
  Select,
  Status,
  Pager,
} from "./ui";

function NameBox({
  title,
  initial = "",
  save,
  close,
}: {
  title: string;
  initial?: string;
  save: (value: string) => Promise<void>;
  close: () => void;
}) {
  const [name, set] = useState(initial),
    { act, busy } = useOp();
  return (
    <Modal title={title} close={close}>
      <form
        className="fields"
        onSubmit={(e) => {
          e.preventDefault();
          act(async () => {
            await save(name.trim());
            close();
          });
        }}
      >
        <input
          aria-label={title}
          value={name}
          required
          maxLength={200}
          onChange={(e) => set(e.target.value)}
        />
        <div className="actions">
          <Button type="button" onClick={close}>
            取消
          </Button>
          <Button variant="primary" disabled={!name.trim() || busy}>
            确认
          </Button>
        </div>
      </form>
    </Modal>
  );
}
function ChatTurn({ task, run }: Activity) {
  return (
    <>
      <div className="bubble user">
        <UserRound size={17} />
        <div>{task.input}</div>
      </div>
      <div className="bubble">
        <MessageSquare size={17} />
        <div>
          <b>{task.agent}</b>
          <p>
            {run?.output ||
              run?.error ||
              (!task.latest_run_id
                ? "尚未运行"
                : task.status === "active"
                  ? "正在执行任务…"
                  : "")}
          </p>
          {run && (
            <button
              className="row gap-2 tiny mt-3"
              onClick={() => go("run/" + run.id)}
            >
              <Status status={run.waiting_reason || run.status} />
              {run.waiting_reason ? "前往处理" : "运行详情"}
              <ArrowUpRight size={14} />
            </button>
          )}
        </div>
      </div>
    </>
  );
}
export function Chat() {
  const { wid, agents } = useApp(),
    available = agents.filter((a) => a.can_start);
  const { act, busy } = useOp();
  const sessions = useData<Session[]>(
    "sessions?workspace_id=" + enc(wid) + "&include_archived=true",
  );
  const [sid, choose] = useState(""),
    [agent, setAgent] = useState(available[0]?.name ?? ""),
    [draft, set] = useState(""),
    [rename, toggle] = useState(false);
  const [attachment, attach] = useState("");
  const files = useData<Artifact[]>("artifacts?workspace_id=" + enc(wid));
  const session = sessions.data?.find((s) => s.id === sid);
  const [page, paginate] = useState(0);
  const tasks = useData<Activity[]>(
    "activity?workspace_id=" +
      enc(wid) +
      "&session_id=" +
      enc(sid) +
      "&limit=31&offset=" +
      page * 30,
    3000,
    !!sid,
  );
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [tasks.data]);
  function select(id: string) {
    paginate(0);
    choose(id);
    set("");
    attach("");
  }
  function send() {
    if (!agent || busy || !draft.trim()) return;
    act(async () => {
      const id =
        sid ||
        (
          await api<Session>("sessions", "POST", {
            name: draft.trim().slice(0, 28),
            workspace_id: wid,
          })
        ).id;
      paginate(0);
      choose(id);
      await createRun(
        wid,
        agent,
        draft.trim(),
        id,
        attachment ? [attachment] : [],
      );
      set("");
      attach("");
    });
  }
  return (
    <>
      <Heading title="对话工作台">
        <Button variant="primary" onClick={() => select("")}>
          <Plus />
          新建对话
        </Button>
      </Heading>
      <div className="chat panel">
        <section className="sessions">
          <h3>会话记录</h3>
          {sessions.data
            ?.slice()
            .reverse()
            .map((s) => (
              <button
                key={s.id}
                onClick={() => select(s.id)}
                className={s.id === sid ? "chosen" : ""}
              >
                {s.archived ? (
                  <Archive size={14} />
                ) : (
                  <MessageSquare size={14} />
                )}
                <span className="truncate">{s.title}</span>
              </button>
            ))}
          {!sessions.data?.length && (
            <Empty loading={sessions.isLoading} error={sessions.error} />
          )}
        </section>
        <section className="conversation">
          <div className="panel-head">
            <h3 className="truncate">{session?.title || "新对话"}</h3>
            {session && (
              <div className="row">
                <IconButton label="重命名会话" onClick={() => toggle(true)}>
                  <Pencil />
                </IconButton>
                <IconButton
                  label={session.archived ? "恢复会话" : "归档会话"}
                  onClick={() =>
                    act(async () => {
                      await api(
                        "sessions/" +
                          enc(sid) +
                          (session.archived ? "/restore" : "/archive"),
                        "POST",
                      );
                    })
                  }
                >
                  {session.archived ? <RotateCcw /> : <Archive />}
                </IconButton>
              </div>
            )}
          </div>
          <div className="messages" ref={scroll}>
            {sid ? (
              <>
                <Pager
                  page={page}
                  set={paginate}
                  more={(tasks.data?.length ?? 0) > 30}
                />
                {tasks.data
                  ?.slice(0, 30)
                  .reverse()
                  .map((t) => (
                    <ChatTurn {...t} key={t.task.id} />
                  ))}
              </>
            ) : (
              <Empty>选择一个 Agent，发送第一条消息</Empty>
            )}
            {tasks.error && <Empty error={tasks.error} />}
          </div>
          {session?.archived ? (
            <p className="muted p-5">会话已归档，恢复后可继续。</p>
          ) : (
            <div className="compose">
              <textarea
                aria-label="消息"
                rows={3}
                value={draft}
                onChange={(e) => set(e.target.value)}
                placeholder="输入消息，Enter 发送，Shift + Enter 换行"
                onKeyDown={(e) => {
                  if (
                    e.key === "Enter" &&
                    !e.shiftKey &&
                    !e.nativeEvent.isComposing
                  ) {
                    e.preventDefault();
                    send();
                  }
                }}
              />
              <div className="row gap-2">
                <Select
                  label="对话 Agent"
                  value={agent}
                  onChange={(e) => setAgent(e.target.value)}
                >
                  {available.length ? (
                    available.map((a) => <option key={a.name}>{a.name}</option>)
                  ) : (
                    <option value="">暂无入口</option>
                  )}
                </Select>
                <Select
                  label="附加产物"
                  value={attachment}
                  onChange={(e) => attach(e.target.value)}
                >
                  <option value="">附加产物</option>
                  {files.data?.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name} · v{f.version}
                    </option>
                  ))}
                </Select>
                <span className="spacer" />
                <Button
                  variant="primary"
                  size="icon"
                  aria-label="发送"
                  disabled={
                    !draft.trim() ||
                    busy ||
                    !available.some((a) => a.name === agent)
                  }
                  onClick={send}
                >
                  <ArrowUp />
                </Button>
              </div>
            </div>
          )}
        </section>
      </div>
      {rename && (
        <NameBox
          title="重命名会话"
          initial={session?.title}
          close={() => toggle(false)}
          save={async (name) => {
            await api("sessions/" + enc(sid), "PATCH", { name });
          }}
        />
      )}
    </>
  );
}

type Note = {
  id: string;
  key: string;
  value: string;
  tags: string[];
  pinned: boolean;
  session_id: string | null;
  updated_at: string;
  revision: number;
  expires_at: string | null;
};
export function Memory() {
  const { wid, agents } = useApp();
  const [agent, role] = useState(agents[0]?.name ?? ""),
    [sid, choose] = useState(""),
    [query, filter] = useState("");
  const { act, busy } = useOp();
  const sessions = useData<Session[]>("sessions?workspace_id=" + enc(wid));
  const items = useData<Note[]>(
    "memory?workspace_id=" +
      enc(wid) +
      "&agent=" +
      enc(agent) +
      "&query=" +
      enc(query) +
      (sid ? "&session_id=" + enc(sid) : ""),
  );
  const [draft, edit] = useState<Partial<Note> | null>(null),
    [remove, forget] = useState<Note | null>(null);
  function update(n: Partial<Note>) {
    edit({ ...draft, ...n });
  }
  function save() {
    if (!draft) return;
    act(async () => {
      await api("memory", "PUT", {
        agent,
        workspace_id: wid,
        key: draft.key,
        value: draft.value,
        pinned: draft.pinned ?? false,
        session_id: draft.id ? draft.session_id : sid || null,
        tags: draft.tags?.map((t) => t.trim()).filter(Boolean) ?? [],
        ttl_seconds: draft.expires_at
          ? (Date.parse(draft.expires_at) - Date.now()) / 1000
          : null,
      });
      edit(null);
    });
  }
  return (
    <>
      <Heading title="记忆管理">
        <Button variant="primary" disabled={!agent} onClick={() => edit({})}>
          <Plus />
          写入记忆
        </Button>
      </Heading>
      <div className="panel">
        <div className="toolbar">
          <Select
            label="记忆角色"
            value={agent}
            onChange={(e) => role(e.target.value)}
          >
            {agents.map((a) => (
              <option key={a.name}>{a.name}</option>
            ))}
          </Select>
          <Select
            label="记忆范围"
            value={sid}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">工作空间</option>
            {sessions.data?.map((s) => (
              <option value={s.id} key={s.id}>
                {s.title}
              </option>
            ))}
          </Select>
          <input
            className="!w-auto"
            placeholder="搜索记忆"
            value={query}
            onChange={(e) => filter(e.target.value)}
          />
        </div>
        {items.data?.map((n) => (
          <div className="pad separated" key={n.id}>
            <div className="row gap-2">
              {n.pinned && <Pin size={15} className="positive" />}
              <h3>{n.key}</h3>
              <code>{n.session_id ? "会话" : "工作空间"}</code>
              <div className="spacer" />
              <IconButton label="编辑记忆" onClick={() => edit(n)}>
                <Pencil />
              </IconButton>
              <IconButton label="删除记忆" onClick={() => forget(n)}>
                <Trash2 />
              </IconButton>
            </div>
            <p className="my-3 whitespace-pre-wrap">{n.value}</p>
            <div className="row gap-2 tiny flex-wrap">
              修订 {n.revision} · {date(n.updated_at)}
              {n.tags.map((t, i) => (
                <code key={i}>{t}</code>
              ))}
            </div>
          </div>
        ))}
        {!items.data?.length && (
          <Empty error={items.error} loading={items.isLoading}>
            当前范围没有匹配的记忆
          </Empty>
        )}
      </div>
      {draft && (
        <Modal
          title={draft.id ? "编辑记忆" : "写入记忆"}
          close={() => edit(null)}
        >
          <div className="fields">
            <p className="muted">
              {agent} ·{" "}
              {(draft.id ? draft.session_id : sid)
                ? "当前会话"
                : "当前工作空间"}{" "}
              · 相同键将更新原记录
            </p>
            <label>
              记忆键
              <input
                value={draft.key ?? ""}
                disabled={!!draft.id}
                onChange={(e) => update({ key: e.target.value })}
              />
            </label>
            <label>
              内容
              <textarea
                rows={4}
                value={draft.value ?? ""}
                onChange={(e) => update({ value: e.target.value })}
              />
            </label>
            <label>
              标签
              <input
                placeholder="使用英文逗号分隔"
                value={draft.tags?.join(",") ?? ""}
                onChange={(e) => update({ tags: e.target.value.split(",") })}
              />
            </label>
            <label className="!flex-row">
              <input
                type="checkbox"
                checked={!!draft.pinned}
                onChange={(e) => update({ pinned: e.target.checked })}
              />
              置顶
            </label>
            <Button
              variant="primary"
              disabled={!draft.key?.trim() || !draft.value?.trim() || busy}
              onClick={save}
            >
              保存记忆
            </Button>
          </div>
        </Modal>
      )}
      {remove && (
        <Modal title="永久删除这条记忆？" close={() => forget(null)}>
          <p>{remove.key}</p>
          <div className="actions">
            <Button onClick={() => forget(null)}>取消</Button>
            <Button
              variant="danger"
              disabled={busy}
              onClick={() =>
                act(async () => {
                  await api(
                    "memory/" + remove.id + "?workspace_id=" + enc(wid),
                    "DELETE",
                  );
                  forget(null);
                })
              }
            >
              确认删除
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}

export function WorkspacePage() {
  const { wid, workspaces, switchWorkspace } = useApp(),
    { act, busy } = useOp();
  const [modal, open] = useState(""),
    [path, set] = useState(""),
    [content, write] = useState("");
  const files = useData<string[]>("workspaces/" + enc(wid) + "/files");
  return (
    <>
      <Heading title="工作空间">
        <Button variant="primary" onClick={() => open("new")}>
          <Plus />
          新建空间
        </Button>
      </Heading>
      <section className="cards">
        {workspaces.map((w) => (
          <article
            key={w.id}
            className={"panel pad fields " + (w.id === wid ? "highlight" : "")}
          >
            <div className="row gap-3">
              <FolderOpen size={19} className="positive" />
              <h2>{w.name}</h2>
              <div className="spacer" />
              <IconButton label="重命名" onClick={() => open(w.id)}>
                <Pencil />
              </IconButton>
            </div>
            <span className="tiny">{w.id}</span>
            <Button
              disabled={wid === w.id}
              onClick={() => switchWorkspace(w.id)}
            >
              {wid === w.id ? "当前空间" : "切换到此空间"}
            </Button>
          </article>
        ))}
      </section>
      <section className="panel">
        <div className="panel-head">
          <h2>工作文件</h2>
          <Button size="sm" onClick={() => open("file")}>
            <Plus />
            新建文本文件
          </Button>
        </div>
        {files.data?.map((f) => (
          <div className="row gap-3 px-6 py-3 separated" key={f}>
            <FileText size={15} />
            {f}
            <span className="spacer" />
            <IconButton
              label="下载"
              onClick={() =>
                act(() =>
                  download(
                    "workspaces/" + enc(wid) + "/download?path=" + enc(f),
                    f.split("/").at(-1)!,
                  ),
                )
              }
            >
              <Download />
            </IconButton>
          </div>
        ))}
        {!files.data?.length && (
          <Empty error={files.error} loading={files.isLoading} />
        )}
      </section>
      {modal === "file" ? (
        <Modal title="新建文本文件" close={() => open("")}>
          <div className="fields">
            <label>
              相对路径
              <input
                placeholder="notes/report.md"
                value={path}
                onChange={(e) => set(e.target.value)}
              />
            </label>
            <label>
              文件内容
              <textarea
                rows={7}
                value={content}
                onChange={(e) => write(e.target.value)}
              />
            </label>
            <Button
              variant="primary"
              disabled={busy || !path.trim()}
              onClick={() =>
                act(async () => {
                  await api("workspaces/" + enc(wid) + "/files", "POST", {
                    path,
                    content,
                  });
                  open("");
                  set("");
                  write("");
                })
              }
            >
              保存文件
            </Button>
          </div>
        </Modal>
      ) : (
        modal && (
          <NameBox
            title={modal === "new" ? "新建工作空间" : "重命名工作空间"}
            initial={workspaces.find((w) => w.id === modal)?.name}
            close={() => open("")}
            save={async (name) => {
              if (modal === "new") {
                const ws = await api<Workspace>("workspaces", "POST", { name });
                switchWorkspace(ws.id);
              } else await api("workspaces/" + enc(modal), "PATCH", { name });
            }}
          />
        )
      )}
    </>
  );
}
export function Artifacts() {
  const { wid, newTask, notify } = useApp(),
    { act } = useOp();
  const q = useData<Artifact[]>("artifacts?workspace_id=" + enc(wid), 10000);
  const [file, select] = useState<Artifact | null>(null);
  return (
    <>
      <Heading title="产物管理">
        <span className="muted">{q.data?.length ?? 0} 个版本</span>
      </Heading>
      <section className="panel">
        {q.data
          ?.slice()
          .reverse()
          .map((a) => (
            <div key={a.id} className="pad separated">
              <div className="row gap-3 flex-wrap">
                <FileText size={19} className="positive" />
                <h2>{a.name}</h2>
                <code>v{a.version}</code>
                <span className="spacer" />
                <Button size="sm" onClick={() => go("run/" + a.run_id)}>
                  来源运行
                </Button>
                <Button size="sm" onClick={() => select(a)}>
                  写入工作空间
                </Button>
                <Button size="sm" onClick={() => newTask(undefined, a.id)}>
                  <Paperclip />
                  用于新任务
                </Button>
                <Button
                  size="sm"
                  onClick={() =>
                    act(() =>
                      download(
                        "artifacts/" +
                          a.id +
                          "/download?workspace_id=" +
                          enc(wid),
                        a.name,
                      ),
                    )
                  }
                >
                  <Download />
                  下载
                </Button>
              </div>
              <p className="tiny my-3">
                {a.media_type} · {a.size} B · {date(a.created_at)}
              </p>
              <p className="tiny">SHA-256　{a.sha256}</p>
            </div>
          ))}
        {!q.data?.length && (
          <Empty loading={q.isLoading} error={q.error}>
            当前工作空间还没有产物
          </Empty>
        )}
      </section>
      {file && (
        <NameBox
          title="写入工作空间 · 相对路径"
          initial={file.name}
          close={() => select(null)}
          save={async (path) => {
            await api(
              "artifacts/" + file.id + "/checkout?workspace_id=" + enc(wid),
              "POST",
              { path },
            );
            notify("已写入工作空间");
          }}
        />
      )}
    </>
  );
}
