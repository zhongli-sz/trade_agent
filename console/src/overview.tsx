import { useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  ArrowDownRight,
  ArrowUpRight,
  ArrowRight,
  CalendarDays,
  ChevronRight,
  CircleCheck,
  Coins,
  Layers,
  Plus,
  RefreshCw,
  Cpu,
} from "lucide-react";
import {
  type Activity,
  useApp,
  useData,
  go,
  date,
  fmt,
  duration,
  enc,
  money,
  api,
  type Run,
  useOp,
} from "./api";
import { Button, Select, Role, Status, Empty, colors } from "./ui";

type Bucket = {
  start: string;
  total: number;
  completed: number;
  succeeded: number;
  tokens: number;
  cost: string | null;
};
type Overview = {
  current: Bucket[];
  previous: Bucket[];
  agents: Record<string, number>;
};
const periods = { "24h": "近 24 小时", "7d": "近 7 天", "30d": "近 30 天" };
const sum = (list: Bucket[], k: keyof Bucket) =>
  list.reduce((s, b) => s + Number(b[k]), 0);
function stats(list: Bucket[]) {
  const complete = sum(list, "completed");
  return [
    sum(list, "total"),
    complete ? (sum(list, "succeeded") / complete) * 100 : null,
    sum(list, "tokens"),
    list.some((b) => b.cost == null) ? null : sum(list, "cost"),
  ];
}
const display = [
  (n: number) => fmt(n),
  (n: number) => n.toFixed(1) + "%",
  (n: number) =>
    n >= 1e6
      ? (n / 1e6).toFixed(2) + "M"
      : n > 10000
        ? (n / 1e3).toFixed(1) + "K"
        : fmt(n),
  (n: number) => (n > 1 ? "$" + n.toFixed(2) : money(String(n))),
];
function KPIs({ data }: { data: Overview }) {
  const now = stats(data.current),
    prev = stats(data.previous);
  return (
    <div className="kpis">
      {["运行总数", "运行成功率", "Token 用量", "预估成本"].map((label, i) => {
        const value = now[i],
          last = prev[i],
          diff = value != null && last ? ((value - last) / last) * 100 : null;
        const Icon = [Layers, CircleCheck, Cpu, Coins][i];
        const color = [colors[0], colors[2], colors[1], colors[3]][i];
        const points = data.current.map((b) => ({ v: stats([b])[i] }));
        return (
          <article
            key={i}
            className="panel kpi"
            title={
              i === 1
                ? "成功次数 ÷ 已结束的运行次数"
                : i === 3
                  ? "按模型报价估算，缺少报价或用量时显示 —"
                  : value?.toString()
            }
          >
            <div className="row gap-2.5 muted">
              <span
                className="metric-icon"
                style={{ color, backgroundColor: color + "18" }}
              >
                <Icon size={16} />
              </span>
              {label}
            </div>
            <strong>{value == null ? "—" : display[i](value)}</strong>
            <div className="row gap-1.5 text-xs">
              {diff !== null ? (
                <span className={"row " + (diff < 0 ? "negative" : "positive")}>
                  {diff < 0 ? (
                    <ArrowDownRight size={14} />
                  ) : (
                    <ArrowUpRight size={14} />
                  )}
                  {Math.abs(diff).toFixed(1)}%
                </span>
              ) : (
                <span>—</span>
              )}
              <span className="muted">较上期</span>
            </div>
            <div className="spark">
              <ResponsiveContainer
                initialDimension={{ width: 80, height: 40 }}
                width="100%"
                height="100%"
              >
                <AreaChart
                  data={points}
                  margin={{ left: 0, right: 1, top: 3, bottom: 1 }}
                >
                  <defs>
                    <linearGradient id={"s" + i} x1="0" x2="0" y1="0" y2="1">
                      <stop stopColor={color} stopOpacity=".27" />
                      <stop offset="100%" stopColor={color} stopOpacity="0" />
                    </linearGradient>
                  </defs>
                  <YAxis hide domain={["dataMin", "dataMax"]} />
                  <Area
                    type="monotone"
                    isAnimationActive={false}
                    dataKey="v"
                    stroke={color}
                    strokeWidth={1.7}
                    fill={"url(#s" + i + ")"}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </article>
        );
      })}
    </div>
  );
}
function Trend({ data, period }: { data: Overview; period: string }) {
  const [hidden, set] = useState<string[]>([]);
  const points = data.current.map((b, i) => ({
    label:
      period === "24h" ? date(b.start).slice(6, 11) : date(b.start).slice(0, 5),
    current: b.total,
    previous: data.previous[i].total,
  }));
  return (
    <section className="panel trend">
      <div className="panel-head">
        <h2>运行趋势</h2>
        <div className="row gap-4">
          {["current", "previous"].map((key, i) => (
            <button
              key={key}
              className={
                "row gap-2 tiny " + (hidden.includes(key) ? "opacity-40" : "")
              }
              onClick={() => set(hidden.includes(key) ? [] : [key])}
            >
              <span className={"sample line" + i} />
              {i ? "上一周期" : "当前周期"}
            </button>
          ))}
        </div>
      </div>
      <div className="plot">
        <ResponsiveContainer
          initialDimension={{ width: 80, height: 40 }}
          width="100%"
          height="100%"
        >
          <AreaChart
            data={points}
            margin={{ left: 0, top: 8, bottom: 0, right: 18 }}
          >
            <defs>
              <linearGradient id="mainFill" x1="0" x2="0" y1="0" y2="1">
                <stop stopColor={colors[0]} stopOpacity=".28" />
                <stop offset="100%" stopColor={colors[0]} stopOpacity=".012" />
              </linearGradient>
            </defs>
            <CartesianGrid
              vertical={false}
              stroke="#2a323e"
              strokeDasharray="4 4"
            />
            <XAxis
              tickLine={false}
              axisLine={false}
              tickMargin={12}
              dataKey="label"
              minTickGap={22}
              stroke="#8895a7"
              fontSize={11}
              height={34}
            />
            <YAxis
              tickLine={false}
              axisLine={false}
              allowDecimals={false}
              tickMargin={10}
              stroke="#8895a7"
              fontSize={11}
              width={39}
            />
            <Tooltip
              contentStyle={{
                background: "#202731",
                border: "1px solid #39414d",
                borderRadius: 10,
                fontSize: 12,
              }}
              cursor={{ stroke: "#4c5867" }}
            />
            <Area
              hide={hidden.includes("previous")}
              isAnimationActive={false}
              name="上一周期"
              dataKey="previous"
              type="monotone"
              stroke={colors[1]}
              strokeDasharray="5 4"
              strokeWidth={2}
              fill="none"
            />
            <Area
              hide={hidden.includes("current")}
              isAnimationActive={false}
              name="当前周期"
              dataKey="current"
              type="monotone"
              stroke={colors[0]}
              strokeWidth={2.5}
              fill="url(#mainFill)"
            />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </section>
  );
}
function Distribution({ data }: { data: Overview }) {
  const sorted = Object.entries(data.agents).sort((a, b) => b[1] - a[1]);
  const items =
    sorted.length > 5
      ? [
          ...sorted.slice(0, 4),
          ["其他", sorted.slice(4).reduce((s, x) => s + x[1], 0)] as [
            string,
            number,
          ],
        ]
      : sorted;
  const total = sum(data.current, "total");
  let offset = 0;
  return (
    <section className="panel dist">
      <div className="panel-head">
        <h2>Agent 运行分布</h2>
        <button
          className="muted"
          aria-label="查看 Agent"
          onClick={() => go("agents")}
        >
          <ArrowRight size={17} />
        </button>
      </div>
      {total ? (
        <div className="pie-wrap">
          <div className="pie">
            <svg viewBox="0 0 120 120">
              {items.map(([name, count], i) => {
                const start = offset,
                  amount = (count / total) * 100;
                offset += amount;
                return (
                  <circle
                    key={name}
                    cx="60"
                    cy="60"
                    r="50"
                    pathLength="100"
                    stroke={colors[i]}
                    strokeWidth="13"
                    fill="none"
                    strokeDasharray={
                      Math.max(amount - (items.length > 1 ? 0.82 : 0), 0.18) +
                      " 100"
                    }
                    strokeDashoffset={-start}
                    transform="rotate(-90 60 60)"
                  >
                    <title>{name + " · " + count}</title>
                  </circle>
                );
              })}
            </svg>
            <div>
              <strong>{fmt(total)}</strong>
              <span>总运行数</span>
            </div>
          </div>
          <div className="legend">
            {items.map(([name, n], i) => (
              <div
                key={name}
                className="row gap-2"
                title={name + " · " + n + " 次"}
              >
                <i style={{ background: colors[i] }} />
                <span className="truncate">{name}</span>
                <b>{((100 * n) / total).toFixed(1)}%</b>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <Empty />
      )}
    </section>
  );
}
export function ActivityTable({ rows }: { rows: Activity[] }) {
  const { act, busy } = useOp();
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {["任务名称", "Agent", "状态", "Token", "耗时", "开始时间", ""].map(
              (h) => (
                <th key={h}>{h}</th>
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ task: t, run: r }) => {
            const open = () => r && go("run/" + r.id);
            return (
              <tr key={t.id} className={r ? "click" : ""} onClick={open}>
                <td>
                  <button className="task-label" title={t.input} onClick={open}>
                    {t.evaluation_id && (
                      <span className="positive mr-2">评测</span>
                    )}
                    {t.input}
                  </button>
                </td>
                <td>
                  <div className="row gap-2">
                    <Role name={t.agent} />
                    {t.agent}
                  </div>
                </td>
                <td>
                  <Status status={r?.waiting_reason || r?.status || t.status} />
                </td>
                <td>
                  {r?.usage
                    ? fmt(r.usage.input_tokens + r.usage.output_tokens)
                    : "—"}
                </td>
                <td>{duration(r?.duration_ms ?? null)}</td>
                <td className="muted">
                  <span title={date(r?.created_at ?? t.created_at)}>
                    {date(r?.created_at ?? t.created_at)}
                  </span>
                </td>
                <td>
                  {r ? (
                    <ChevronRight className="muted" size={16} />
                  ) : (
                    <Button
                      size="sm"
                      disabled={busy}
                      onClick={() =>
                        act(async () =>
                          go(
                            "run/" +
                              (
                                await api<Run>(
                                  "tasks/" + t.id + "/runs",
                                  "POST",
                                )
                              ).id,
                          ),
                        )
                      }
                    >
                      启动
                    </Button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
export function OverviewPage() {
  const { wid, newTask } = useApp();
  const [period, set] = useState<keyof typeof periods>("24h");
  const q = useData<Overview>(
    "overview?workspace_id=" + enc(wid) + "&period=" + period,
    15000,
  );
  const activity = useData<Activity[]>(
    "activity?workspace_id=" + enc(wid) + "&limit=6",
    5000,
  );
  return (
    <>
      <div className="page-title">
        <div className="row gap-3">
          <h1>运行概览</h1>
          <span className="live">
            <i />
            实时更新
          </span>
        </div>
        <div className="row gap-2.5">
          <div className="range">
            <CalendarDays size={15} />
            <Select
              label="统计周期"
              value={period}
              onChange={(e) => set(e.target.value as keyof typeof periods)}
            >
              {Object.entries(periods).map(([k, v]) => (
                <option value={k} key={k}>
                  {v}
                </option>
              ))}
            </Select>
          </div>
          <Button
            size="icon"
            aria-label="刷新"
            className="size-9"
            onClick={() => {
              void q.refetch();
              void activity.refetch();
            }}
          >
            <RefreshCw className={q.isFetching ? "animate-spin" : ""} />
          </Button>
          <Button variant="primary" onClick={() => newTask()}>
            <Plus />
            新建任务
          </Button>
        </div>
      </div>
      {q.data ? (
        <>
          <KPIs data={q.data} />
          <div className="charts">
            <Trend data={q.data} period={period} />
            <Distribution data={q.data} />
          </div>
        </>
      ) : (
        <Empty loading={q.isLoading} error={q.error} />
      )}
      <section className="panel">
        <div className="panel-head">
          <h2>最近任务</h2>
          <button
            onClick={() => go("tasks")}
            className="row gap-1.5 tiny muted"
          >
            查看全部
            <ArrowRight size={14} />
          </button>
        </div>
        {activity.data?.length ? (
          <ActivityTable rows={activity.data} />
        ) : (
          <Empty loading={activity.isLoading} error={activity.error}>
            还没有任务，点击「新建任务」开始
          </Empty>
        )}
      </section>
    </>
  );
}
