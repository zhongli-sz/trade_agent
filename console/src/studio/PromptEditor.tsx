import { useState, useEffect, useRef } from "react";
import { FileUp, Sparkles } from "lucide-react";
import { readFile } from "./documents";
import { InvoiceReview, type Invoice } from "./InvoiceReview";
import { Sources } from "./Knowledge";
import { type Profile, type Catalog, type Field } from "./model";

export function PromptEditor({
  p,
  models,
  change,
}: {
  p: Profile;
  models: Catalog["models"];
  change: (patch: Partial<Profile>) => void;
}) {
  const scorecard = p.kind === "scorecard";
  const separate = scorecard && p.criteria !== undefined;
  return (
    <>
      <div className="s-between">
        <h2 className="s-inline">
          <Sparkles size={18} className="s-accent" />
          岗位 Prompt
        </h2>
        <small>
          {p.assignments?.length
            ? `${p.assignments.length + 1} 项职责`
            : scorecard
              ? "评分报告"
              : "结构化交付"}
        </small>
      </div>
      <label>
        执行模型
        <select
          value={p.model}
          onChange={(e) => change({ model: e.target.value })}
        >
          {!models[p.model] && (
            <option value={p.model} disabled>
              {p.model} · 当前不可用
            </option>
          )}
          {Object.entries(models)
            .filter(([key]) => key !== "rules")
            .map(([key, value]) => (
              <option key={key} value={key}>
                {value}
              </option>
            ))}
        </select>
      </label>
      {p.model === "jev" && (
        <small>
          本地 Tiny-Jev 只做分类。请在「高级 ·
          输入与交付」为每个判断填写至少两个选项。置信度不足时需人工复核。
        </small>
      )}
      {p.model === "codex" && (
        <small>
          使用本机 Codex CLI 登录。输入将发送至模型服务，消耗账号额度。
        </small>
      )}
      <label>
        <span>{scorecard && !separate ? "评分规则" : "工作要求"}</span>
        <textarea
          className={separate ? "s-prompt s-shared" : "s-prompt"}
          rows={separate ? 6 : scorecard ? 18 : p.knowledge?.length ? 8 : 14}
          value={p.duties}
          maxLength={16384}
          placeholder="用文字描述岗位职责、判断条件和交付要求…"
          onChange={(ev) => change({ duties: ev.target.value })}
        />
      </label>
      {separate && (
        <details className="s-advanced">
          <summary>{p.topic || "默认事项"} · 评分规则</summary>
          <div className="s-stack">
            <textarea
              aria-label="评分规则"
              className="s-prompt"
              rows={16}
              maxLength={16384}
              value={p.criteria}
              onChange={(ev) => change({ criteria: ev.target.value })}
            />
            <small>
              仅用于{p.topic || "默认事项"}。各项满分合计 100
              分，门槛写成「软匹配低于 70% 不推荐」。
            </small>
          </div>
        </details>
      )}
      <Sources p={p} change={change} />
      {separate ? null : scorecard ? (
        <small>
          直接修改硬性条件、评分项和门槛。各项满分合计 100
          分，门槛写成「软匹配低于 70% 不推荐」。证据不充分时交由人工复核。
        </small>
      ) : (
        <details className="s-advanced">
          <summary>写作提示 · 可用字段和精确计算</summary>
          <div className="s-stack">
            <small>
              可直接用文字描述职责、标准、例外和输出要求。涉及精确数字时，可在
              Prompt 中按行选用以下格式。
            </small>
            <div className="s-tags">
              {p.inputs.map((f, i) => (
                <span key={i}>{f.name}</span>
              ))}
            </div>
            <pre>
              取值：单价（分类）= A=20；B=30{"\n"}计算：总额 = 单价 × 数量{"\n"}
              约束：总额 &gt; 100 则 结论 = 复核
            </pre>
            <small>
              数字明细用逗号分隔，可写「计算：总额 =
              求和（明细）」。字段名需与输入和交付一致。约束命中后会固定对应字段，其他判断由模型执行。取值没有匹配项时停止审核。
            </small>
          </div>
        </details>
      )}
      <details className="s-advanced" open={!p.name || !p.department}>
        <summary>岗位信息</summary>
        <div className="s-stack">
          <div className="s-pair">
            <label>
              员工名称
              <input
                maxLength={32}
                value={p.name}
                onChange={(e) => change({ name: e.target.value })}
              />
            </label>
            <label>
              所属部门
              <input
                maxLength={25}
                value={p.department}
                onChange={(e) => change({ department: e.target.value })}
              />
            </label>
          </div>
        </div>
      </details>
      {!models[p.model] && (
        <p className="s-error">该岗位需要服务端启用模型，当前暂不可用。</p>
      )}
    </>
  );
}

export function PromptInputs({
  fields,
  setPending,
  set,
  busy,
  clear,
}: {
  fields: Field[];
  setPending: (pending: boolean) => void;
  set: (rows: Field[]) => void;
  busy: boolean;
  clear: () => void;
}) {
  const initial = useRef(fields);
  const [loading, load] = useState(-1);
  const [review, setReview] = useState<{
    index: number;
    invoices: Invoice[];
  } | null>(null);
  const [files, name] = useState<Record<number, string>>({});
  const [error, fail] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  function replace(index: number, value: string) {
    set(fields.map((f, i) => (index === i ? { ...f, value } : f)));
    clear();
  }
  async function upload(selected: File[], index: number, invoice: boolean) {
    fail("");
    clear();
    if (selected.length > 10) {
      fail("一次最多上传 10 张发票。");
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    load(index);
    setPending(true);
    const invoices: Invoice[] = [];
    try {
      for (const file of selected) {
        const data = await readFile(
          file,
          invoice ? "invoice" : "document",
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (invoice) {
          invoices.push({ ...data, name: file.name });
        } else {
          replace(index, data.text);
          name((old) => ({
            ...old,
            [index]: file.name + (data.ocr ? " · OCR，请核对正文" : ""),
          }));
        }
      }
      if (invoice) setReview({ index, invoices });
      else setPending(false);
    } catch (e) {
      if (!controller.signal.aborted) {
        fail(
          selected[invoices.length].name +
            "：" +
            (e as Error).message +
            " 已保留原值。",
        );
        setPending(false);
      }
    } finally {
      load(-1);
    }
  }
  return (
    <>
      {fields.map((f, i) => {
        const doc = f.widget === "document";
        const invoice = f.widget === "invoice" || f.widget === "invoice_total";
        const long =
          doc ||
          f.widget === "multiline" ||
          (!f.widget && (initial.current[i]?.value.length ?? 0) > 30);
        const Input = long ? "textarea" : "input";
        const label = f.display || f.name || "未命名字段";
        const disabled = busy || loading >= 0 || !!review;
        return (
          <div
            className={(long || invoice ? "s-wide " : "") + "s-prompt-field"}
            key={i}
          >
            {(doc || invoice) && (
              <label className="s-upload">
                <span className="s-inline">
                  <FileUp size={16} />
                  {loading === i
                    ? "正在解析…"
                    : files[i] ||
                      (invoice ? "上传发票 · " : "上传文件 · ") + label}
                </span>
                <small>PDF、JPG、PNG、DOCX、TXT、MD · 每份 ≤ 4 MB</small>
                {invoice && <small>每份一张发票，可多选，最多 10 张</small>}
                <input
                  aria-label={(invoice ? "上传发票 · " : "上传文件 · ") + label}
                  disabled={disabled}
                  type="file"
                  multiple={invoice}
                  accept=".pdf,.docx,.txt,.md,.jpg,.jpeg,.png"
                  onChange={(e) => {
                    const selected = Array.from(e.target.files ?? []);
                    e.target.value = "";
                    if (selected.length) void upload(selected, i, invoice);
                  }}
                />
              </label>
            )}
            {review?.index === i && (
              <InvoiceReview
                invoices={review.invoices}
                totalOnly={f.widget === "invoice_total"}
                label={label}
                close={(value) => {
                  if (value !== undefined) replace(i, value);
                  setReview(null);
                  setPending(false);
                }}
              />
            )}
            <label>
              {label}
              <Input
                disabled={disabled}
                rows={doc ? 6 : 4}
                value={f.value}
                maxLength={16000}
                onChange={(ev) => {
                  fail("");
                  replace(i, ev.target.value);
                }}
              />
            </label>
          </div>
        );
      })}
      {error && (
        <p className="s-error s-wide" role="alert">
          {error}
        </p>
      )}
    </>
  );
}
export function ScoreResult({ data }: { data: Record<string, string> }) {
  const label =
    data.advice === "RECOMMEND"
      ? "建议推荐"
      : data.advice === "REVIEW"
        ? "待人工核实"
        : "未达门槛";
  return (
    <div role="status" className={"s-result s-score " + data.advice}>
      <h2 className="s-between">
        {label}
        <strong>软匹配度 {data.score}%</strong>
      </h2>
      <p>
        {data.evidence} · 推荐门槛 {data.threshold}%
      </p>
      <b>硬性条件</b>
      <p>{data.hard}</p>
      <b>软匹配明细</b>
      <p>{data.soft}</p>
      <b>建议追问</b>
      <p>{data.question}</p>
    </div>
  );
}
