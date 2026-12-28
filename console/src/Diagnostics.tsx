import { useState } from "react";
import {
  api,
  date,
  enc,
  fmt,
  go,
  money,
  useApp,
  useData,
  useOp,
  type Run,
  type Trace,
} from "./api";
import { Button, Code, Empty, Select } from "./ui";

type BudgetReport = {
  limits: {
    max_tokens: number | null;
    max_seconds: number | null;
    max_cost_usd: string | null;
  } | null;
  tokens: number;
  cost_usd: string | null;
  deadline_at: string | null;
  unconfirmed_calls: number;
};
type Replay = {
  reason: string | null;
  stopped_at: string | null;
  output: string | null;
  frames: {
    step_id: string;
    sequence: number;
    name: string;
    status: string;
    input: unknown;
    output: unknown;
  }[];
};

function Regression({ path, run }: { path: string; run: Run }) {
  const { notify } = useApp(),
    { act, busy } = useOp();
  const [expected, setExpected] = useState("");
  const [draft, setDraft] = useState("");
  const [name, setName] = useState("运行回归 " + run.id.slice(0, 8));
  return (
    <section className="panel pad fields">
      <h2>转为回归用例</h2>
      <p className="tiny">
        请提供正确答案应包含的文本。草稿只录入成功的免审批读取结果。发布前请核对脱敏内容和断言。
      </p>
      <label>
        期望包含的文本
        <input
          value={expected}
          onChange={(e) => {
            setExpected(e.target.value);
            setDraft("");
          }}
        />
      </label>
      <div className="actions">
        <Button
          disabled={busy || !expected.trim()}
          onClick={() =>
            act(async () => {
              const item = await api(path + "/eval-case", "POST", {
                expect: { contains: [expected.trim()] },
              });
              setDraft(JSON.stringify(item, null, 2));
            })
          }
        >
          生成用例草稿
        </Button>
      </div>
      {draft && (
        <>
          <label>
            评测集名称
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label>
            用例 JSON
            <textarea
              rows={12}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
          </label>
          <p className="tiny">
            发布单用例评测集。同名会创建新版本，已有版本保留。评测时会调用候选模型。
          </p>
          <div className="actions">
            <Button
              variant="primary"
              disabled={busy || !name.trim()}
              onClick={() =>
                act(async () => {
                  const item = JSON.parse(draft);
                  if (
                    item.source_run_id !== run.id ||
                    !Array.isArray(item.read_fixtures)
                  )
                    throw Error("请保留原运行 ID 和工具记录");
                  await api(
                    "datasets?workspace_id=" + enc(run.workspace_id),
                    "POST",
                    { name: name.trim(), cases: [item] },
                  );
                  notify("已发布回归评测集");
                  go("evaluations");
                })
              }
            >
              确认并发布评测集
            </Button>
          </div>
        </>
      )}
    </section>
  );
}

export function Diagnostics({
  run,
  trace,
  evaluation,
}: {
  run: Run;
  trace?: Trace;
  evaluation?: string | null;
}) {
  const path = "runs/" + enc(run.id);
  const { act, busy } = useOp();
  const [from, setFrom] = useState(""),
    [result, show] = useState<Replay>();
  const [recording, setRecording] = useState<unknown>(null);
  const ended = run.duration_ms !== null;
  const job = useData<{
    evaluation: { results: { run_id: string; status: string }[] };
  }>("evaluations/" + enc(evaluation ?? ""), 0, !!evaluation && ended);
  const missed = job.data?.evaluation.results.some(
    (row) => row.run_id === run.id && row.status !== "passed",
  );
  const budget = useData<BudgetReport>(path + "/budget", ended ? 0 : 2000);
  const b = budget.data;
  const inputs =
    trace?.steps.flatMap((step) =>
      step.attempts.filter((a) => a.has_recording).map((a) => ({ step, a })),
    ) ?? [];
  return (
    <div className="grid gap-4 min-w-0">
      <section className="panel pad">
        <h2>任务树总预算</h2>
        {b ? (
          <>
            <div className="row gap-4 flex-wrap py-3">
              <span>
                Token　{fmt(b.tokens)} /{" "}
                {b.limits?.max_tokens != null
                  ? fmt(b.limits.max_tokens)
                  : "不限"}
              </span>
              <span>
                费用　{money(b.cost_usd)} /{" "}
                {b.limits?.max_cost_usd != null
                  ? money(b.limits.max_cost_usd)
                  : "不限"}
              </span>
              <span>
                截止时间　{b.deadline_at ? date(b.deadline_at) : "不限"}
              </span>
            </div>
            <p className="tiny">
              含 {b.unconfirmed_calls}{" "}
              次尚未确认用量的预留。缺少模型单价时费用显示为 —。
            </p>
          </>
        ) : (
          <Empty loading={budget.isLoading} error={budget.error} />
        )}
      </section>
      <section className="panel pad min-w-0">
        <h2>模型输入快照</h2>
        <p className="tiny py-2">
          {inputs.length
            ? "快照可能包含业务数据，请在受信环境查看。"
            : "本次运行没有可用的模型输入快照。"}
        </p>
        <div className="row gap-2 flex-wrap">
          {inputs.map(({ step, a }) => (
            <Button
              key={a.id}
              size="sm"
              disabled={busy}
              onClick={() =>
                act(async () => {
                  setRecording(
                    await api(path + "/attempts/" + enc(a.id) + "/input"),
                  );
                })
              }
            >
              步骤 {step.sequence} · 尝试 {a.attempt_no}
            </Button>
          ))}
          {recording != null && (
            <Button size="sm" onClick={() => setRecording(null)}>
              收起快照
            </Button>
          )}
        </div>
        {recording != null && <Code data={recording} />}
      </section>
      <section className="panel pad min-w-0">
        <h2>隔离回放</h2>
        <p className="tiny py-2">
          仅使用历史记录核对执行顺序和结果。不会调用模型、工具或重新执行写入。
        </p>
        <div className="row gap-2 flex-wrap">
          <Select
            label="起始步骤"
            value={from}
            onChange={(e) => {
              setFrom(e.target.value);
              show(undefined);
            }}
          >
            <option value="">从头回放</option>
            {trace?.steps.map((s) => (
              <option value={s.id} key={s.id}>
                #{s.sequence} · {s.name}
              </option>
            ))}
          </Select>
          <Button
            variant="primary"
            disabled={!ended || busy}
            onClick={() =>
              act(async () => {
                show(
                  await api<Replay>(
                    path +
                      "/replay" +
                      (from ? "?from_step_id=" + enc(from) : ""),
                    "POST",
                  ),
                );
              })
            }
          >
            {ended ? "开始回放" : "等待运行结束"}
          </Button>
        </div>
        {result && (
          <div className="mt-3">
            <p>
              {result.reason ? "回放停止 · " + result.reason : "回放完成"} ·{" "}
              {result.frames.length} 个步骤
            </p>
            {result.frames.map((f) => (
              <details key={f.step_id} className="py-2">
                <summary>
                  #{f.sequence} · {f.name} · {f.status}
                </summary>
                <Code data={{ input: f.input, output: f.output }} />
              </details>
            ))}
            {result.output && (
              <p className="whitespace-pre-wrap break-words">{result.output}</p>
            )}
          </div>
        )}
      </section>
      {(run.status === "failed" || missed) && (
        <Regression path={path} run={run} />
      )}
    </div>
  );
}
