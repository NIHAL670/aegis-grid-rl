import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, ComposedChart, ErrorBar, Legend, Line, ReferenceLine,
  ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis,
} from "recharts";
import type { Aggregate, Frame } from "@/lib/types";
import { money } from "@/lib/format";

const grid = <CartesianGrid strokeDasharray="3 3" stroke="hsl(220 20% 20%)" />;
const tip = { contentStyle: { background: "hsl(222 30% 10%)", border: "1px solid hsl(220 20% 20%)", fontSize: 12 } };
const axis = { stroke: "hsl(215 18% 55%)", fontSize: 11 };

export function SystemChart({ frames, cursor, height = 220 }: { frames: Frame[]; cursor?: number; height?: number }) {
  const data = frames.filter((f) => f.step !== null).map((f) => ({
    t: f.t, load: f.load_total, gen: f.gen_total, forecast: f.forecast_next, unserved: f.unserved ?? 0, shed: f.shed ?? 0,
  }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <ComposedChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        {grid}
        <XAxis dataKey="t" {...axis} />
        <YAxis {...axis} width={48} />
        <Tooltip {...tip} />
        <Legend wrapperStyle={{ fontSize: 11 }} />
        <Area type="monotone" dataKey="unserved" name="Unserved MW" fill="#ef4444" stroke="#ef4444" fillOpacity={0.35} isAnimationActive={false} />
        <Area type="monotone" dataKey="shed" name="Shed MW" fill="#f59e0b" stroke="#f59e0b" fillOpacity={0.3} isAnimationActive={false} />
        <Line type="monotone" dataKey="load" name="Served load MW" stroke="#38bdf8" dot={false} strokeWidth={2} isAnimationActive={false} />
        <Line type="monotone" dataKey="gen" name="Generation MW" stroke="#22c55e" dot={false} strokeWidth={1.5} isAnimationActive={false} />
        <Line type="monotone" dataKey="forecast" name="Next-hour forecast" stroke="#a78bfa" dot={false} strokeDasharray="4 3" isAnimationActive={false} />
        {cursor !== undefined && <ReferenceLine x={cursor} stroke="#f8fafc" strokeDasharray="2 2" />}
      </ComposedChart>
    </ResponsiveContainer>
  );
}

export function CostChart({ frames, cursor, height = 200 }: { frames: Frame[]; cursor?: number; height?: number }) {
  const data = frames.filter((f) => f.step !== null).map((f) => ({
    t: f.t, step: f.reward !== null ? -(f.reward as number) : 0, total: f.cost_total,
  }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        {grid}
        <XAxis dataKey="t" {...axis} />
        <YAxis {...axis} width={56} tickFormatter={(v) => money(v, 0)} />
        <Tooltip {...tip} formatter={(v: number) => money(v, 2)} />
        <Area type="monotone" dataKey="total" name="Cumulative cost" stroke="#f43f5e" fill="#f43f5e" fillOpacity={0.15} isAnimationActive={false} />
        {cursor !== undefined && <ReferenceLine x={cursor} stroke="#f8fafc" strokeDasharray="2 2" />}
      </AreaChart>
    </ResponsiveContainer>
  );
}

export function IqmBarChart({ rows, height = 260 }: { rows: Aggregate[]; height?: number }) {
  const data = rows.filter((r) => r.iqm_score !== null && (r.iqm_score as number) < 0).map((r) => ({
    name: r.family ? `${r.agent} · ${r.family}` : r.agent,
    cost: -(r.iqm_score as number),
    err: r.iqm_ci[0] !== null && r.iqm_ci[1] !== null ? [(r.iqm_score as number) - (r.iqm_ci[1] as number), (r.iqm_ci[0] as number) - (r.iqm_score as number)].map((x) => Math.abs(x)) : [0, 0],
  }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 8, right: 12, left: 8, bottom: 40 }}>
        {grid}
        <XAxis dataKey="name" {...axis} angle={-25} textAnchor="end" interval={0} height={60} />
        <YAxis {...axis} width={64} scale="log" domain={["auto", "auto"]} allowDataOverflow tickFormatter={(v) => money(v, 0)} />
        <Tooltip {...tip} formatter={(v: number) => money(v, 2)} />
        <Bar dataKey="cost" name="IQM episode cost (log scale, lower is better)" fill="#38bdf8" isAnimationActive={false}>
          <ErrorBar dataKey="err" width={4} stroke="#f8fafc" />
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

export function TradeoffScatter({ rows, height = 260 }: { rows: Aggregate[]; height?: number }) {
  const data = rows.filter((r) => r.mean_cost !== null).map((r) => ({
    name: `${r.agent} · ${r.family}`, cost: r.mean_cost, unserved: r.unserved_pct ?? 0, n: r.n,
  }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <ScatterChart margin={{ top: 8, right: 16, left: 8, bottom: 8 }}>
        {grid}
        <XAxis type="number" dataKey="cost" name="Mean cost" {...axis} tickFormatter={(v) => money(v, 0)} />
        <YAxis type="number" dataKey="unserved" name="Unserved %" unit="%" {...axis} width={48} />
        <ZAxis type="number" dataKey="n" range={[60, 260]} />
        <Tooltip {...tip} formatter={(v: number, k: string) => (k === "Mean cost" ? money(v, 2) : v.toFixed?.(2) ?? v)} labelFormatter={() => ""} />
        <Scatter data={data} fill="#a78bfa" isAnimationActive={false} />
      </ScatterChart>
    </ResponsiveContainer>
  );
}

export function RewardTrace({ rewards, height = 160 }: { rewards: number[]; height?: number }) {
  const data = rewards.map((r, i) => ({ t: i, cost: -r }));
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={data} margin={{ top: 4, right: 12, left: 0, bottom: 0 }}>
        {grid}
        <XAxis dataKey="t" {...axis} />
        <YAxis {...axis} width={56} tickFormatter={(v) => money(v, 0)} />
        <Tooltip {...tip} formatter={(v: number) => money(v, 2)} />
        <Area dataKey="cost" name="Oracle step cost" stroke="#22c55e" fill="#22c55e" fillOpacity={0.2} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  );
}
