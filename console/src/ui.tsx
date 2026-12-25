import { type ReactNode, type ComponentProps } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { twMerge } from "tailwind-merge";
import { clsx } from "clsx";
import {
  X,
  ChartNoAxesCombined,
  ScanSearch,
  ShieldCheck,
  FileText,
  Network,
  Bot,
  Inbox,
  LoaderCircle,
  AlertCircle,
  ChevronDown,
} from "lucide-react";

const variants = cva(
  "btn inline-flex items-center justify-center gap-2 rounded-lg transition-colors disabled:opacity-40 disabled:pointer-events-none",
  {
    variants: {
      variant: {
        primary: "primary",
        outline: "outline-btn",
        ghost: "ghost",
        danger: "danger",
      },
      size: { default: "h-9 px-3.5", sm: "h-8 px-3 text-xs", icon: "w-8 h-8" },
    },
    defaultVariants: { variant: "outline", size: "default" },
  },
);
export function Button({
  asChild,
  variant,
  size,
  className,
  ...props
}: ComponentProps<"button"> &
  VariantProps<typeof variants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : "button";
  return (
    <Comp
      className={twMerge(clsx(variants({ variant, size }), className))}
      {...props}
    />
  );
}
export function IconButton({
  label,
  children,
  ...props
}: ComponentProps<"button"> & { label: string }) {
  return (
    <Button
      variant="ghost"
      size="icon"
      title={label}
      aria-label={label}
      {...props}
    >
      {children}
    </Button>
  );
}
export function Modal({
  title,
  close,
  children,
  wide = false,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <Dialog.Root open onOpenChange={(open) => !open && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="shade" />
        <Dialog.Content
          aria-describedby={undefined}
          className={"modal " + (wide ? "wide" : "")}
        >
          <div className="row between mb-5">
            <Dialog.Title className="text-lg font-semibold">
              {title}
            </Dialog.Title>
            <Dialog.Close asChild>
              <Button variant="ghost" size="icon" aria-label="关闭">
                <X />
              </Button>
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
export function Select({
  label,
  children,
  ...props
}: ComponentProps<"select"> & { label: string }) {
  return (
    <div className="select">
      <select aria-label={label} {...props}>
        {children}
      </select>
      <ChevronDown size={14} />
    </div>
  );
}
export const colors = [
  "#35d4be",
  "#9183ff",
  "#529bf5",
  "#f5b966",
  "#eb81ad",
  "#68c5ec",
];
const roles = ["Researcher", "Analyst", "RiskGuard", "Reporter", "Supervisor"];
export function Role({
  name,
  large = false,
}: {
  name: string;
  large?: boolean;
}) {
  const idx = roles.indexOf(name);
  const Icon =
    [ScanSearch, ChartNoAxesCombined, ShieldCheck, FileText, Network][idx] ??
    Bot;
  const color = colors[idx < 0 ? name.length % 6 : idx];
  return (
    <span
      className={"role " + (large ? "large" : "")}
      style={{ color, background: color + "1b" }}
    >
      <Icon size={large ? 21 : 15} />
    </span>
  );
}
export const statuses: Record<string, string> = {
  passed: "通过",
  error: "执行异常",
  completed: "已完成",
  created: "未启动",
  queued: "排队中",
  active: "执行中",
  running: "运行中",
  succeeded: "已成功",
  failed: "已失败",
  cancelled: "已取消",
  cancelling: "取消中",
  waiting: "等待中",
  approval: "待审批",
  subagent: "等待子任务",
  reconciliation: "待对账",
  interrupted: "已中断",
  pending: "待执行",
  retrying: "重试中",
  unknown: "未知",
  timed_out: "超时",
};
export function Status({ status }: { status: string }) {
  return (
    <span className={"status " + status}>
      <i />
      {statuses[status] ?? status}
    </span>
  );
}
export function Empty({
  children = "暂无数据",
  loading = false,
  error,
}: {
  children?: ReactNode;
  loading?: boolean;
  error?: Error | null;
}) {
  return (
    <div className="empty">
      {loading ? (
        <LoaderCircle className="animate-spin" />
      ) : error ? (
        <AlertCircle />
      ) : (
        <Inbox />
      )}
      {loading ? "正在加载…" : (error?.message ?? children)}
    </div>
  );
}
export function Heading({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="page-title">
      <h1>{title}</h1>
      <div className="row gap-2 flex-wrap">{children}</div>
    </div>
  );
}
export function Code({ data }: { data: unknown }) {
  return <pre>{JSON.stringify(data, null, 2)}</pre>;
}
export function Pager({
  page,
  set,
  more,
}: {
  page: number;
  set: (p: number) => void;
  more: boolean;
}) {
  return !page && !more ? null : (
    <div className="row justify-end gap-3 p-4 muted">
      <Button size="sm" disabled={!page} onClick={() => set(page - 1)}>
        上一页
      </Button>
      第 {page + 1} 页
      <Button size="sm" disabled={!more} onClick={() => set(page + 1)}>
        下一页
      </Button>
    </div>
  );
}
