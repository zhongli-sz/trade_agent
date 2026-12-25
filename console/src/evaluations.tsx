import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  CircleX,
  Download,
  FileJson,
  FlaskConical,
  Play,
  Plus,
  Square,
  Upload,
} from "lucide-react";
import {
  api,
  date,
  download,
  duration,
  enc,
  fmt,
  go,
  money,
  useApp,
  useData,
  useOp,
} from "./api";
import {
  Button,
  Code,
  Empty,
  Heading,
  Modal,
  Pager,
  Role,
  Select,
  Status,
} from "./ui";

type Spec = {
  name: string;
  description: string;
  cases: {
    id: string;
    input: string;
    expect: Record<string, unknown>;
    tags: string[];
  }[];
};
type Dataset = { id: string; version: number; spec: Spec; created_at: string };
type Row = {
  case_id: string;
  run_id: string;
  status: string;
  checks: Record<string, boolean>;
  tools: string[];
  duration_ms: number;
  tokens: number | null;
  output: string | null;
  error: string | null;
};
type Job = {
  id: string;
  agent: string;
  agent_version: string;
  dataset_id: string;
  dataset_name: string;
  dataset_version: number;
  workspace_id: string;
  status: string;
  created_at: string;

  total: number;
  error: string | null;
  active_run_id: string | null;
  baseline_id: string | null;
  min_pass_rate: number;
};
type Report = {
  evaluation: Job;
  summary: {
    passed: number;
    failed: number;
    errors: number;
    pass_rate: number | null;
    tokens: number | null;
    cost_usd: string | null;
    p95_ms: number | null;
    gate_passed: boolean | null;
    tags: Record<string, { passed: number; total: number }>;
    failures: Record<string, number>;
    comparison: null | {
      baseline_id: string;
      regressions: string[];
      improvements: string[];
      pass_rate_delta: number;
      token_delta: number | null;
      p95_delta_ms: number;
      cost_delta_usd: string | null;
    };
  };
};
type Details = Report & { evaluation: Job & { results: Row[] } };
const checks: Record<string, string> = {
  exact: "完全匹配",
  contains: "包含指定文本",
  excludes: "排除指定文本",
  required_tools: "必需工具",
  forbidden_tools: "禁用工具",
  max_duration_ms: "耗时限制",
  max_tokens: "Token 限制",
};
const template = {
  name: "样本分析",
  description: "检查回答中的计算结果",
  cases: [
    {
      id: "mean",
      input: "计算样本 10、13、16 的均值",
      tags: ["数值计算"],
      expect: { contains: ["13"] },
    },
  ],
};
const pct = (v: number | null) =>
  v === null ? "—" : (v * 100).toFixed(1) + "%";
const verdict = (r: Report) =>
  r.summary.gate_passed === null
    ? r.evaluation.status
    : r.summary.gate_passed
      ? "passed"
      : "failed";
const label = (j: Job) =>
  j.agent + " · " + date(j.created_at) + " · " + j.id.slice(0, 6);
const saveSpec = (spec: Spec) => {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(spec, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = spec.name + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
};

function Editor({
  dataset,
  close,
  saved,
}: {
  dataset?: Dataset;
  close: () => void;
  saved: () => void;
}) {
  const { wid } = useApp();
  const [value, set] = useState(
    JSON.stringify(dataset?.spec ?? template, null, 2),
  );
  const [error, fail] = useState(""),
    [busy, wait] = useState(false);
  async function submit() {
    wait(true);
    try {
      const data = JSON.parse(value);
      await api("datasets?workspace_id=" + enc(wid), "POST", data);
      saved();
    } catch (e) {
      fail(
        e instanceof SyntaxError
          ? "JSON 格式错误，请检查引号和逗号"
          : (e as Error).message,
      );
    } finally {
      wait(false);
    }
  }
  return (
    <Modal title={dataset ? "发布新版本" : "新建评测集"} close={close} wide>
      <div className="fields">
        <p className="muted">
          编辑 JSON 或导入文件。每条用例需要唯一
          ID、输入和至少一项断言。同名内容发生变化时会保留旧版本。
        </p>
        <label className="btn outline-btn self-start !flex-row items-center px-3 py-2 rounded-lg cursor-pointer">
          <Upload />
          导入 JSON
          <input
            type="file"
            className="hidden"
            accept=".json,application/json"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (file)
                try {
                  set(await file.text());
                  fail("");
                } catch {
                  fail("文件读取失败");
                }
            }}
          />
        </label>
        <textarea
          rows={13}
          spellCheck={false}
          className="font-mono"
          aria-label="评测集 JSON"
          value={value}
          onChange={(e) => {
            set(e.target.value);
            fail("");
          }}
        />
        <details className="tiny">
          <summary className="cursor-pointer">可用断言</summary>
          <Code data={checks} />
          <p>
            exact 为字符串，max_tokens 和 max_duration_ms
            为整数，其余为字符串数组。缺少用量时 Token 限制不通过。
          </p>
        </details>
        {error && <p className="negative">{error}</p>}
        <div className="actions">
          <Button onClick={close}>取消</Button>
          <Button
            disabled={busy || !value.trim()}
            variant="primary"
            onClick={submit}
          >
            保存评测集
          </Button>
        </div>
      </div>
    </Modal>
  );
}

function Start({
  datasets,
  history,
  base,
  initial,
  close,
  started,
}: {
  datasets: Dataset[];
  history: Report[];
  base?: Job;
  initial?: string;
  close: () => void;
  started: (id: string) => void;
}) {
  const { agents } = useApp(),
    { act, busy } = useOp();
  const available = agents.filter((a) => a.can_start);
  const [dataset, choose] = useState(
    initial ?? base?.dataset_id ?? datasets[0]?.id,
  );
  const [agent, select] = useState(
    available.find((a) => a.name === base?.agent)?.name ??
      available[0]?.name ??
      "",
  );
  const [baseline, compare] = useState(base?.id ?? "");
  const [rate, change] = useState(String((base?.min_pass_rate ?? 1) * 100));
  const options = history
    .map((r) => r.evaluation)
    .filter((j) => j.status === "completed" && j.dataset_id === dataset);
  if (
    base &&
    base.dataset_id === dataset &&
    !options.some((j) => j.id === base.id)
  )
    options.unshift(base);
  const spec = datasets.find((d) => d.id === dataset)?.spec;
  return (
    <Modal title="发起评测" close={close}>
      <form
        className="fields"
        onSubmit={(e) => {
          e.preventDefault();
          act(async () => {
            const job = await api<Job>("evaluations", "POST", {
              dataset_id: dataset,
              agent,
              baseline_id: baseline || null,
              min_pass_rate: Number(rate) / 100,
            });
            started(job.id);
          });
        }}
      >
        <label>
          评测集版本
          <Select
            label="评测集版本"
            value={dataset}
            onChange={(e) => {
              choose(e.target.value);
              compare("");
            }}
          >
            {datasets.map((d) => (
              <option key={d.id} value={d.id}>
                {d.spec.name} · v{d.version} · {d.spec.cases.length} 条
              </option>
            ))}
          </Select>
        </label>
        <label>
          被测 Agent
          <Select
            label="被测 Agent"
            value={agent}
            onChange={(e) => select(e.target.value)}
          >
            {available.map((a) => (
              <option key={a.name} value={a.name}>
                {a.name} · v{a.version}
              </option>
            ))}
          </Select>
        </label>
        <label>
          回归基线
          <Select
            label="回归基线"
            value={baseline}
            onChange={(e) => compare(e.target.value)}
          >
            <option value="">不对比</option>
            {options.map((j) => (
              <option key={j.id} value={j.id}>
                {label(j)}
              </option>
            ))}
          </Select>
        </label>
        <label>
          最低通过率（%）
          <input
            required
            type="number"
            value={rate}
            min={0}
            max={100}
            step="any"
            onChange={(e) => change(e.target.value)}
          />
        </label>
        <p className="muted">
          将顺序执行 {spec?.cases.length}{" "}
          条真实任务，可能消耗模型额度。写入和需要审批的工具会被拦截。任何执行异常或新增回归都会使评测不通过。
        </p>
        {!available.length && (
          <p className="negative">暂无可发起评测的 Agent，请检查入口状态。</p>
        )}
        <div className="actions">
          <Button type="button" onClick={close}>
            取消
          </Button>
          <Button
            disabled={!available.some((a) => a.name === agent) || !spec || busy}
            variant="primary"
          >
            <Play />
            开始评测
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function Results({
  report,
  dataset,
  again,
}: {
  report: Details;
  dataset?: Dataset;
  again: () => void;
}) {
  const { evaluation: j, summary: s } = report;
  const { act, busy } = useOp();
  const [selected, select] = useState<Row | null>(null),
    [filter, set] = useState("");
  const [cancel, ask] = useState(false);
  const diff = s.comparison;
  const baseline = useData<Details>(
    "evaluations/" + enc(diff?.baseline_id ?? ""),
    0,
    !!(selected && diff),
  );
  const previous = baseline.data?.evaluation.results.find(
    (row) => row.case_id === selected?.case_id,
  );
  const c = dataset?.spec.cases.find((c) => c.id === selected?.case_id);
  const cases = j.results.filter(
    (row) =>
      !filter ||
      (filter === "regression"
        ? diff?.regressions.includes(row.case_id)
        : row.status === filter),
  );
  const isRunning = j.status === "running";
  const gate = s.gate_passed;
  return (
    <>
      <div className="panel pad fields">
        <div className="row gap-3 flex-wrap">
          <Role name={j.agent} large />
          <div>
            <h2>
              {j.dataset_name} · v{j.dataset_version}
            </h2>
            <p className="tiny">
              {j.agent} v{j.agent_version} · {date(j.created_at)} ·{" "}
              {j.id.slice(0, 8)}
            </p>
          </div>
          <div className="spacer" />
          {gate == null ? (
            <Status status={j.status} />
          ) : (
            <span className={"row gap-2 " + (gate ? "positive" : "negative")}>
              {gate ? <CheckCircle2 size={17} /> : <CircleX size={17} />}
              {gate ? "评测通过" : "评测未通过"}
            </span>
          )}
          {isRunning ? (
            <Button variant="danger" size="sm" onClick={() => ask(true)}>
              <Square />
              停止评测
            </Button>
          ) : (
            <>
              <Button
                size="sm"
                onClick={() =>
                  act(() =>
                    download("evaluations/" + j.id, "report-" + j.id + ".json"),
                  )
                }
              >
                <Download />
                导出报告
              </Button>
              {j.status === "completed" && (
                <Button size="sm" onClick={again}>
                  设为基线重测
                </Button>
              )}
            </>
          )}
        </div>
        {j.error && <p className="negative">{j.error}</p>}
        {isRunning && (
          <div>
            <div className="between">
              <span>
                已完成 {j.results.length} / {j.total}
              </span>
              {j.active_run_id && (
                <button
                  className="positive"
                  onClick={() => go("run/" + j.active_run_id)}
                >
                  查看运行 ↗
                </button>
              )}
            </div>
            <progress value={j.results.length} max={j.total} />
          </div>
        )}
        {diff && (
          <div className="eval-diff">
            <button
              className="row gap-1"
              onClick={() => go("evaluations/" + diff.baseline_id)}
            >
              基线 {diff.baseline_id.slice(0, 8)}
              <ArrowUpRight size={14} />
            </button>
            <button
              className={diff.regressions.length ? "negative" : ""}
              onClick={() => set("regression")}
            >
              新增回归 {diff.regressions.length}
            </button>
            <span className="positive">修复 {diff.improvements.length}</span>
            <span>
              通过率 {diff.pass_rate_delta > 0 ? "+" : ""}
              {(diff.pass_rate_delta * 100).toFixed(1)} 个百分点
            </span>
            <span>
              P95 {diff.p95_delta_ms > 0 ? "+" : ""}
              {diff.p95_delta_ms.toFixed(1)} ms
            </span>
            <span>Token Δ {diff.token_delta ?? "—"}</span>
            <span>费用 Δ {money(diff.cost_delta_usd)}</span>
          </div>
        )}
      </div>
      <div className="kpis">
        {[
          ["用例通过率", pct(s.pass_rate), "最低要求 " + pct(j.min_pass_rate)],
          [
            "通过 / 已执行",
            s.passed + " / " + j.results.length,
            "失败 " + s.failed + " · 异常 " + s.errors,
          ],
          ["P95 耗时", duration(s.p95_ms), "单条用例端到端耗时"],
          [
            "Token 用量",
            s.tokens == null ? "—" : fmt(s.tokens),
            "预估成本 " + money(s.cost_usd),
          ],
        ].map(([k, v, h]) => (
          <div key={k} className="panel kpi">
            <span className="muted">{k}</span>
            <strong>{v}</strong>
            <p className="tiny">{h}</p>
          </div>
        ))}
      </div>
      <div className="eval-pair">
        <section className="panel pad">
          <h2>标签通过率</h2>
          {Object.keys(s.tags).length ? (
            Object.entries(s.tags).map(([tag, count]) => (
              <div className="row gap-4 mt-4" key={tag}>
                <span>{tag}</span>
                <progress
                  className="flex-1"
                  value={count.passed}
                  max={count.total}
                />
                <span>
                  {count.passed} / {count.total}
                </span>
              </div>
            ))
          ) : (
            <p className="tiny mt-4">暂无用例标签</p>
          )}
        </section>
        <section className="panel pad">
          <h2>失败原因</h2>
          {Object.keys(s.failures).length ? (
            Object.entries(s.failures).map(([key, n]) => (
              <div key={key} className="between mt-4">
                <span>{checks[key] ?? "执行异常"}</span>
                <span className="negative">{n} 条</span>
              </div>
            ))
          ) : (
            <p className="tiny mt-4">暂无失败记录</p>
          )}
        </section>
      </div>
      <section className="panel">
        <div className="panel-head">
          <h2>用例明细</h2>
          <Select
            label="用例结果"
            value={filter}
            onChange={(e) => set(e.target.value)}
          >
            <option value="">全部结果</option>
            <option value="failed">断言失败</option>
            <option value="error">执行异常</option>
            <option value="passed">通过</option>
            {diff && <option value="regression">新增回归</option>}
          </Select>
        </div>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {["用例 ID", "结果", "回归对比", "耗时", "Token", ""].map(
                  (h) => (
                    <th key={h}>{h}</th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {cases.map((row) => (
                <tr
                  key={row.case_id}
                  className="click"
                  onClick={() => select(row)}
                >
                  <td>
                    <button>{row.case_id}</button>
                  </td>
                  <td>
                    <Status status={row.status} />
                  </td>
                  <td>
                    {diff?.regressions.includes(row.case_id) ? (
                      <span className="negative">新增回归</span>
                    ) : diff?.improvements.includes(row.case_id) ? (
                      <span className="positive">已修复</span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>{duration(row.duration_ms)}</td>
                  <td>{row.tokens ?? "—"}</td>
                  <td>
                    <ArrowRight size={15} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!cases.length && (
          <Empty>{isRunning ? "等待用例执行" : "没有匹配的用例"}</Empty>
        )}
      </section>
      {selected && (
        <Modal title={selected.case_id} close={() => select(null)} wide>
          <div className="fields">
            <div className="between">
              <Status status={selected.status} />
              <Button onClick={() => go("run/" + selected.run_id)}>
                查看执行树
                <ArrowUpRight />
              </Button>
            </div>
            <div>
              <p className="tiny">输入</p>
              <p>{c?.input}</p>
            </div>
            <div>
              <p className="tiny">实际回答</p>
              <div className="answer">{selected.output || "—"}</div>
            </div>
            {selected.error && <p className="negative">{selected.error}</p>}
            {diff &&
              (previous ? (
                <div>
                  <div className="between">
                    <p className="tiny">
                      基线回答 · {baseline.data?.evaluation.agent}
                    </p>
                    <Status status={previous.status} />
                  </div>
                  <p className="muted whitespace-pre-wrap break-words mt-2">
                    {previous.output || previous.error || "—"}
                  </p>
                </div>
              ) : (
                <Empty loading={baseline.isLoading} error={baseline.error}>
                  未找到基线用例
                </Empty>
              ))}
            <div>
              <h3>断言结果</h3>
              {Object.entries(c?.expect ?? {})
                .filter(([, v]) => v != null && (!Array.isArray(v) || v.length))
                .map(([key, value]) => (
                  <div key={key} className="between mt-3">
                    <span>
                      {checks[key]}　{JSON.stringify(value)}
                    </span>
                    <span
                      className={selected.checks[key] ? "positive" : "negative"}
                    >
                      {selected.checks[key] == null
                        ? "未判定"
                        : selected.checks[key]
                          ? "通过"
                          : "失败"}
                    </span>
                  </div>
                ))}
            </div>
            <p className="muted">
              工具记录　{selected.tools.join("、") || "无"}
            </p>
          </div>
        </Modal>
      )}
      {cancel && (
        <Modal title="停止当前评测？" close={() => ask(false)}>
          <p>当前运行将被取消，已完成的用例会保留。</p>
          <div className="actions">
            <Button onClick={() => ask(false)}>返回</Button>
            <Button
              variant="danger"
              disabled={busy}
              onClick={() =>
                act(async () => {
                  await api("evaluations/" + j.id + "/cancel", "POST");
                  ask(false);
                })
              }
            >
              确认停止
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}

export function Evaluations({ id }: { id?: string }) {
  const { wid } = useApp();
  const client = useQueryClient();
  const [tab, setTab] = useState("质量分析"),
    [page, setPage] = useState(0);
  const [editing, edit] = useState<Dataset | "new" | null>(null);
  const [start, launch] = useState<{ base?: Job; initial?: string } | null>(
    null,
  );
  const [view, inspect] = useState<Dataset | null>(null);
  const query = "?workspace_id=" + enc(wid);
  const ds = useData<Dataset[]>("datasets" + query);
  const history = useData<Report[]>(
    "evaluations" + query + "&limit=21&offset=" + page * 20,
    tab === "评测历史" ? 5000 : 0,
  );
  const latest = history.data?.[0];
  const current = useData<Details>(
    "evaluations/" + enc(id || latest?.evaluation.id || ""),
    (data) => (data?.evaluation.status === "running" ? 1500 : false),
    tab === "质量分析" && !!(id || latest),
  );
  const report = current.data;
  const datasets = ds.data ?? [];
  function show(jobId: string) {
    setTab("质量分析");
    go("evaluations/" + jobId);
  }
  return (
    <>
      <Heading title="评测中心">
        <Button onClick={() => edit("new")}>
          <Plus />
          新建评测集
        </Button>
        <Button
          variant="primary"
          disabled={!datasets.length}
          onClick={() => launch({})}
        >
          <Play />
          发起评测
        </Button>
      </Heading>
      <div className="tabs">
        {["质量分析", "评测集", "评测历史"].map((t) => (
          <button
            key={t}
            className={tab === t ? "selected" : ""}
            onClick={() => {
              setTab(t);
              if (t !== "评测历史") setPage(0);
            }}
          >
            {t}
          </button>
        ))}
      </div>
      {ds.error && <Empty error={ds.error} />}
      {tab === "质量分析" &&
        (!report || current.error ? (
          <Empty
            loading={current.isLoading || history.isLoading}
            error={current.error || history.error}
          >
            {datasets.length
              ? "发起评测后可在这里查看报告"
              : "新建评测集，开始第一次评测"}
          </Empty>
        ) : report.evaluation.workspace_id !== wid ? (
          <Empty>请切换至报告所属工作区</Empty>
        ) : (
          <Results
            key={report.evaluation.id}
            report={report}
            dataset={datasets.find(
              (d) => d.id === report.evaluation.dataset_id,
            )}
            again={() => launch({ base: report.evaluation })}
          />
        ))}
      {tab === "评测集" && (
        <section className="panel">
          {datasets.map((d) => (
            <div
              key={d.id}
              className="row gap-3 flex-wrap pad border-b border-white/5"
            >
              <FileJson className="positive" />
              <div className="flex-1 min-w-44 break-words">
                <h3>
                  {d.spec.name} · v{d.version}
                </h3>
                <p className="tiny">
                  {d.spec.cases.length} 条用例 · {date(d.created_at)}　
                  {d.spec.description}
                </p>
              </div>
              <Button size="sm" onClick={() => inspect(d)}>
                查看用例
              </Button>
              <Button size="sm" onClick={() => edit(d)}>
                发布新版本
              </Button>
              <Button size="sm" onClick={() => launch({ initial: d.id })}>
                <FlaskConical />
                评测
              </Button>
            </div>
          ))}
          {!datasets.length && <Empty loading={ds.isLoading}>暂无评测集</Empty>}
        </section>
      )}
      {tab === "评测历史" && (
        <section className="panel">
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  {[
                    "评测集",
                    "Agent",
                    "创建时间",
                    "质量门禁",
                    "通过率",
                    "新增回归",
                    "",
                  ].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {history.data?.slice(0, 20).map((r) => {
                  const j = r.evaluation;
                  return (
                    <tr className="click" key={j.id} onClick={() => show(j.id)}>
                      <td>
                        <button>
                          {j.dataset_name} · v{j.dataset_version}
                        </button>
                      </td>
                      <td>
                        {j.agent} · v{j.agent_version}
                      </td>
                      <td>{date(j.created_at)}</td>
                      <td>
                        <Status status={verdict(r)} />
                      </td>
                      <td>{pct(r.summary.pass_rate)}</td>
                      <td>{r.summary.comparison?.regressions.length ?? "—"}</td>
                      <td>
                        <ArrowRight size={15} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {!history.data?.length && (
            <Empty loading={history.isLoading} error={history.error}>
              暂无评测记录
            </Empty>
          )}
          <Pager
            page={page}
            set={setPage}
            more={(history.data?.length ?? 0) > 20}
          />
        </section>
      )}
      {editing && (
        <Editor
          dataset={editing === "new" ? undefined : editing}
          close={() => edit(null)}
          saved={() => {
            edit(null);
            setTab("评测集");
            void client.invalidateQueries();
          }}
        />
      )}
      {view && (
        <Modal
          title={view.spec.name + " · v" + view.version}
          close={() => inspect(null)}
          wide
        >
          <Code data={view.spec} />
          <div className="actions">
            <Button onClick={() => saveSpec(view.spec)}>
              <Download />
              导出 JSON
            </Button>
          </div>
        </Modal>
      )}
      {start && (
        <Start
          {...start}
          datasets={datasets}
          history={history.data ?? []}
          close={() => launch(null)}
          started={(jobId) => {
            launch(null);
            show(jobId);
          }}
        />
      )}
    </>
  );
}
