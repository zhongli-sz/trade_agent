import { headers } from "../api";
import { root } from "./model";

export async function readFile(
  file: File,
  mode: "document" | "invoice" | "knowledge",
  signal?: AbortSignal,
): Promise<{ text: string; amount?: string | null; ocr?: boolean }> {
  if (file.size > 4 * 1024 * 1024) throw Error("文件不能超过 4 MB");
  const ext = encodeURIComponent(file.name.split(".").pop() || "");
  const path =
    mode === "knowledge"
      ? "knowledge-text?ext=" + ext
      : "document-text?ext=" + ext + "&mode=" + mode;
  const res = await fetch("/v1/" + root + "/" + path, {
    method: "POST",
    headers: headers(),
    body: file,
    signal,
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.detail || "文件解析失败");
  return data;
}
