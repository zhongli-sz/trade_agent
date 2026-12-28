import { useEffect, useRef, useState } from "react";
import * as Menu from "@radix-ui/react-dropdown-menu";
import { CallFiles, callCurl, fileParts, type Selection } from "./CallFiles";
import { Popup } from "./Popup";
import { Library, CapabilityPicker, capabilityNames } from "./Library";
import {
  ArrowUpRight,
  ArrowRight,
  Blocks,
  BookOpen,
  Check,
  ChevronDown,
  ChevronLeft,
  CodeXml,
  Copy,
  Ellipsis,
  FilePlus2,
  FlaskConical,
  FolderOpen,
  Link2,
  Monitor,
  Pencil,
  Play,
  Plug,
  Plus,
  RotateCcw,
  Search,
  Trash2,
  UsersRound,
  X,
} from "lucide-react";
import {
  blank,
  dirty,
  sameProfile,
  root,
  localDrafts,
  type Assignment,
  type Delivery,
  type Catalog,
  systemNames,
  templates,
  valuesOf,
  type Employee,
  type Profile,
  type Field,
} from "./model";
import { api, demo, useData, date } from "../api";
import { Portrait } from "./Portrait";
import { PromptEditor, PromptInputs, ScoreResult } from "./PromptEditor";
import { asPrompt, promptTemplates } from "./model";
import "./studio.css";
import jevTemplate from "./jev.json";
import { Knowledge } from "./Knowledge";

const go = (path: string) => {
  location.hash = path;
};
const detail = (id: string, trial = false) =>
  go("people/" + id + (trial ? "/trial" : ""));
const nameOf = (e: Employee) => e.draft.name.trim() || "未命名数字员工";
function Status({ e }: { e: Employee }) {
  return (
    <span
      className={
        "s-status " + (!e.release ? "draft" : dirty(e) ? "pending" : "")
      }
    >
      {!e.release ? "草稿" : dirty(e) ? "有修改" : "已发布"}
    </span>
  );
}
export function Studio({ route }: { route: string }) {
  const [page, id, mode] = route.split("/");
  const catalog = useData<Catalog>(root + "/catalog");
  const [people, update] = useState<Employee[]>([]);
  const [loading, load] = useState(true);
  const [error, fail] = useState("");
  const [legacy] = useState(localDrafts);
  useEffect(() => {
    const c = new AbortController();
    api<Employee[]>(root, "GET", undefined, c.signal)
      .then(update)
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message);
      })
      .finally(() => {
        if (!c.signal.aborted) load(false);
      });
    return () => c.abort();
  }, []);
  const [creating, create] = useState(false);
  const [deleting, requestDelete] = useState<Employee | null>(null);
  const languageModel =
    catalog.data?.default_model ??
    Object.keys(catalog.data?.models ?? {}).find(
      (key) => key !== "rules" && key !== "jev",
    );
  const person = people.find((p) => p.id === id);
  useEffect(() => {
    document.title = "QTrade · 数字员工工作台";
    return () => {
      document.title = "QTrade · Agent Console";
    };
  }, []);
  useEffect(() => {
    window.scrollTo(0, 0);
    create(false);
    requestDelete(null);
  }, [route]);
  async function add(profile: Profile) {
    try {
      const e = await api<Employee>(root, "POST", profile);
      update((old) => [e, ...old]);
      create(false);
      detail(e.id);
    } catch (err) {
      create(false);
      fail((err as Error).message);
    }
  }
  function save(emp: Employee) {
    update((old) => old.map((p) => (p.id === emp.id ? emp : p)));
  }
  if (loading || catalog.isLoading)
    return <div className="studio s-empty">正在读取数字员工…</div>;
  if (!catalog.data)
    return (
      <div className="studio s-empty">
        {catalog.error?.message || "无法加载岗位能力"}
        <button className="s-btn" onClick={() => location.reload()}>
          重新连接
        </button>
      </div>
    );
  return (
    <div className="studio staff-shell">
      <div className="s-bar">
        <div className="s-wrap">
          <a className="s-brand" href="#people">
            <svg width="32" height="32" viewBox="0 0 36 36" fill="none">
              <rect width="36" height="36" rx="11" fill="#345bde" />
              <path d="m7 14 11-6 11 6-11 6Z" fill="white" />
              <path d="m7 18 11 6 11-6v5l-11 6-11-6Z" fill="#b9d8ff" />
            </svg>
            QTrade
          </a>
          <div className="s-nav" role="navigation" aria-label="工作台">
            {(
              [
                ["people", "数字员工", UsersRound],
                ["knowledge", "知识库", BookOpen],
                ["library", "能力库", Blocks],
                ["connections", "系统接入", Plug],
              ] as const
            ).map(([key, title, Icon]) => (
              <a
                key={String(key)}
                href={"#" + key}
                className={page === key ? "chosen" : ""}
              >
                <Icon size={17} />
                {String(title)}
              </a>
            ))}
          </div>
          <div className="s-grow" />
          <span className="s-note">
            <Monitor /> {demo ? "本地运行时" : "服务已连接"}
          </span>
          {!demo && (
            <button
              className="s-accent"
              onClick={() => window.dispatchEvent(new Event("signout"))}
            >
              断开连接
            </button>
          )}
          <a href="#overview" className="s-link">
            开发控制台
            <ArrowUpRight />
          </a>
        </div>
      </div>
      <div className="s-wrap s-page">
        {error && (
          <p role="alert" className="s-error">
            {error}
          </p>
        )}
        {page === "knowledge" ? (
          <Knowledge id={id} version={mode} people={people} />
        ) : page === "library" ? (
          <Library
            catalog={catalog.data}
            people={people}
            model={languageModel}
            onSaved={(employee) => {
              update((old) => [
                employee,
                ...old.filter((p) => p.id !== employee.id),
              ]);
              detail(employee.id);
            }}
          />
        ) : page === "connections" ? (
          <Connections key={id} people={people} id={id} save={save} />
        ) : person ? (
          <Editor
            key={route}
            catalog={catalog.data}
            e={person}
            save={save}
            requestDelete={requestDelete}
            testing={mode === "trial"}
          />
        ) : (
          <Directory
            people={people}
            create={() => create(true)}
            duplicate={(e) =>
              add({
                ...e.draft,
                name: Array.from(nameOf(e)).slice(0, 98).join("") + "副本",
              })
            }
            requestDelete={requestDelete}
          />
        )}
      </div>
      {deleting && (
        <DeleteEmployee
          e={deleting}
          close={() => requestDelete(null)}
          removed={() => {
            update((old) => old.filter((p) => p.id !== deleting.id));
            requestDelete(null);
            if (deleting.id === id) go("people");
          }}
        />
      )}
      {creating && (
        <Popup title="创建数字员工" close={() => create(false)}>
          <p className="s-sub">选择一个起点，岗位信息和交付内容均可修改。</p>
          {legacy.length > 0 && (
            <details>
              <summary>从此浏览器的原型导入草稿（{legacy.length}）</summary>
              <p>选中后将上传该岗位配置，不导入旧发布状态和调用方。</p>
              {legacy.map((p, i) => (
                <button className="s-btn" key={i} onClick={() => add(p)}>
                  导入 {p.name || "未命名岗位"}
                </button>
              ))}
            </details>
          )}
          <div className="s-picker">
            <button
              onClick={() =>
                add(
                  languageModel
                    ? {
                        ...blank(),
                        model: languageModel,
                        boundaries: "仅根据输入完成岗位职责，不执行外部操作。",
                        outputs: [
                          {
                            name: "处理结果",
                            value: "按岗位 Prompt 生成处理结果",
                          },
                        ],
                      }
                    : blank(),
                )
              }
            >
              <FilePlus2 size={32} />
              <span>
                <b>从空白开始</b>
                <small>自由定义岗位和职责</small>
              </span>
            </button>
            {catalog.data?.models.jev && (
              <button onClick={() => add(jevTemplate)}>
                <Blocks size={32} />
                <span>
                  <b>工单分流</b>
                  <small>Tiny-Jev · 本地分类</small>
                </span>
              </button>
            )}
            {(languageModel ? promptTemplates(languageModel) : templates).map(
              (t) => (
                <button
                  key={t.name}
                  onClick={() =>
                    add({
                      ...t,
                      name: t.name + "副本",
                    })
                  }
                >
                  <Portrait index={t.portrait} size={42} />
                  <span>
                    <b>{t.name}</b>
                    <small>{t.department}</small>
                  </span>
                </button>
              ),
            )}
          </div>
        </Popup>
      )}
    </div>
  );
}
function DeleteEmployee({
  e,
  close,
  removed,
}: {
  e: Employee;
  close: () => void;
  removed: () => void;
}) {
  const [busy, lock] = useState(false);
  const [error, fail] = useState("");
  const live = e.release;
  async function confirm() {
    lock(true);
    fail("");
    const params = new URLSearchParams({ revision: String(e.revision) });
    if (live) {
      params.set("version", String(live.version));
      live.systems.forEach((system) => params.append("system", system));
    }
    try {
      await api(root + "/" + e.id + "?" + params, "DELETE");
      removed();
    } catch (err) {
      fail((err as Error).message);
      lock(false);
    }
  }
  return (
    <Popup
      title={live ? "删除数字员工" : "删除草稿"}
      close={() => !busy && close()}
    >
      <div className="s-sub s-delete">
        <p>
          确认删除「<b>{nameOf(e)}</b>」{live ? "及其已发布版本" : "的草稿"}吗？
        </p>
        {live && (
          <p className="s-warning">
            已发布的「{live.profile.name}」v{live.version} 将停止接收新调用。
            {live.systems.length > 0 &&
              "以下系统的调用密钥将立即失效：" + live.systems.join("、") + "。"}
          </p>
        )}
        <p>删除后无法恢复，历史运行记录会保留。</p>
        {error && (
          <p className="s-error" role="alert">
            {error}
          </p>
        )}
      </div>
      <div className="s-end">
        <button className="s-btn" disabled={busy} onClick={close}>
          取消
        </button>
        <button className="s-btn danger" disabled={busy} onClick={confirm}>
          {busy ? "删除中…" : "确认删除"}
        </button>
      </div>
    </Popup>
  );
}
function Directory({
  people,
  create,
  duplicate,
  requestDelete,
}: {
  people: Employee[];
  create: () => void;
  duplicate: (e: Employee) => void;
  requestDelete: (e: Employee) => void;
}) {
  const [query, search] = useState(""),
    [dept, choose] = useState(""),
    [tab, select] = useState(0);
  const departments = Array.from(
    new Set(people.map((p) => p.draft.department.trim()).filter(Boolean)),
  );
  const matches = people.filter(
    (e) =>
      (!dept || e.draft.department.trim() === dept) &&
      [
        nameOf(e),
        e.draft.department,
        e.draft.duties,
        ...topics(e.draft).map((a) => a.name),
        ...capabilityNames(e.draft),
      ]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const groups = [
    matches,
    matches.filter((e) => e.release),
    matches.filter((e) => !e.release),
  ];
  return (
    <>
      <div className="s-heading">
        <div>
          <h1>数字员工</h1>
          <p>定义岗位职责与能力，发布后供业务系统调用。</p>
        </div>
        <button className="s-btn blue" onClick={create}>
          <Plus />
          创建数字员工
        </button>
      </div>
      <div className="s-filters">
        <div className="s-tabs">
          {["全部", "已发布", "草稿"].map((label, i) => (
            <button
              key={label}
              aria-pressed={i === tab}
              onClick={() => select(i)}
            >
              {label}
              <span>{groups[i].length}</span>
            </button>
          ))}
        </div>
        <div className="s-grow" />
        <label className="s-search">
          <Search />
          <input
            value={query}
            placeholder="搜索名称、职责或能力"
            onChange={(e) => search(e.target.value)}
          />
        </label>
        <label className="s-select">
          <select
            value={dept}
            aria-label="按部门筛选"
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">全部部门</option>
            {departments.map((d) => (
              <option key={d}>{d}</option>
            ))}
          </select>
          <ChevronDown />
        </label>
      </div>
      {groups[tab].length ? (
        <div className="s-grid">
          {groups[tab].map((e) => (
            <article key={e.id} className="s-card">
              <Menu.Root modal={false}>
                <Menu.Trigger
                  className="s-icon s-more"
                  aria-label={"更多操作 · " + nameOf(e)}
                >
                  <Ellipsis />
                </Menu.Trigger>
                <Menu.Portal>
                  <Menu.Content
                    className="studio s-actions"
                    align="end"
                    sideOffset={5}
                    collisionPadding={8}
                  >
                    <Menu.Item onSelect={() => detail(e.id)}>
                      <Pencil />
                      编辑
                    </Menu.Item>
                    <Menu.Item onSelect={() => duplicate(e)}>
                      <Copy />
                      复制
                    </Menu.Item>
                    <Menu.Separator />
                    <Menu.Item
                      className="s-red"
                      onSelect={() => requestDelete(e)}
                    >
                      <Trash2 />
                      删除
                    </Menu.Item>
                  </Menu.Content>
                </Menu.Portal>
              </Menu.Root>
              <button
                className="s-body"
                onClick={() => detail(e.id)}
                aria-label={"配置" + nameOf(e)}
              >
                <div className="s-ident">
                  <Portrait index={e.draft.portrait} />
                  <div className="s-grow">
                    <h2>{nameOf(e)}</h2>
                    <small>
                      {e.draft.department || "未设置部门"}
                      {e.release ? " · v" + e.release.version : ""}
                    </small>
                  </div>
                  <Status e={e} />
                </div>
                <p>{e.draft.duties || "尚未填写岗位职责，点击继续配置。"}</p>
                <div className="s-tags">
                  {capabilityNames(e.draft)
                    .slice(0, 3)
                    .map((k) => (
                      <span key={k}>{k}</span>
                    ))}
                  {!capabilityNames(e.draft).length && (
                    <small>
                      {e.draft.model === "rules"
                        ? "规则与模板"
                        : e.draft.model === "codex"
                          ? "Codex CLI"
                          : e.draft.model === "ollama"
                            ? "Ollama"
                            : e.draft.model}
                    </small>
                  )}
                  {capabilityNames(e.draft).length > 3 && (
                    <small>+{capabilityNames(e.draft).length - 3}</small>
                  )}
                </div>
              </button>
              <div className="s-foot">
                {e.release ? (
                  <a href={"#connections/" + e.id}>
                    <Link2 />
                    {e.release.systems[0] || "配置接入"}
                    {e.release.systems.length > 1
                      ? " +" + (e.release.systems.length - 1)
                      : ""}
                  </a>
                ) : (
                  <small>
                    <Link2 />
                    未接入
                  </small>
                )}
                <div className="s-grow" />
                <button onClick={() => detail(e.id, true)}>
                  <Play />
                  试运行
                </button>
                <i />
                <button className="s-accent" onClick={() => detail(e.id)}>
                  配置
                  <ArrowRight />
                </button>
              </div>
            </article>
          ))}
          {!tab && !query && !dept && (
            <button className="s-new" onClick={create}>
              <span>
                <Plus size={24} />
              </span>
              <b>新建岗位</b>
              <small>从空白或岗位模板开始</small>
            </button>
          )}
        </div>
      ) : (
        <div className="s-empty">
          <FolderOpen />
          <h2>没有匹配的数字员工</h2>
          <button
            className="s-btn"
            onClick={() => {
              search("");
              choose("");
              select(0);
            }}
          >
            查看全部
          </button>
        </div>
      )}
    </>
  );
}
type Save = (e: Employee) => void;
function Editor({
  catalog,
  e,
  save,
  requestDelete,
  testing,
}: {
  catalog: Catalog;
  e: Employee;
  save: Save;
  requestDelete: (e: Employee) => void;
  testing: boolean;
}) {
  const { rule_tools: skills, models } = catalog;
  const autoRun = useRef(testing);
  const [p, setDraft] = useState(e.draft);
  const [tab, choose] = useState(0),
    [modal, ask] = useState(""),
    [error, fail] = useState("");
  const [busy, lock] = useState(false);
  const [saving, mark] = useState(false);
  const simple = p.model !== "rules" && !p.skills.length;
  const availableModel =
    catalog.default_model ??
    Object.keys(models).find((k) => k !== "rules" && k !== "jev");
  const current = useRef(e);
  const queue = useRef(Promise.resolve(e));
  const latest = useRef(p);
  const timer = useRef<number | undefined>(undefined);
  const pending = !sameProfile(e.draft, p);
  const path = root + "/" + e.id;
  function flush() {
    clearTimeout(timer.current);
    const draft = latest.current;
    mark(true);
    const job = queue.current
      .catch(() => current.current)
      .then(async (previous) => {
        if (sameProfile(previous.draft, draft)) return previous;
        const updated = await api<Employee>(path + "/draft", "PUT", {
          revision: previous.revision,
          draft,
        });
        current.current = updated;
        save(updated);
        return updated;
      });
    queue.current = job;
    job
      .catch((err) => fail(err.message))
      .finally(() => {
        if (queue.current === job) mark(false);
      });
    return job;
  }
  useEffect(
    () => () => {
      if (timer.current !== undefined) clearTimeout(timer.current);
      if (latest.current !== current.current.draft) void flush();
    },
    [],
  );
  const change = (patch: Partial<Profile>) =>
    replaceDraft({ ...latest.current, ...patch });
  function replaceDraft(next: Profile) {
    autoRun.current = false;
    latest.current = next;
    setDraft(next);
    fail("");
    clearTimeout(timer.current);
    timer.current = window.setTimeout(flush, 400);
  }
  function publish() {
    if (
      ![p.name, p.department, p.duties, p.boundaries].every((v) => v.trim())
    ) {
      fail("请在岗位定义中填写名称、部门、职责和职责边界");
      return;
    }
    ask("发布数字员工");
  }
  async function confirm() {
    const action = modal;
    ask("");
    lock(true);
    fail("");
    try {
      if (action === "撤销修改" && e.release) replaceDraft(e.release.profile);
      const { revision } = await flush();
      if (action === "发布数字员工") {
        const saved = await api<Employee>(path + "/publish", "POST", {
          revision,
        });
        current.current = saved;
        save(saved);
        go("connections/" + e.id);
      }
    } catch (err) {
      fail((err as Error).message);
    } finally {
      lock(false);
    }
  }
  async function debug(input: Record<string, string>) {
    const { revision } = await flush();
    return api<Delivery>(path + "/debug", "POST", { revision, input });
  }
  const version = (e.release?.version ?? 0) + 1;
  function updateAssignment(index: number, patch: Partial<Assignment>) {
    change({
      assignments: p.assignments?.map((a, i) =>
        i === index ? { ...a, ...patch } : a,
      ),
    });
  }
  function addAssignment() {
    const scoring = p.kind === "scorecard";
    const assignment: Assignment = {
      name: "新事项",
      inputs: [
        ...(scoring ? [] : p.inputs.filter((f) => f.widget === "id")),
        { name: "请求内容", value: "示例内容" },
      ],
    };
    if (scoring)
      assignment.outputs = [
        { name: "处理结果", value: "按本次事项的要求生成处理结果" },
      ];
    change({
      ...(scoring && p.criteria === undefined
        ? {
            criteria: p.duties,
            duties:
              "根据办理事项和提供的材料完成对应工作，信息不足时请人工核实。",
          }
        : {}),
      topic: p.topic || (scoring ? "材料评估" : "默认事项"),
      assignments: [...(p.assignments || []), assignment],
    });
  }
  function toggleSkill(k: string) {
    if (p.skills.includes(k)) {
      change({
        skills: p.skills.filter((s) => s !== k),
        outputs: p.outputs.filter(
          (f) => f.name !== k || f.value !== "{{" + k + "}}",
        ),
      });
      return;
    }
    const extra = skills[k].requires
      .filter((n) => !p.inputs.some((f) => f.name === n))
      .map((name) => ({
        name,
        value:
          templates.flatMap((t) => t.inputs).find((f) => f.name === name)
            ?.value || "",
      }));
    change({
      skills: [...p.skills, k],
      inputs: [...p.inputs, ...extra],
      outputs: p.outputs.some((f) => f.value.includes("{{" + k + "}}"))
        ? p.outputs
        : [...p.outputs, { name: k, value: "{{" + k + "}}" }],
    });
  }
  const draftActions = (
    <>
      <button
        className="s-red"
        disabled={busy || saving}
        onClick={() =>
          void flush()
            .then(requestDelete)
            .catch(() => {})
        }
      >
        <Trash2 />
        {e.release ? "删除数字员工" : "删除草稿"}
      </button>
      {e.release && dirty({ ...e, draft: p }) && (
        <button onClick={() => ask("撤销修改")}>
          <RotateCcw />
          撤销修改
        </button>
      )}
    </>
  );
  return (
    <>
      <a href="#people" className="s-back">
        <ChevronLeft />
        数字员工
      </a>
      <div className="s-heading editor-heading">
        <div className="s-ident">
          <Portrait index={p.portrait} size={48} />
          <h1>{p.name || "未命名数字员工"}</h1>
          <Status e={{ ...e, draft: p }} />
        </div>
        <div className="s-inline">
          <button
            className="s-accent"
            disabled={saving || !pending}
            onClick={() => void flush()}
          >
            {saving
              ? "保存中…"
              : pending
                ? "保存草稿"
                : "已保存 · r" + e.revision}
          </button>
          {e.release && (
            <button
              className="s-btn"
              disabled={busy}
              onClick={() =>
                void flush()
                  .then(() => go("connections/" + e.id))
                  .catch(() => {})
              }
            >
              <Plug />
              接入 v{e.release.version}
            </button>
          )}
          <button
            className="s-btn blue"
            disabled={busy || !dirty({ ...e, draft: p })}
            onClick={publish}
          >
            发布 v{version}
            <ArrowUpRight />
          </button>
        </div>
      </div>
      {error && (
        <p role="alert" className="s-error">
          {error}
        </p>
      )}
      <div className="s-split">
        <div className="s-box s-stack">
          {simple ? (
            <>
              <PromptEditor p={p} models={models} change={change} />
              <CapabilityPicker profile={p} catalog={catalog} change={change} />
              <details className="s-advanced">
                <summary>高级 · 输入与交付</summary>
                <div className="s-stack">
                  <label>
                    默认事项
                    <input
                      value={p.topic || ""}
                      placeholder="可选，命名后按同名章节检索"
                      onChange={(ev) => change({ topic: ev.target.value })}
                    />
                  </label>
                  <small>
                    各事项共用岗位职责和边界，可分别设置输入和交付。绑定知识库时，事项名称应与章节标题或
                    OKF 别名一致。
                  </small>
                  <FieldEditor
                    rows={p.inputs}
                    set={(inputs) => change({ inputs })}
                    label="输入"
                  />
                  {p.kind === "scorecard" ? (
                    <small>
                      默认事项使用评分报告。保留一个编号字段。其余字段依次提供评估标准、待评材料和补充资料。报告返回编号、建议、分数、门槛、硬性条件、软匹配明细、依据和建议追问。
                    </small>
                  ) : (
                    <FieldEditor
                      rows={p.outputs}
                      set={(outputs) => change({ outputs })}
                      label="交付"
                      decision={p.model === "jev"}
                    />
                  )}
                  {p.assignments?.map((a, i) => (
                    <details className="s-advanced" key={i}>
                      <summary>{a.name || "新事项"}</summary>
                      <div className="s-stack">
                        <label>
                          事项名称
                          <input
                            value={a.name}
                            onChange={(ev) =>
                              updateAssignment(i, { name: ev.target.value })
                            }
                          />
                        </label>
                        <FieldEditor
                          rows={a.inputs}
                          label="输入"
                          set={(inputs) => updateAssignment(i, { inputs })}
                        />
                        {p.kind !== "scorecard" && (
                          <button
                            className="s-accent"
                            onClick={() =>
                              updateAssignment(i, {
                                outputs: a.outputs ? undefined : p.outputs,
                              })
                            }
                          >
                            {a.outputs
                              ? "改用默认交付字段"
                              : "单独设置交付字段"}
                          </button>
                        )}
                        {a.outputs && (
                          <FieldEditor
                            rows={a.outputs}
                            label="交付"
                            decision={p.model === "jev"}
                            set={(outputs) => updateAssignment(i, { outputs })}
                          />
                        )}
                        <button
                          className="s-red"
                          onClick={() =>
                            change({
                              assignments: p.assignments?.filter(
                                (_, j) => i !== j,
                              ),
                            })
                          }
                        >
                          移除事项
                        </button>
                      </div>
                    </details>
                  ))}
                  <button className="s-btn" onClick={addAssignment}>
                    <Plus />
                    添加事项
                  </button>
                  <label>
                    职责边界
                    <textarea
                      value={p.boundaries}
                      onChange={(ev) => change({ boundaries: ev.target.value })}
                    />
                  </label>
                </div>
              </details>
              <div className="s-end">{draftActions}</div>
            </>
          ) : (
            <>
              {availableModel && (
                <button
                  className="s-btn"
                  onClick={() => change(asPrompt(p, availableModel))}
                >
                  转为 Prompt 草稿 · 保留已发布版本
                </button>
              )}
              <div className="s-tabs">
                {["岗位定义", "岗位能力", "输入与交付"].map((s, i) => (
                  <button
                    key={s}
                    aria-pressed={i === tab}
                    onClick={() => choose(i)}
                  >
                    {s}
                  </button>
                ))}
              </div>
              {tab === 0 && (
                <>
                  <div className="s-stack">
                    <b>员工形象</b>
                    <div className="s-portraits">
                      {[0, 1, 2, 3, 4, 5].map((i) => (
                        <button
                          key={i}
                          aria-label={"形象 " + (i + 1)}
                          aria-pressed={p.portrait === i}
                          onClick={() => change({ portrait: i })}
                        >
                          <Portrait index={i} size={43} />
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="s-pair">
                    <label>
                      员工名称
                      <input
                        maxLength={32}
                        value={p.name}
                        placeholder="例如：差旅报销专员"
                        onChange={(ev) => change({ name: ev.target.value })}
                      />
                    </label>
                    <label>
                      所属部门
                      <input
                        maxLength={25}
                        value={p.department}
                        placeholder="例如：财务部"
                        onChange={(ev) =>
                          change({ department: ev.target.value })
                        }
                      />
                    </label>
                  </div>
                  <label>
                    执行方式
                    <select
                      aria-label="执行方式"
                      value={p.model}
                      onChange={(ev) => change({ model: ev.target.value })}
                    >
                      {!models[p.model] && (
                        <option value={p.model} disabled>
                          {p.model} · 暂不可用
                        </option>
                      )}
                      {Object.entries(models).map(([key, value]) => (
                        <option key={key} value={key}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </label>
                  <small>
                    {p.model === "rules"
                      ? "按选中的工具和交付模板计算，职责说明不参与推理。" +
                        (Object.keys(models).length === 1
                          ? " 如需模型生成，请在服务端配置模型。"
                          : "")
                      : "模型根据岗位职责、边界、请求及工具结果生成交付字段。调试与正式调用都会使用模型额度。"}
                  </small>
                  <label>
                    岗位职责
                    <textarea
                      rows={4}
                      placeholder="收到哪些业务请求？需要完成什么工作，向谁交付？"
                      value={p.duties}
                      onChange={(ev) => change({ duties: ev.target.value })}
                    />
                  </label>
                  <label>
                    职责边界
                    <textarea
                      rows={3}
                      placeholder="哪些事项交由业务系统或人工决定？"
                      value={p.boundaries}
                      onChange={(ev) => change({ boundaries: ev.target.value })}
                    />
                  </label>
                  <div className="s-end">
                    {draftActions}
                    <div className="s-grow" />
                    <button className="s-btn" onClick={() => choose(1)}>
                      配置能力
                      <ArrowRight />
                    </button>
                  </div>
                </>
              )}
              {tab === 1 && (
                <>
                  <small>
                    勾选能力会补充所需的输入与交付字段。取消后请检查交付模板的引用。
                  </small>
                  <div className="s-skills">
                    {Object.entries(skills).map(([k, s]) => (
                      <button
                        key={k}
                        aria-pressed={p.skills.includes(k)}
                        onClick={() => toggleSkill(k)}
                      >
                        <div className="s-between">
                          <b>{k}</b>
                          {p.skills.includes(k) ? <Check /> : <Plus />}
                        </div>
                        <small>{s.description}</small>
                      </button>
                    ))}
                  </div>
                  <button className="s-btn" onClick={() => choose(2)}>
                    配置输入与交付
                    <ArrowRight />
                  </button>
                </>
              )}
              {tab === 2 && (
                <>
                  <FieldEditor
                    rows={p.inputs}
                    set={(inputs) => change({ inputs })}
                    label="输入"
                  />
                  <small>
                    {p.model === "rules"
                      ? "交付模板支持引用输入字段和已启用的能力，例如 "
                      : "为每个交付字段填写生成要求。可引用输入字段和工具结果，例如 "}
                    {"{{" +
                      (p.skills[0] || p.inputs[0]?.name || "字段名") +
                      "}}"}
                    。可用变量如下。
                  </small>
                  <div className="s-tags">
                    {[...p.inputs.map((f) => f.name), ...p.skills].map(
                      (k, i) => (
                        <span key={i}>{k}</span>
                      ),
                    )}
                  </div>
                  <FieldEditor
                    rows={p.outputs}
                    set={(outputs) => change({ outputs })}
                    label="交付"
                    decision={p.model === "jev"}
                  />
                </>
              )}
            </>
          )}
        </div>
        <TestPanel
          key={JSON.stringify([p.topic, p.inputs, p.assignments])}
          profile={p}
          debug={debug}
          testing={autoRun.current}
        />
      </div>
      <Calls id={e.id} />
      {modal && (
        <Popup title={modal} close={() => ask("")}>
          <p className="s-sub">
            {modal === "发布数字员工"
              ? "将「" +
                nameOf(e) +
                "」的当前配置保存为 v" +
                version +
                "，供授权系统调用。现有密钥继续有效，后续请求将使用新版本。"
              : "放弃当前草稿，恢复到最近一次发布的版本。"}
          </p>
          <div className="s-end">
            <button className="s-btn" onClick={() => ask("")}>
              取消
            </button>
            <button className="s-btn blue" onClick={confirm}>
              {modal === "发布数字员工" ? "确认发布" : "确认"}
            </button>
          </div>
        </Popup>
      )}
    </>
  );
}
function FieldEditor({
  rows,
  set,
  label,
  decision,
}: {
  decision?: boolean;
  rows: Field[];
  set: (r: Field[]) => void;
  label: string;
}) {
  return (
    <div className="s-stack">
      <div className="s-between">
        <b>{label}字段</b>
        <button
          className="s-accent"
          onClick={() => set([...rows, { name: "", value: "" }])}
        >
          <Plus />
          添加{label}
        </button>
      </div>
      {rows.map((f, i) => (
        <div
          key={i}
          className={label === "输入" ? "s-field s-field-widget" : "s-field"}
        >
          <input
            aria-label={label + "字段名 " + (i + 1)}
            placeholder="字段名"
            value={f.name}
            onChange={(e) =>
              set(
                rows.map((it, j) =>
                  i === j ? { ...it, name: e.target.value } : it,
                ),
              )
            }
          />
          <input
            aria-label={label + "内容 " + (i + 1)}
            placeholder={label === "输入" ? "示例值" : "交付模板"}
            value={f.value}
            onChange={(e) =>
              set(
                rows.map((it, j) =>
                  i === j ? { ...it, value: e.target.value } : it,
                ),
              )
            }
          />
          {label === "输入" && (
            <select
              className="s-widget"
              aria-label={"输入形式 " + (i + 1)}
              value={f.widget || "text"}
              onChange={(e) =>
                set(
                  rows.map((field, j) =>
                    j === i ? { ...field, widget: e.target.value } : field,
                  ),
                )
              }
            >
              <option value="text">短文本</option>
              <option value="multiline">长文本</option>
              <option value="document">文件或正文</option>
              <option value="invoice">发票明细</option>
              <option value="invoice_total">发票合计</option>
              <option value="id">编号</option>
            </select>
          )}
          <button
            className="s-icon"
            aria-label={"移除" + label + " " + (i + 1)}
            onClick={() => set(rows.filter((_, j) => i !== j))}
          >
            <X />
          </button>
          {decision && !/^\s*{{[^{}]+}}\s*$/.test(f.value) && (
            <label style={{ gridColumn: "1 / -1" }}>
              判断选项（每行一个）
              <textarea
                rows={3}
                value={f.choices?.join("\n") ?? ""}
                onChange={(e) =>
                  set(
                    rows.map((it, j) =>
                      i === j
                        ? { ...it, choices: e.target.value.split("\n") }
                        : it,
                    ),
                  )
                }
              />
            </label>
          )}
        </div>
      ))}
    </div>
  );
}
function topics(p: Profile): Assignment[] {
  return [{ name: p.topic || "", inputs: p.inputs }, ...(p.assignments || [])];
}
function payload(name: string, rows: Field[]) {
  return name ? { 事项: name, ...valuesOf(rows) } : valuesOf(rows);
}
function TestPanel({
  profile: p,
  testing,
  debug,
}: {
  profile: Profile;
  testing: boolean;
  debug: (input: Record<string, string>) => Promise<Delivery>;
}) {
  const [rows, set] = useState(p.inputs);
  const [selected, pick] = useState(0);
  const choices = topics(p);
  const active = choices[selected];
  function resetTopic(index: number) {
    setPending(false);
    pick(index);
    set(choices[index].inputs);
    reload((n) => n + 1);
    submit("");
    fail("");
    show(null);
  }
  const scorecard = selected === 0 && p.kind === "scorecard";
  const [reset, reload] = useState(0);
  const [pending, setPending] = useState(false);
  const [busy, lock] = useState(false);
  const [answer, show] = useState<Delivery | null>(null);
  const [error, fail] = useState("");
  const [run, submit] = useState("");
  const output = run === JSON.stringify(p) ? answer?.result : null;
  async function execute() {
    if (busy) return;
    submit(JSON.stringify(p));
    show(null);
    fail("");
    lock(true);
    try {
      const data = await debug(payload(active.name, rows));
      show(data);
      fail(data.error ?? "");
    } catch (err) {
      fail((err as Error).message);
    } finally {
      lock(false);
    }
  }
  const initial = useRef(testing);
  useEffect(() => {
    if (initial.current && p.model === "rules") {
      initial.current = false;
      void execute();
    }
  }, []);
  useEffect(() => {
    if (answer || error)
      requestAnimationFrame(() =>
        document
          .querySelector(".s-test .s-result, .s-test .s-error")
          ?.scrollIntoView({ block: "nearest" }),
      );
  }, [answer, error]);
  return (
    <div
      className="s-box s-stack s-test"
      ref={(node) => {
        if (
          node &&
          testing &&
          window.innerWidth < 850 &&
          location.hash.endsWith("/trial") &&
          !node.dataset.seen
        ) {
          node.dataset.seen = "1";
          requestAnimationFrame(() => node.scrollIntoView());
        }
      }}
    >
      <div className="s-between">
        <h2 className="s-inline">
          <FlaskConical size={19} className="s-accent" />
          试运行
        </h2>
        <button
          className="s-accent"
          onClick={() => {
            resetTopic(selected);
          }}
        >
          <RotateCcw />
          重置样例
        </button>
      </div>
      <p className="s-hint">
        {p.model === "rules"
          ? "调试当前草稿，输入和结果将保存在服务端。"
          : "用当前 Prompt 试运行。输入会提交给所选模型并保存运行记录，请使用脱敏资料。"}
      </p>
      {p.topic && (
        <>
          <b>办理事项</b>
          <div className="kb-topics">
            {choices.map((a, i) => (
              <button
                key={i}
                disabled={busy}
                aria-pressed={i === selected}
                className={i === selected ? "chosen" : ""}
                onClick={() => resetTopic(i)}
              >
                {a.name || "未命名事项"}
              </button>
            ))}
          </div>
        </>
      )}
      <div className="s-test-fields">
        <PromptInputs
          key={reset}
          fields={rows}
          setPending={setPending}
          set={set}
          busy={busy}
          clear={() => {
            submit("");
            show(null);
            fail("");
          }}
        />
      </div>
      <button
        className="s-btn blue"
        disabled={busy || pending || rows.some((r) => !r.value.trim())}
        onClick={execute}
      >
        <Play />
        {busy ? "执行中…" : p.model === "rules" ? "运行样例" : "运行 Prompt"}
      </button>
      {error && (
        <p role="alert" className="s-error">
          {error}
        </p>
      )}
      {answer && run === JSON.stringify(p) && (
        <a className="s-accent" href={"#run/" + answer.run_id}>
          查看执行树 · {answer.run_id.slice(0, 8)}
          <ArrowUpRight />
        </a>
      )}
      {output && answer?.knowledge_chars && (
        <small title={answer.knowledge_path}>
          {answer.knowledge_mode && answer.knowledge_mode.toUpperCase() + " · "}
          本次检索到 {answer.citations?.length} 个片段，正文共{" "}
          {answer.knowledge_chars.toLocaleString("zh-CN")} 个字符
        </small>
      )}
      {output &&
        answer?.citations?.map((c, i) => (
          <a
            key={i}
            className="s-accent"
            href={"#knowledge/" + c.id + "/" + c.version}
          >
            <BookOpen size={16} />
            依据 · {c.title} v{c.version} ／ {c.section} ↗
          </a>
        ))}
      {output && scorecard && <ScoreResult data={output} />}
      {output && !scorecard && (
        <div role="status" className="s-result">
          <b className="s-inline">
            <Check size={17} />
            交付结果
          </b>
          {Object.entries(output).map(([key, val]) => (
            <div key={key}>
              <small>
                {(active.outputs ?? p.outputs).find((o) => o.name === key)
                  ?.display || key}
              </small>
              <p>{val}</p>
            </div>
          ))}
          {answer?.facts && (
            <div>
              <small>计算明细</small>
              <p>
                {Object.entries(answer.facts)
                  .map(([name, value]) => name + " " + value)
                  .join("　·　")}
              </p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
function Connections({
  people,
  id,
  save,
}: {
  people: Employee[];
  id: string;
  save: Save;
}) {
  const released = people.filter((e) => e.release);
  const e = released.find((p) => p.id === id) ?? released[0];
  if (!e?.release)
    return (
      <div className="s-empty">
        请先发布数字员工
        <a className="s-btn" href="#people">
          返回目录
        </a>
      </div>
    );
  return (
    <>
      <div className="s-heading">
        <div>
          <h1>系统接入</h1>
          <p>为业务系统签发独立密钥，验证已发布版本的输入和返回结果。</p>
        </div>
      </div>
      <div className="s-split connect">
        <div className="s-box s-stack">
          <h2>已发布的数字员工</h2>
          {released.map((person) => (
            <a
              key={person.id}
              href={"#connections/" + person.id}
              className={
                "s-ident s-choice " + (person.id === e.id ? "chosen" : "")
              }
            >
              <Portrait index={person.release!.profile.portrait} size={40} />
              <div className="s-grow">
                <b>{person.release!.profile.name}</b>
                <small>
                  v{person.release!.version} · {person.release!.systems.length}{" "}
                  个业务系统
                </small>
              </div>
              <ArrowRight size={16} />
            </a>
          ))}
        </div>
        <Integration key={e.id + ":" + e.release!.version} e={e} save={save} />
      </div>
      <Calls id={e.id} />
    </>
  );
}
const json = (data: unknown) => JSON.stringify(data, null, 2);
function Integration({ e, save }: { e: Employee; save: Save }) {
  const { profile: p, systems, version } = e.release!;
  const choices = topics(p);
  const [selected, pick] = useState(0);
  const sample = json(
    payload(choices[selected].name, choices[selected].inputs),
  );
  const targets = e.release!.attachment_fields?.[choices[selected].name] ?? {};
  const [files, setFiles] = useState<Selection>({});
  const parts = fileParts(targets, files);
  const [source, select] = useState(systems[0] ?? "");
  const [system, set] = useState("");
  const [body, edit] = useState(sample);
  const previous = useRef(new Map<string, string>());
  const [response, respond] = useState<Delivery | null>(null);
  useEffect(() => {
    if (response)
      document
        .querySelector(".s-split [role=status]")
        ?.scrollIntoView({ block: "nearest" });
  }, [response]);
  const [error, fail] = useState("");
  function clear() {
    respond(null);
    fail("");
  }
  const [grant, issue] = useState<{ system: string; token: string } | null>(
    null,
  );
  const [busy, lock] = useState(false);
  const [confirm, ask] = useState<"rotate" | "revoke" | null>(null);
  const path = root + "/" + e.id;
  async function update(action: "grant" | "rotate" | "revoke") {
    ask(null);
    lock(true);
    clear();
    const name = action === "grant" ? system.trim() : source;
    try {
      if (action === "revoke") {
        const next = await api<Employee>(path + "/systems/revoke", "POST", {
          system: name,
        });
        save(next);
        select(next.release?.systems[0] ?? "");
      } else {
        const result = await api<{ employee: Employee; token: string }>(
          path + "/systems" + (action === "rotate" ? "/rotate" : ""),
          "POST",
          { system: name },
        );
        save(result.employee);
        select(name);
        issue({ system: name, token: result.token });
      }
      set("");
    } catch (err) {
      fail((err as Error).message);
    } finally {
      lock(false);
    }
  }
  function chooseFiles(field: string, items: File[]) {
    clear();
    const next = { ...files, [field]: items };
    if (
      fileParts(targets, next).length > 10 ||
      items.some((f) => f.size > 4 * 1024 * 1024)
    ) {
      fail("最多上传 10 份附件，每份不能超过 4 MB。");
      return;
    }
    const claim =
      targets[field] !== "document" && ["申报金额", "报销金额"].includes(field);
    if (!claim) {
      try {
        const data = JSON.parse(body);
        if (!data || Array.isArray(data) || typeof data !== "object")
          throw Error();
        if (items.length) {
          if (Object.hasOwn(data, field))
            previous.current.set(field, data[field]);
          delete data[field];
        } else {
          if (!Object.hasOwn(data, field) && previous.current.has(field))
            data[field] = previous.current.get(field);
          previous.current.delete(field);
        }
        edit(json(data));
      } catch {
        fail("请先检查请求正文的 JSON 格式。");
        return;
      }
    }
    setFiles(next);
  }
  async function call() {
    clear();
    lock(true);
    try {
      const input = JSON.parse(body);
      let request:
        FormData | { system: string; version: number; input: unknown };
      if (parts.length) {
        if (p.topic && (input?.事项 ?? p.topic) !== choices[selected].name)
          throw Error("附件与请求事项不一致，请从「办理事项」选择。");
        request = new FormData();
        request.append("system", source);
        request.append("version", String(version));
        request.append("input", body);
        for (const { key, file } of parts) request.append(key, file);
      } else {
        request = { system: source, version, input };
      }
      const result = await api<Delivery>(path + "/test", "POST", request);
      respond(result);
    } catch (err) {
      fail(
        err instanceof SyntaxError
          ? "请检查 JSON 格式"
          : (err as Error).message,
      );
    } finally {
      lock(false);
    }
  }
  return (
    <div className="s-box s-stack">
      <div className="s-between">
        <h2>
          {p.name} · v{version}
        </h2>
        <a href={"#people/" + e.id} className="s-accent">
          编辑岗位
          <ArrowUpRight />
        </a>
      </div>
      <p>{p.duties}</p>
      <small>{p.boundaries}</small>
      {dirty(e) && (
        <p className="s-hint">当前有未发布的修改，调用仍使用 v{version}。</p>
      )}
      <b>允许调用的业务系统</b>
      {grant && (
        <Popup title={grant.system + " · 调用密钥"} close={() => issue(null)}>
          <p className="s-sub">
            仅显示一次，请立即保存至调用方的密钥管理系统。此密钥只能调用当前数字员工。
          </p>
          <pre>{grant.token}</pre>
          <div className="s-end mt-4">
            <CopyButton value={grant.token} title="复制密钥" />
            <button className="s-btn blue" onClick={() => issue(null)}>
              已保存密钥
            </button>
          </div>
        </Popup>
      )}
      {confirm && (
        <Popup
          title={confirm === "revoke" ? "撤销系统接入" : "重置调用密钥"}
          close={() => ask(null)}
        >
          <p className="s-sub">
            「{source}」的旧密钥会立即失效，已开始的调用不受影响。
          </p>
          <div className="s-end">
            <button className="s-btn" onClick={() => ask(null)}>
              取消
            </button>
            <button className="s-btn blue" onClick={() => update(confirm)}>
              确认
            </button>
          </div>
        </Popup>
      )}
      <form
        className="s-inline"
        onSubmit={(event) => {
          event.preventDefault();
          const name = system.trim();
          if (name && !systems.includes(name)) void update("grant");
        }}
      >
        <input
          aria-label="业务系统名称"
          list="systems"
          value={system}
          maxLength={50}
          onChange={(ev) => set(ev.target.value)}
          placeholder="输入或选择系统名称，例如 OA 系统"
        />
        <datalist id="systems">
          {systemNames.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </datalist>
        <button
          className="s-btn"
          disabled={busy || !system.trim() || systems.includes(system.trim())}
        >
          <Plus />
          添加系统
        </button>
      </form>
      <div className="s-rule" />
      <h2 className="s-inline">
        <CodeXml size={18} className="s-accent" />
        外部调用 API
      </h2>
      <div className="s-endpoint">
        POST {location.origin}/v1/digital-employees/{e.id}/invoke
      </div>
      <small>
        将密钥放入环境变量 EMPLOYEE_TOKEN，再运行复制的 cURL
        命令。请求正文各字段均为字符串。页面内测试使用操作员权限，实际运行已发布版本。
      </small>
      {p.topic && (
        <label>
          办理事项
          <select
            disabled={busy}
            value={selected}
            onChange={(e) => {
              const i = Number(e.target.value);
              pick(i);
              previous.current.clear();
              setFiles({});
              edit(json(payload(choices[i].name, choices[i].inputs)));
              clear();
            }}
          >
            {choices.map((a, i) => (
              <option key={i} value={i}>
                {a.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <label>
        业务系统
        <select
          disabled={busy || !systems.length}
          value={source}
          onChange={(event) => {
            select(event.target.value);
            clear();
          }}
        >
          {!systems.length && <option value="">请先添加业务系统</option>}
          {systems.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </label>
      {source && (
        <div className="s-end">
          <button
            className="s-red"
            disabled={busy}
            onClick={() => ask("revoke")}
          >
            撤销接入
          </button>
          <button
            className="s-btn"
            disabled={busy}
            onClick={() => ask("rotate")}
          >
            重置密钥
          </button>
        </div>
      )}
      <div className="s-between">
        <b>请求正文</b>
        <button
          className="s-accent"
          disabled={busy}
          onClick={() => {
            previous.current.clear();
            setFiles({});
            edit(sample);
            clear();
          }}
        >
          <RotateCcw />
          重置样例
        </button>
      </div>
      <textarea
        rows={7}
        spellCheck={false}
        className="s-json"
        disabled={busy}
        aria-label="请求正文"
        value={body}
        onChange={(ev) => {
          edit(ev.target.value);
          clear();
        }}
      />
      <CallFiles
        targets={targets}
        files={files}
        busy={busy}
        change={chooseFiles}
      />
      {parts.length > 0 && (
        <small>
          将以 multipart/form-data 一次提交正文和 {parts.length} 份附件。复制的
          cURL 从当前目录读取同名文件。
        </small>
      )}
      <div className="s-end">
        <CopyButton value={callCurl(path, body, parts)} title="复制 cURL" />
        <button
          className="s-btn blue"
          disabled={busy || !systems.includes(source)}
          onClick={call}
        >
          <Play />
          {busy ? "执行中…" : "测试调用"}
        </button>
      </div>
      {error && (
        <p role="alert" className="s-error">
          {error}
        </p>
      )}
      {response && (
        <div role="status" className="s-stack">
          <div className="s-between">
            <b>调用结果</b>
            <CopyButton value={json(response)} />
          </div>
          {response.facts?.发票核对 && (
            <div className="s-hint">
              <b>{response.facts.发票核对}</b>
              <div>
                申报 {response.facts.申报金额} 元 · {response.facts.发票张数}{" "}
                张发票合计 {response.facts.发票合计} 元
              </div>
            </div>
          )}
          <pre>{json(response)}</pre>
        </div>
      )}
    </div>
  );
}
function CopyButton({
  value,
  title = "复制 JSON",
}: {
  value: string;
  title?: string;
}) {
  const [label, set] = useState(title);
  useEffect(() => set(title), [value, title]);
  return (
    <button
      className="s-btn"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value);
          set("已复制");
        } catch {
          set("请手动复制");
        }
      }}
    >
      <Copy />
      {label}
    </button>
  );
}

type Invocation = {
  run_id: string;
  created_at: string;
  mode: "debug" | "invoke" | "test";
  status: string;
  source: string | null;
  version: number | null;
  revision: number;
};
function Calls({ id }: { id: string }) {
  const q = useData<Invocation[]>(root + "/" + id + "/calls", 5000);
  return (
    <div className="s-box s-stack mt-5">
      <div className="s-between">
        <h2>最近调用</h2>
        <button className="s-accent" onClick={() => void q.refetch()}>
          <RotateCcw />
          刷新记录
        </button>
      </div>
      {q.error ? (
        <small>{q.error.message}</small>
      ) : q.data?.length ? (
        q.data.map((call) => (
          <a className="s-call" href={"#run/" + call.run_id} key={call.run_id}>
            <span>
              <b>
                {call.mode === "test" ? "接入测试 · " : ""}
                {call.source ?? "草稿调试"}
              </b>{" "}
              · {call.version ? "v" + call.version : "r" + call.revision}
            </span>
            <small>{date(call.created_at)}</small>
            <span
              className={
                "s-status " + (call.status === "succeeded" ? "" : "pending")
              }
            >
              {call.status === "succeeded"
                ? "成功"
                : call.status === "failed"
                  ? "失败"
                  : call.status === "cancelled"
                    ? "已取消"
                    : "执行中"}
            </span>
            <span className="s-accent">
              执行树
              <ArrowUpRight />
            </span>
          </a>
        ))
      ) : (
        <small>
          {q.isLoading ? "正在读取…" : "调试和外部调用将在这里显示。"}
        </small>
      )}
    </div>
  );
}
