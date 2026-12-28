import { hashKey } from "@tanstack/react-query";
import samples from "./templates.json";
import prompts from "./prompts.json";
export type Field = {
  name: string;
  value: string;
  display?: string;
  widget?: string;
  choices?: string[];
};
export type Assignment = { name: string; inputs: Field[]; outputs?: Field[] };
export type Profile = {
  knowledge?: string[];
  topic?: string;
  assignments?: Assignment[];
  criteria?: string;
  kind?: string;
  name: string;
  department: string;
  portrait: number;
  duties: string;
  boundaries: string;
  skills: string[];
  mcp_tools?: string[];
  agent_skills?: string[];
  inputs: Field[];
  outputs: Field[];
  model: string;
};
export type Employee = {
  id: string;
  revision: number;
  draft: Profile;
  release: {
    version: number;
    profile: Profile;
    systems: string[];
    attachment_fields?: Record<string, Record<string, string>>;
  } | null;
};
export type Delivery = {
  knowledge_chars?: number;
  knowledge_mode?: "okf" | "rag";
  knowledge_path?: string;
  citations?: { id: string; version: number; title: string; section: string }[];
  model: string;
  run_id: string;
  task_id: string;
  facts?: Record<string, string>;
  result: Record<string, string> | null;
  error: string | null;
  version: number | null;
  revision: number;
  source: string;
  status: string;
};
export type Catalog = {
  default_model?: string | null;
  models: Record<string, string>;
  rule_tools: Record<string, { description: string; requires: string[] }>;
  mcp_tools: Record<
    string,
    {
      name: string;
      server: string;
      version: string;
      description: string;
      parameters: string[];
      required: string[];
      reason: string;
    }
  >;
  skills: Record<
    string,
    {
      description: string;
      requires: string[];
      version: string;
      resources: number;
      reason: string;
    }
  >;
};
export const root = "digital-employees";
export const templates: Profile[] = samples.map((item) => item.draft);
export function promptTemplates(model: string): Profile[] {
  return prompts.map(({ draft }) => ({ ...draft, model }));
}
export function asPrompt(profile: Profile, model: string): Profile {
  const template = promptTemplates(model).find((t) => t.name === profile.name);
  if (
    template &&
    templates.some(
      (t) =>
        t.name === profile.name &&
        t.duties === profile.duties &&
        t.boundaries === profile.boundaries,
    ) &&
    JSON.stringify(template.inputs.map((f) => f.name)) ===
      JSON.stringify(profile.inputs.map((f) => f.name))
  ) {
    return {
      ...template,
      portrait: profile.portrait,
      department: profile.department,
      inputs: template.inputs.map((field, i) => ({
        ...field,
        value: profile.inputs[i].value,
      })),
    };
  }
  return {
    ...profile,
    model,
    skills: [],
    outputs: profile.outputs.map((f) =>
      profile.skills.some((skill) => f.value.includes("{{" + skill + "}}"))
        ? { ...f, value: "依据岗位要求提供" + f.name }
        : f,
    ),
  };
}
export const systemNames = [
  "费控系统",
  "招聘系统",
  "合同管理系统",
  "客服系统",
  "采购系统",
];
export const sameProfile = (a: Profile, b?: Profile) =>
  hashKey([a]) === hashKey([b]);
export const dirty = (e: Employee) => !sameProfile(e.draft, e.release?.profile);
export const valuesOf = (rows: Field[]) =>
  Object.fromEntries(rows.map((f) => [f.name.trim(), f.value]));
export const blank = (): Profile => ({
  name: "",
  department: "",
  portrait: 5,
  duties: "",
  boundaries: "",
  skills: [],
  model: "rules",
  inputs: [{ name: "请求内容", value: "这是一条业务请求" }],
  outputs: [{ name: "处理摘要", value: "已收到：{{请求内容}}" }],
});
export function localDrafts(): Profile[] {
  try {
    const old = JSON.parse(
      localStorage.getItem("qtrade.employee-studio.v1") || "[]",
    );
    return old
      .filter(
        (item: Employee) =>
          !samples.some(
            (s) =>
              s.id === item.id &&
              JSON.stringify({ ...item.draft, model: "rules" }) ===
                JSON.stringify(s.draft),
          ),
      )
      .map((item: Employee) => ({ ...item.draft, model: "rules" }));
  } catch {
    return [];
  }
}
