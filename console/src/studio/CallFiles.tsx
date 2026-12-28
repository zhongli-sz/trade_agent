import { Paperclip, X } from "lucide-react";

type Targets = Record<string, string>;
export type Selection = Record<string, File[]>;

export function fileParts(targets: Targets, files: Selection) {
  const single = Object.keys(targets).length === 1;
  return Object.entries(files).flatMap(([field, items]) =>
    items.map((file) => ({ key: single ? "files" : "files." + field, file })),
  );
}

const quote = (value: string) => "'" + value.replaceAll("'", "'\\''") + "'";

export function callCurl(
  path: string,
  body: string,
  parts: ReturnType<typeof fileParts>,
) {
  const command =
    "curl -X POST " +
    quote(location.origin + "/v1/" + path + "/invoke") +
    ' -H "Authorization: Bearer $EMPLOYEE_TOKEN"';
  if (!parts.length)
    return (
      command +
      " -H 'Content-Type: application/json' --data-binary " +
      quote(body)
    );
  return [
    command,
    "--form-string " + quote("input=" + body),
    ...parts.map(({ key, file }) => {
      const name = file.name.replaceAll("\\", "\\\\").replaceAll('"', '\\"');
      return "-F " + quote(key + '=@"./' + name + '"');
    }),
  ].join(" ");
}

export function CallFiles({
  targets,
  files,
  busy,
  change,
}: {
  targets: Targets;
  files: Selection;
  busy: boolean;
  change: (field: string, items: File[]) => void;
}) {
  return (
    <>
      {Object.entries(targets).map(([field, kind]) => {
        const invoice = kind !== "document";
        const items = files[field] ?? [];
        const label = invoice ? "上传发票" : "上传文件 · " + field;
        return (
          <div key={field} className="s-call-files">
            <label className="s-upload">
              <span className="s-inline">
                <Paperclip size={16} />
                {items.length ? "重新选择" : label}
              </span>
              <small>PDF、JPG、PNG、DOCX、TXT、MD · 每份 ≤ 4 MB</small>
              <input
                type="file"
                aria-label={label}
                accept=".pdf,.jpg,.jpeg,.png,.docx,.txt,.md"
                multiple={invoice}
                disabled={busy}
                onChange={(event) => {
                  const selected = Array.from(event.target.files ?? []);
                  event.target.value = "";
                  if (selected.length) change(field, selected);
                }}
              />
            </label>
            <small>
              {invoice
                ? "每份一张，最多 10 张。调用时自动核对票面合计与申报金额。"
                : "调用时自动提取正文，替代请求中的「" + field + "」。"}
            </small>
            {items.map((file, i) => (
              <div className="s-between" key={i}>
                <span>{file.name}</span>
                <button
                  className="s-icon"
                  disabled={busy}
                  aria-label={"移除 " + file.name}
                  onClick={() =>
                    change(
                      field,
                      items.filter((_, j) => j !== i),
                    )
                  }
                >
                  <X size={16} />
                </button>
              </div>
            ))}
          </div>
        );
      })}
    </>
  );
}
