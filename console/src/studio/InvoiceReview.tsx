import { useState } from "react";

export type Invoice = {
  name: string;
  text: string;
  amount?: string | null;
  ocr?: boolean;
};

export function InvoiceReview({
  invoices,
  totalOnly,
  label,
  close,
}: {
  invoices: Invoice[];
  totalOnly: boolean;
  label: string;
  close: (value?: string) => void;
}) {
  const [values, set] = useState(invoices.map((item) => item.amount ?? ""));
  const valid = values.every((v) => /^\d{1,10}(\.\d{1,2})?$/.test(v));
  // Each amount is bounded to ten integral digits. Add integer cents, never floats.
  const cents = valid
    ? values.reduce((sum, v) => {
        const [units, fraction = ""] = v.split(".");
        return sum + Number(units) * 100 + Number(fraction.padEnd(2, "0"));
      }, 0)
    : 0;
  const total =
    Math.floor(cents / 100) + "." + String(cents % 100).padStart(2, "0");
  const overflow = totalOnly && cents >= 1_000_000_000_000;
  return (
    <div className="s-invoice">
      <b>核对价税合计（元）</b>
      <small>
        请对照原票检查金额和重复票据。仅将确认的金额写入「{label}」。
      </small>
      {invoices.map((item, index) => (
        <div key={index}>
          <label>
            {item.name}
            {item.ocr && " · OCR"}
            <input
              aria-label={"含税金额 · " + item.name}
              inputMode="decimal"
              placeholder="未识别到唯一金额，请手填"
              value={values[index]}
              onChange={(e) =>
                set(values.map((v, i) => (i === index ? e.target.value : v)))
              }
            />
          </label>
          <details>
            <summary>查看识别正文</summary>
            <p>{item.text}</p>
          </details>
        </div>
      ))}
      <b>
        {overflow
          ? "合计金额超出限制"
          : valid
            ? "合计 " + total + " 元"
            : "每张发票请填写一笔非负金额，最多两位小数"}
      </b>
      <div className="s-inline">
        <button
          className="s-btn blue"
          disabled={!valid || overflow}
          onClick={() => close(totalOnly ? total : values.join(", "))}
        >
          {totalOnly ? "填入合计" : "填入明细"}
        </button>
        <button className="s-accent" onClick={() => close()}>
          取消
        </button>
      </div>
    </div>
  );
}
