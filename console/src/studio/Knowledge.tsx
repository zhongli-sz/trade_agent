import { useRef, useState } from "react";
import {
  BookOpen,
  FileText,
  Download,
  Plus,
  Pencil,
  Search,
  Upload,
  Check,
  ArrowUpRight,
} from "lucide-react";
import { api, download, go, headers, useData } from "../api";
import { root, type Profile, type Employee } from "./model";
import "./knowledge.css";

type Edition = {
  id: string;
  version: number;
  title: string;
  body: string;
  mode: "okf" | "rag";
  aliases: Record<string, string[]>;
  published_at: string;
};
type Summary = Omit<Edition, "body" | "aliases">;
const summaryPath = root + "/knowledge?summary=true";
function formatAliases(doc?: Edition) {
  return Object.entries(doc?.aliases ?? {})
    .map(([title, words]) => title + " = " + words.join(" | "))
    .join("\n");
}
function parseAliases(text: string) {
  const aliases: Record<string, string[]> = Object.create(null);
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    const pos = line.indexOf("=");
    const title = line.slice(0, pos).trim();
    const words = line
      .slice(pos + 1)
      .split("|")
      .map((w) => w.trim());
    if (pos < 1 || !title || words.some((w) => !w))
      throw Error("请按「章节标题 = 别名一 | 别名二」填写，每个标题一行。");
    if (aliases[title])
      throw Error("请合并重复的标题「" + title + "」下的别名。");
    aliases[title] = words;
  }
  return aliases;
}

const path = root + "/knowledge";
const link = (id: string, v?: number) => "knowledge/" + id + (v ? "/" + v : "");
export async function fileText(
  file: File,
  signal?: AbortSignal,
  endpoint: "document-text" | "knowledge-text" = "document-text",
): Promise<string> {
  if (file.size > 4 * 1024 * 1024) throw Error("文件不能超过 4 MB");
  const ext = encodeURIComponent(file.name.split(".").pop() || "");
  const res = await fetch("/v1/" + root + "/" + endpoint + "?ext=" + ext, {
    method: "POST",
    headers: headers(),
    body: file,
    signal,
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.detail || "文件解析失败");
  return data.text;
}

export function Sources({
  p,
  change,
}: {
  p: Profile;
  change: (patch: Partial<Profile>) => void;
}) {
  const docs = useData<Summary[]>(summaryPath);
  const ids = p.knowledge || [];
  return (
    <div className="kb-sources">
      <div className="s-between">
        <b className="s-inline">
          <BookOpen size={17} />
          关联知识库
        </b>
        <a href="#knowledge" className="s-accent">
          管理文档 <ArrowUpRight size={15} />
        </a>
      </div>
      <small>
        优先按事项或别名读取一条 OKF 制度。未命中时，仅在勾选的 RAG
        文档中检索相关章节。
      </small>
      {docs.error && <small role="alert">文档加载失败</small>}
      {docs.data && !docs.data.length && (
        <small>请先在知识库中添加文档。</small>
      )}
      {Array.from(new Set([...ids, ...(docs.data || []).map((d) => d.id)])).map(
        (id) => {
          const doc = docs.data?.find((d) => d.id === id);
          const checked = ids.includes(id);
          return (
            <div
              key={id}
              className={"kb-source " + (checked ? "selected" : "")}
            >
              <label>
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() =>
                    change({
                      knowledge: checked
                        ? ids.filter((x) => x !== id)
                        : [...ids, id],
                    })
                  }
                />
                {doc?.title || id}
                {doc?.mode && (
                  <small aria-hidden="true">{doc.mode.toUpperCase()}</small>
                )}
              </label>
              {doc ? (
                <a className="s-accent" href={"#" + link(id)}>
                  查看 v{doc.version}
                  <ArrowUpRight size={15} />
                </a>
              ) : (
                <small>
                  {docs.isLoading ? "正在读取" : "未找到，请取消关联或添加文档"}
                </small>
              )}
            </div>
          );
        },
      )}
    </div>
  );
}

function Reader({ body }: { body: string }) {
  const reader = useRef<HTMLDivElement>(null);
  const headings = [...body.matchAll(/^#{1,6}[ \t]+(.+)$/gm)];
  return (
    <div ref={reader} className="kb-reader">
      {headings.length > 8 && (
        <label>
          章节导航 · {headings.length} 个标题 · {body.length} 字符
          <select
            aria-label="跳转到章节"
            value=""
            onChange={(event) => {
              const heading =
                reader.current?.querySelectorAll("h3")[
                  Number(event.target.value)
                ];
              heading?.scrollIntoView({ block: "start" });
              heading?.focus({ preventScroll: true });
            }}
          >
            <option value="" disabled>
              选择章节
            </option>
            {headings.map(([_, title], index) => (
              <option key={index} value={index}>
                {title}
              </option>
            ))}
          </select>
        </label>
      )}
      {body.split(/\n\s*\n/).map((s, i) => {
        const lines = s.trim().split("\n");
        if (lines.length > 1 && lines.every((l) => l.trim().startsWith("|"))) {
          const rows = lines
            .map((l) =>
              l
                .trim()
                .slice(1, -1)
                .split("|")
                .map((c) => c.trim()),
            )
            .filter((row) => !row.every((c) => /^:?-+:?$/.test(c)));
          return (
            <div className="kb-table" key={i}>
              <table>
                <tbody>
                  {rows.map((row, j) => (
                    <tr key={j}>
                      {row.map((c, k) => (
                        <td key={k}>{c}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        return (
          <div key={i}>
            {lines.map((l, j) =>
              /^#{1,6}[ \t]+.+/.test(l) ? (
                <h3 key={j} tabIndex={-1}>
                  {l.replace(/^#+\s*/, "")}
                </h3>
              ) : (
                <p key={j}>{l}</p>
              ),
            )}
          </div>
        );
      })}
    </div>
  );
}

export function Knowledge({
  id,
  version,
  people,
}: {
  id?: string;
  version?: string;
  people: Employee[];
}) {
  const docs = useData<Summary[]>(summaryPath);
  const active = id || docs.data?.[0]?.id;
  const history = useData<Edition[]>(path + "/" + active, 0, !!active);
  const latest = history.data?.[0];
  const doc = version
    ? history.data?.find((d) => String(d.version) === version)
    : latest;
  const [filter, search] = useState("");
  const [draft, set] = useState<Partial<Edition> | null>(null);
  const [busy, lock] = useState(false);
  const [error, fail] = useState("");
  const [aliases, editAliases] = useState("");
  const filtered = useData<Summary[]>(
    summaryPath + "&q=" + encodeURIComponent(filter.trim()),
    0,
    !!filter.trim(),
  );
  const list = filter.trim() ? filtered : docs;
  const matches = list.data ?? [];
  const users = people.filter((p) =>
    p.release?.profile.knowledge?.includes(active || ""),
  );
  async function publish() {
    if (!draft || busy) return;
    lock(true);
    fail("");
    try {
      const saved = await api<Edition>(
        path + (draft.id ? "/" + draft.id : ""),
        draft.id ? "PUT" : "POST",
        {
          title: draft.title,
          body: draft.body,
          version: draft.version,
          mode: draft.mode,
          aliases: draft.mode === "okf" ? parseAliases(aliases) : {},
        },
      );
      set(null);
      search("");
      await docs.refetch();
      if (saved.id === active) await history.refetch();
      go(link(saved.id));
    } catch (e) {
      fail((e as Error).message);
    } finally {
      lock(false);
    }
  }
  async function upload(f: File) {
    lock(true);
    fail("");
    try {
      const body = await fileText(f, undefined, "knowledge-text");
      set({
        ...draft,
        title: draft?.title || f.name.replace(/\.[^.]+$/, ""),
        body,
      });
    } catch (e) {
      fail((e as Error).message);
    } finally {
      lock(false);
    }
  }
  return (
    <>
      <div className="s-heading">
        <div>
          <h1>知识库</h1>
          <p>
            集中维护员工手册、业务制度和操作指南。文档发布后，关联岗位下次运行即可查阅。
          </p>
        </div>
        <button
          className="s-btn blue"
          disabled={!!draft}
          onClick={() => {
            set({ title: "", body: "", mode: "rag" });
            editAliases("");
            fail("");
          }}
        >
          <Plus />
          新增文档
        </button>
      </div>
      <div className="kb-layout">
        <div className="s-box kb-index">
          <label className="kb-search">
            <Search size={16} />
            <input
              aria-label="搜索文档"
              placeholder="搜索标题或正文"
              value={filter}
              onChange={(e) => search(e.target.value)}
            />
          </label>
          {matches.map((d) => (
            <button
              key={d.id}
              disabled={!!draft}
              className={d.id === active ? "selected" : ""}
              onClick={() => go(link(d.id))}
            >
              <FileText size={19} />
              <span>
                {d.title}
                <small>
                  {d.mode?.toUpperCase()} · v{d.version} ·{" "}
                  {new Date(d.published_at).toLocaleDateString("zh-CN")}
                </small>
              </span>
            </button>
          ))}
          {!matches.length && (
            <small>
              {list.error
                ? "读取失败"
                : list.isLoading
                  ? "正在读取…"
                  : "暂无匹配的文档"}
            </small>
          )}
        </div>
        <div className="s-box s-stack kb-paper">
          {draft ? (
            <>
              <div className="s-between">
                <h2>{draft.id ? "编辑文档" : "新增文档"}</h2>
                <label className="s-accent">
                  <Upload size={16} />
                  导入文件
                  <input
                    type="file"
                    hidden
                    disabled={busy}
                    accept=".txt,.md,.docx,.pdf"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      e.target.value = "";
                      if (f) void upload(f);
                    }}
                  />
                </label>
              </div>
              <label>
                文档标题
                <input
                  maxLength={100}
                  disabled={busy}
                  value={draft.title}
                  onChange={(e) => set({ ...draft, title: e.target.value })}
                />
              </label>
              <label>
                读取方式
                <select
                  disabled={busy}
                  value={draft.mode}
                  onChange={(e) =>
                    set({
                      ...draft,
                      mode: e.target.value === "okf" ? "okf" : "rag",
                    })
                  }
                >
                  <option value="rag">RAG · 检索相关章节</option>
                  <option value="okf">OKF · 精确读取制度条目</option>
                </select>
              </label>
              {draft.mode === "okf" ? (
                <>
                  <small>
                    适合员工手册等关键制度。每节正文最多 4,000
                    个字符，标题和别名须唯一。命中多个条目时会提示核实。
                  </small>
                  <label>
                    章节别名（可选）
                    <textarea
                      rows={4}
                      value={aliases}
                      disabled={busy}
                      onChange={(e) => editAliases(e.target.value)}
                      placeholder="差旅住宿报销 = 酒店报销 | 住宿标准"
                    />
                  </label>
                  <small>
                    每行填写一个章节标题，用等号连接别名，多个别名用 |
                    分隔。问句中出现标题或别名即可匹配。
                  </small>
                </>
              ) : (
                <small>
                  适合大量资料。指定事项按章节名查询，自由问答最多引用 3
                  个片段，正文合计不超过 2,400 个字符。
                </small>
              )}
              <label>
                文档正文
                <textarea
                  rows={19}
                  maxLength={64000}
                  disabled={busy}
                  value={draft.body}
                  placeholder={"## 事项名称\n\n在这里填写适用范围和业务制度…"}
                  onChange={(e) => set({ ...draft, body: e.target.value })}
                />
              </label>
              <small>
                已填写 {draft.body?.length ?? 0} / 64000 字。支持导入 PDF（最多
                20 页）、DOCX、TXT、MD，文件最大 4 MB。用「##
                事项名称」单独一行标注章节。导入后请检查表格和段落再发布。
              </small>
              {error && (
                <p className="s-error" role="alert">
                  {error}
                </p>
              )}
              {draft.id && (
                <p className="s-hint">
                  发布后立即影响 {users.length}{" "}
                  个已发布岗位。历史回执仍引用原版本。
                </p>
              )}
              <div className="s-end">
                <button
                  className="s-btn"
                  disabled={busy}
                  onClick={() => {
                    fail("");
                    set(null);
                  }}
                >
                  取消
                </button>
                <button
                  className="s-btn blue"
                  disabled={
                    !draft.title?.trim() ||
                    !draft.body?.trim() ||
                    busy ||
                    (draft.id &&
                      draft.title === latest?.title &&
                      draft.body === latest?.body &&
                      draft.mode === latest?.mode &&
                      (draft.mode !== "okf" ||
                        aliases === formatAliases(latest))) ||
                    false
                  }
                  onClick={publish}
                >
                  <Check />
                  发布 v{(draft.version || 0) + 1}
                </button>
              </div>
            </>
          ) : doc ? (
            <>
              <div className="s-between kb-head">
                <h2>{doc.title}</h2>
                <select
                  aria-label="文档版本"
                  value={doc.version}
                  onChange={(e) => go(link(doc.id, Number(e.target.value)))}
                >
                  {(history.data || [doc]).map((d) => (
                    <option key={d.version} value={d.version}>
                      v{d.version} ·{" "}
                      {d.version === latest?.version ? "当前生效" : "历史版本"}
                    </option>
                  ))}
                </select>
                <button
                  className="s-btn"
                  onClick={() => {
                    editAliases(formatAliases(doc));
                    set({ ...doc, version: latest?.version });
                    fail("");
                  }}
                >
                  <Pencil />
                  {doc.version === latest?.version ? "编辑文档" : "以此版修订"}
                </button>
              </div>
              {error && (
                <p className="s-error" role="alert">
                  {error}
                </p>
              )}
              <div className="s-between kb-head">
                <small>
                  {doc.mode === "okf" ? "OKF · 精确读取" : "RAG · 章节检索"}
                  　·　
                  {new Date(doc.published_at).toLocaleString("zh-CN")} 发布　·　
                  {users.length} 个已发布岗位关联　
                  {users.map((e) => (
                    <a className="s-accent" key={e.id} href={"#people/" + e.id}>
                      {e.release?.profile.name} ↗
                    </a>
                  ))}
                </small>
                {doc.mode === "okf" && (
                  <button
                    className="s-accent s-inline"
                    disabled={busy}
                    onClick={async () => {
                      lock(true);
                      fail("");
                      try {
                        await download(
                          path + "/" + doc.id + "/okf?version=" + doc.version,
                          doc.title + "-v" + doc.version + ".okf.zip",
                        );
                      } catch (e) {
                        fail((e as Error).message);
                      } finally {
                        lock(false);
                      }
                    }}
                  >
                    <Download size={15} />
                    导出 OKF
                  </button>
                )}
              </div>
              <Reader body={doc.body} />
            </>
          ) : (
            <p>
              {docs.isLoading || history.isLoading
                ? "正在读取…"
                : active
                  ? "未找到此版本"
                  : "添加第一份文档，供数字员工按需查询。"}
            </p>
          )}
        </div>
      </div>
    </>
  );
}
