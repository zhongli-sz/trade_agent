import { useState } from "react";
import { BookOpen, Check, Plug, Plus, Search, X } from "lucide-react";
import { api } from "../api";
import {
  blank,
  root,
  type Catalog,
  type Employee,
  type Profile,
} from "./model";
import { Popup } from "./Popup";
import "./library.css";

type Kind = "agent_skills" | "mcp_tools";
type Entry = {
  kind: Kind;
  key: string;
  name: string;
  source: string;
  description: string;
  reason: string;
  details: string[];
};

const labels = { mcp_tools: "MCP 工具", agent_skills: "Skills" };
const kinds: Kind[] = ["mcp_tools", "agent_skills"];
export const capabilityNames = (p: Profile) => [
  ...(p.agent_skills ?? []),
  ...(p.mcp_tools ?? []),
  ...p.skills,
];

function entries(catalog: Catalog): Entry[] {
  const tools: Entry[] = Object.entries(catalog.mcp_tools ?? {}).map(
    ([key, t]) => ({
      kind: "mcp_tools",
      key,
      name: t.name,
      source: t.server + " · v" + t.version,
      description: t.description,
      reason: t.reason,
      details: t.parameters.map(
        (name) => name + (t.required.includes(name) ? " · 必填" : ""),
      ),
    }),
  );
  const skills: Entry[] = Object.entries(catalog.skills)
    .filter(([, s]) => s.version)
    .map(([key, s]) => ({
      kind: "agent_skills",
      key,
      name: key,
      source: "v" + s.version + " · " + s.resources + " 个参考文件",
      description: s.description,
      reason: s.reason,
      details: s.requires,
    }));
  return [...tools, ...skills].sort(
    (a, b) => Number(!!a.reason) - Number(!!b.reason),
  );
}

const selected = (p: Profile, item: Entry) => p[item.kind]?.includes(item.key);
function includes(p: Profile, item: Entry, catalog: Catalog) {
  return (
    selected(p, item) ||
    (item.kind === "mcp_tools" &&
      p.agent_skills?.some((k) =>
        catalog.skills[k]?.requires.includes(item.key),
      ))
  );
}
function toggle(p: Profile, item: Entry): Partial<Profile> {
  const keys = p[item.kind] ?? [];
  const next = keys.includes(item.key)
    ? keys.filter((k) => k !== item.key)
    : [...keys, item.key];
  return { [item.kind]: next.length ? next : undefined };
}

export function CapabilityPicker({
  profile,
  catalog,
  change,
}: {
  profile: Profile;
  catalog: Catalog;
  change: (patch: Partial<Profile>) => void;
}) {
  const items = entries(catalog);
  for (const kind of kinds) {
    for (const key of profile[kind] ?? []) {
      if (!items.some((item) => item.kind === kind && item.key === key))
        items.push({
          kind,
          key,
          name: key,
          reason: "已断开，请移除",
          source: "",
          description: "",
          details: [],
        });
    }
  }
  const count = capabilityNames(profile).length;
  const missing = items.some((item) => selected(profile, item) && item.reason);
  if (!items.length) return null;
  return (
    <details className="s-advanced" open={count > 0}>
      <summary>
        MCP 工具与 Skills · 已选 {count}
        {missing && " · 含不可用能力"}
      </summary>
      <div className="s-stack">
        <small>运行时会加载选中的 Skill 及其依赖，模型按需调用只读工具。</small>
        <div className="lib-choices">
          {items.map((item) => {
            const active = selected(profile, item);
            const inherited = !active && includes(profile, item, catalog);
            return (
              <button
                key={item.kind + item.key}
                type="button"
                className="s-between"
                aria-pressed={!!active}
                disabled={!!inherited || (!active && !!item.reason)}
                onClick={() => change(toggle(profile, item))}
              >
                <div>
                  <b>{item.name}</b>
                  <small>
                    {labels[item.kind]} · {item.source}　
                    {item.reason ||
                      (inherited ? "由 Skill 启用" : item.description)}
                  </small>
                  {item.kind === "agent_skills" && item.details.length > 0 && (
                    <small>依赖工具　{item.details.join("、")}</small>
                  )}
                </div>
                {active ? <X /> : inherited ? <Check /> : <Plus />}
              </button>
            );
          })}
        </div>
      </div>
    </details>
  );
}

export function Library({
  catalog,
  people,
  model,
  onSaved,
}: {
  catalog: Catalog;
  people: Employee[];
  model?: string;
  onSaved: (employee: Employee) => void;
}) {
  const [tab, setTab] = useState<Kind | "all">("all");
  const [query, search] = useState("");
  const [choice, choose] = useState<Entry>();
  const items = entries(catalog);
  const matches = items.filter((item) =>
    [item.name, item.description, item.source, item.key, ...item.details]
      .join(" ")
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  );
  const visible = matches.filter((item) => tab === "all" || tab === item.kind);
  return (
    <>
      <div className="s-heading">
        <div>
          <h1>能力库</h1>
          <p>
            为数字员工添加已接入的 MCP 工具和
            Skills。保存到草稿后，试运行并发布即可生效。
          </p>
        </div>
      </div>
      <div className="s-filters">
        <div className="s-tabs">
          {(["all", ...kinds] as const).map((kind) => (
            <button
              key={kind}
              aria-pressed={tab === kind}
              onClick={() => setTab(kind)}
            >
              {kind === "all" ? "全部" : labels[kind]}
              <span>
                {
                  matches.filter((item) => kind === "all" || item.kind === kind)
                    .length
                }
              </span>
            </button>
          ))}
        </div>
        <div className="s-grow" />
        <label className="s-search">
          <Search />
          <input
            placeholder="搜索工具、Skill 或服务"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </label>
      </div>
      {!model && items.length > 0 && (
        <p className="s-sub">
          当前仅启用了规则模式。请在服务端配置执行模型后再添加能力。
        </p>
      )}
      {visible.length ? (
        <div className="s-grid">
          {visible.map((item) => {
            const skill = item.kind === "agent_skills";
            const Icon = skill ? BookOpen : Plug;
            const linked = people.filter(
              (e) =>
                includes(e.draft, item, catalog) ||
                (e.release && includes(e.release.profile, item, catalog)),
            );
            return (
              <article key={item.kind + item.key} className="s-box lib-card">
                <div className="s-between">
                  <div className={"s-inline lib-type " + item.kind}>
                    <Icon size={17} />
                    {skill ? "Skill" : "MCP 工具"}
                  </div>
                  <span className={"s-status " + (item.reason ? "draft" : "")}>
                    {item.reason ? "受限" : skill ? "可用" : "只读"}
                  </span>
                </div>
                <div>
                  <h2>{item.name}</h2>
                  <small>{item.source}</small>
                </div>
                <p>{item.description}</p>
                <div className="s-tags">
                  <small>{skill ? "依赖工具" : "输入参数"}</small>
                  {item.details.length ? (
                    item.details.map((d, i) => <span key={i}>{d}</span>)
                  ) : (
                    <small>无</small>
                  )}
                </div>
                {!skill && <small>调用名　{item.key}</small>}
                <div className="lib-links">
                  {linked.length ? (
                    <div className="s-tags">
                      {linked.map((e) => (
                        <a
                          key={e.id}
                          href={"#people/" + e.id}
                          className="s-accent"
                        >
                          {e.draft.name || "未命名数字员工"} ·{" "}
                          {e.release &&
                          includes(e.release.profile, item, catalog)
                            ? "已发布"
                            : "草稿"}{" "}
                          ↗
                        </a>
                      ))}
                    </div>
                  ) : (
                    <small>暂无数字员工使用</small>
                  )}
                </div>
                {item.reason ? (
                  <small className="lib-reason">
                    {item.reason}
                    {item.reason === "写入工具" && "，数字员工仅支持只读调用"}
                  </small>
                ) : (
                  <button
                    className="s-btn"
                    disabled={!model}
                    onClick={() => choose(item)}
                  >
                    <Plus />
                    添加到数字员工
                  </button>
                )}
              </article>
            );
          })}
        </div>
      ) : (
        <div className="s-box s-empty">
          {query ? (
            <>
              <p>没有匹配的能力</p>
              <button className="s-btn" onClick={() => search("")}>
                清空搜索
              </button>
            </>
          ) : (
            <>
              <h2>暂无{tab === "all" ? "已接入的能力" : labels[tab]}</h2>
              <p>在服务端接入 MCP 服务或注册 Skill 后，这里会显示可用能力。</p>
            </>
          )}
        </div>
      )}
      {choice && model && (
        <Assign
          item={choice}
          model={model}
          people={people}
          catalog={catalog}
          onSaved={onSaved}
          close={() => choose(undefined)}
        />
      )}
    </>
  );
}

function Assign({
  item,
  model,
  people,
  catalog,
  onSaved,
  close,
}: {
  item: Entry;
  model: string;
  people: Employee[];
  catalog: Catalog;
  onSaved: (employee: Employee) => void;
  close: () => void;
}) {
  const available = people.filter(
    (e) =>
      e.draft.model !== "rules" &&
      !e.draft.skills.length &&
      catalog.models[e.draft.model] &&
      !includes(e.draft, item, catalog),
  );
  const [id, select] = useState(available[0]?.id ?? "");
  const [busy, lock] = useState(false);
  const [error, fail] = useState("");
  async function submit() {
    lock(true);
    try {
      const e = available.find((e) => e.id === id);
      if (id && !e) throw Error("员工草稿已变化，请重新选择");
      const p = e?.draft ?? {
        ...blank(),
        model,
        boundaries: "仅使用授权的只读工具，不执行写入操作。",
        outputs: [{ name: "处理结果", value: "按岗位 Prompt 生成处理结果" }],
      };
      const draft = { ...p, ...toggle(p, item) };
      const saved = e
        ? await api<Employee>(root + "/" + e.id + "/draft", "PUT", {
            revision: e.revision,
            draft,
          })
        : await api<Employee>(root, "POST", draft);
      onSaved(saved);
    } catch (err) {
      fail((err as Error).message);
      lock(false);
    }
  }
  return (
    <Popup title="添加到数字员工" close={() => !busy && close()}>
      <div className="s-stack lib-assign">
        <div>
          <b>{item.name}</b>
          <p>{item.description}</p>
          {item.kind === "agent_skills" && item.details.length > 0 && (
            <small>将同时授权依赖工具　{item.details.join("、")}</small>
          )}
        </div>
        <label>
          选择数字员工
          <select
            value={id}
            disabled={busy}
            onChange={(e) => select(e.target.value)}
          >
            {available.map((e) => (
              <option key={e.id} value={e.id}>
                {e.draft.name || "未命名数字员工"} ·{" "}
                {e.draft.department || "未设置部门"}
              </option>
            ))}
            <option value="">新建数字员工</option>
          </select>
        </label>
        <small>
          仅列出尚未添加此能力的 Prompt
          岗位。保存后可继续编辑和试运行，已发布版本保持不变。
        </small>
        {error && (
          <p role="alert" className="s-error">
            {error}
          </p>
        )}
        <div className="s-end">
          <button disabled={busy} onClick={close}>
            取消
          </button>
          <button className="s-btn blue" disabled={busy} onClick={submit}>
            {id ? "添加到草稿" : "创建草稿"}
          </button>
        </div>
      </div>
    </Popup>
  );
}
