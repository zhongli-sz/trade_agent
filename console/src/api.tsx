import { createContext, useContext } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
export const demo = __DEMO__;
declare const __DEMO__: boolean;
export type Agent = {
  name: string;
  version: string;
  description: string;
  provider: string | null;
  model: string | null;
  tools: string[];
  subagents: string[];
  can_start: boolean;
  entrypoint: boolean;
};
export type Workspace = { id: string; name: string };
export type Task = {
  evaluation_id: string | null;
  case_id: string | null;
  id: string;
  input: string;
  agent: string;
  parent_run_id: string | null;
  status: string;
  created_at: string;
  latest_run_id: string | null;
};
export type Usage = { input_tokens: number; output_tokens: number };
export type Span = {
  id: string;
  status: string;
  duration_ms: number | null;
  created_at: string;
};
export type Run = Span & {
  workspace_id: string;
  task_id: string;
  run_no: number;
  output: string | null;
  error: string | null;
  parent_run_id: string | null;
  root_run_id: string | null;
  waiting_reason: string | null;
  waiting_payload: {
    actions?: unknown[];
    expires_at?: string;
    resource_versions?: (string | null)[];
    renewed_reason?: string;
    interrupt_id?: string;
    operation_id?: string;
  };
  usage: Usage | null;
};
export type Step = Span & {
  name: string;
  type: string;
  sequence: number;
  depends_on: string[];
  attempts: (Span & {
    has_recording: boolean;
    attempt_no: number;
    reason: string;
    lg_task_id: string;
    usage: Usage | null;
  })[];
};
export type Trace = Span & {
  agent: string;
  steps: Step[];
  children: Trace[];
  parent_step_id: string | null;
};
export type Activity = { task: Task; run: Run | null };
export type Log = {
  sequence: number;
  event_type: string;
  created_at: string;
  payload: unknown;
  run_id: string | null;
  step_id: string | null;
};
export type Session = { id: string; title: string; archived: boolean };
export type Artifact = {
  id: string;
  name: string;
  run_id: string;
  version: number;
  sha256: string;
  size: number;
  media_type: string;
  created_at: string;
};
type Context = {
  wid: string;
  switchWorkspace: (id: string) => void;
  agents: Agent[];
  workspaces: Workspace[];
  pending: Run[];
  newTask: (agent?: string, attachment?: string) => void;
  notify: (text: string) => void;
};
export const ConsoleContext = createContext<Context>(null!);
export const useApp = () => useContext(ConsoleContext);
export const enc = encodeURIComponent;
export const go = (path: string) => {
  window.location.hash = path;
};
let token = "";
export function setToken(value: string) {
  token = value;
}
export function headers() {
  return token ? { Authorization: "Bearer " + token } : undefined;
}
export async function response(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
  requestKey?: string,
) {
  const multipart = body instanceof FormData;
  const r = await fetch("/v1/" + path, {
    method,
    signal,
    cache: "no-store",
    redirect: "error",
    headers: {
      ...headers(),
      ...(requestKey ? { "Idempotency-Key": requestKey } : {}),
      ...(multipart || body === undefined
        ? {}
        : { "Content-Type": "application/json" }),
    },
    body: multipart ? body : JSON.stringify(body),
  });
  if (!r.ok) {
    const msg = (await r.json().catch(() => ({}))).detail;
    if (r.status === 401 && !demo) window.dispatchEvent(new Event("signout"));
    throw new Error(
      r.status === 401
        ? "令牌无效，请重新连接"
        : r.status === 403
          ? "没有执行此操作的权限"
          : r.status === 404
            ? "未找到对应资源"
            : r.status === 422
              ? typeof msg === "string"
                ? msg
                : Array.isArray(msg) && msg[0]?.msg
                  ? msg[0].loc.slice(1).join(".") + " " + msg[0].msg
                  : "请检查输入内容和路径"
              : msg === "File already exists"
                ? "文件已存在，请更换路径"
                : typeof msg === "string"
                  ? msg
                  : "请求失败，状态码 " + r.status,
    );
  }
  return r;
}
export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  // A transport retry belongs to the same submission. Explicit reruns get fresh keys.
  const keyed =
    method === "POST" &&
    /^(tasks|tasks\/[^/]+\/(runs|rerun)|digital-employees\/[^/]+\/(debug|test))$/.test(
      path,
    );
  const key = keyed
    ? crypto.getRandomValues(new Uint32Array(4)).join("-")
    : undefined;
  async function send(): Promise<T> {
    const res = await response(path, method, body, signal, key);
    return res.status === 204 ? (undefined as T) : await res.json();
  }
  try {
    return await send();
  } catch (error) {
    if (!key || signal?.aborted || !(error instanceof TypeError)) throw error;
    return send();
  }
}
export function useData<T>(
  path: string,
  interval: number | ((data: T | undefined) => number | false) = 0,
  enabled = true,
) {
  return useQuery({
    queryKey: [path],
    queryFn: ({ signal }) => api<T>(path, "GET", undefined, signal),
    enabled,
    refetchInterval:
      typeof interval === "function"
        ? (q) => interval(q.state.data)
        : interval || false,
  });
}
export function useOp() {
  const client = useQueryClient();
  const { notify } = useApp();
  const op = useMutation({
    mutationFn: async (job: () => Promise<void>) => job(),
    onError: (e) => notify(e.message),
    onSettled: () => {
      void client.invalidateQueries();
    },
  });
  return { busy: op.isPending, act: op.mutate };
}
export async function createRun(
  wid: string,
  agent: string,
  input: string,
  session_id?: string,
  input_artifact_ids: string[] = [],
  budget?: { max_tokens?: number; max_seconds?: number; max_cost_usd?: string },
) {
  const task = await api<Task>("tasks", "POST", {
    workspace_id: wid,
    agent,
    input,
    session_id,
    input_artifact_ids,
    budget,
  });
  return api<Run>("tasks/" + task.id + "/runs", "POST");
}
export async function download(path: string, name: string) {
  const blob = await (await response(path)).blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}
export const fmt = (n: number) => n.toLocaleString("en-US");
export const duration = (ms: number | null) =>
  ms == null
    ? "—"
    : ms < 1000
      ? Math.round(ms) + " ms"
      : ms < 60000
        ? (ms / 1000).toFixed(2) + " s"
        : Math.floor(ms / 60000) + "m " + Math.floor((ms % 60000) / 1000) + "s";
export const date = (d: string) =>
  new Date(d).toLocaleString("sv-SE").slice(5, 19);
export const money = (n: string | null) =>
  n === null
    ? "—"
    : "$" +
      (+n).toLocaleString("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: +n < 0.01 ? 9 : 4,
      });
