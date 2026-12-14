// Charts follow the dataviz method: categorical slots in fixed order (color follows the
// entity, never its rank), status colors only for tiers (always with labels), one axis
// per chart, thin marks, recessive grid, hover tooltips, and a table view for every chart.
import { useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Tier } from "../lib/types";
import { TIERS, tierColor, tierLabel } from "./ui";

export const SERIES = Array.from({ length: 8 }, (_, i) => `var(--series-${i + 1})`);
const AXIS = { stroke: "var(--border)", tick: { fill: "var(--text-secondary)", fontSize: 12 } };
const TOOLTIP = {
  contentStyle: { background: "var(--surface-1)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12, color: "var(--text-primary)" },
  labelStyle: { color: "var(--text-primary)", fontWeight: 600 },
  itemStyle: { color: "var(--text-primary)" },
};

export function ChartFrame({ title, table, children, note }: { title: ReactNode; table: ReactNode; children: ReactNode; note?: ReactNode }) {
  const [showTable, setShowTable] = useState(false);
  return (
    <section className="card p-4">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold">{title}</h2>
        <button className="btn text-[12px]" onClick={() => setShowTable((v) => !v)} aria-pressed={showTable}>
          {showTable ? "Show chart" : "Show table"}
        </button>
      </div>
      {showTable ? <div className="overflow-auto">{table}</div> : children}
      {note && <div className="muted mt-2 text-[12px]">{note}</div>}
    </section>
  );
}

/** Horizontal stacked bars: one row per group, segments = tiers. */
export function TierStackChart({ rows }: { rows: { group: string; counts: Partial<Record<Tier, number>> }[] }) {
  const data = rows.map((r) => ({ group: r.group, ...Object.fromEntries(TIERS.map((t) => [t, r.counts[t] ?? 0])) }));
  const present = TIERS.filter((t) => data.some((d) => (d as any)[t] > 0));
  return (
    <ChartFrame
      title="Tier by candidate kind"
      note="Kinds are the labels assigned by the dataset authors. A flawed candidate is detected when it is not in the all-passed tier."
      table={
        <table className="data">
          <thead>
            <tr>
              <th>Kind</th>
              {TIERS.map((t) => (
                <th key={t} className="num">
                  {tierLabel(t)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.group}>
                <td>{d.group}</td>
                {TIERS.map((t) => (
                  <td key={t} className="num">
                    {(d as any)[t]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      }
    >
      <ResponsiveContainer width="100%" height={Math.max(160, 44 * data.length + 50)}>
        <BarChart data={data} layout="vertical" margin={{ left: 8, right: 16, top: 4, bottom: 4 }} barCategoryGap={10}>
          <CartesianGrid horizontal={false} stroke="var(--grid)" />
          <XAxis type="number" allowDecimals={false} {...AXIS} />
          <YAxis type="category" dataKey="group" width={150} {...AXIS} />
          <Tooltip {...TOOLTIP} cursor={{ fill: "var(--surface-2)" }} formatter={(v, name) => [String(v), tierLabel(name as Tier)]} />
          <Legend formatter={(v: string) => <span style={{ color: "var(--text-primary)" }}>{tierLabel(v as Tier)}</span>} />
          {present.map((t, i) => (
            <Bar
              key={t}
              dataKey={t}
              name={t}
              stackId="tier"
              fill={tierColor(t)}
              stroke="var(--surface-1)"
              strokeWidth={2}
              radius={i === present.length - 1 ? [0, 4, 4, 0] : 0}
            />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </ChartFrame>
  );
}

/** Single-series bars for a 0..1 rate per category. */
export function RateBarChart({ title, rows, note }: { title: string; rows: { label: string; value: number | null }[]; note?: string }) {
  const data = rows.map((r) => ({ label: r.label, value: r.value === null ? null : Math.round(r.value * 1000) / 10 }));
  return (
    <ChartFrame
      title={title}
      note={note}
      table={
        <table className="data">
          <thead>
            <tr>
              <th>Category</th>
              <th className="num">Rate</th>
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.label}>
                <td>{d.label}</td>
                <td className="num">{d.value === null ? "—" : `${d.value}%`}</td>
              </tr>
            ))}
          </tbody>
        </table>
      }
    >
      <ResponsiveContainer width="100%" height={240}>
        <BarChart data={data} margin={{ left: 0, right: 8, top: 18, bottom: 4 }} barCategoryGap="28%">
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey="label" {...AXIS} interval={0} tickFormatter={(v: string) => v.replace(/_/g, " ")} />
          <YAxis domain={[0, 100]} unit="%" width={44} {...AXIS} />
          <Tooltip {...TOOLTIP} cursor={{ fill: "var(--surface-2)" }} formatter={(v) => [`${v}%`, "rate"]} />
          <Bar dataKey="value" fill="var(--seq-2)" radius={[4, 4, 0, 0]} maxBarSize={56}>
            <LabelList dataKey="value" position="top" formatter={(v: any) => (v === null ? "" : `${v}%`)} style={{ fill: "var(--text-primary)", fontSize: 12 }} />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </ChartFrame>
  );
}

export interface PerfSeries {
  key: string;
  label: string;
  isReference: boolean;
  colorIndex: number;
  points: { size: number; value: number | null; status: string }[];
}

/** Log-log line chart of a measure (time or memory) against input size. */
export function PerfChart({ title, series, unit, format, note }: { title: string; series: PerfSeries[]; unit: string; format: (v: number) => string; note?: ReactNode }) {
  const sizes = [...new Set(series.flatMap((s) => s.points.map((p) => p.size)))].sort((a, b) => a - b);
  const data = sizes.map((size) => {
    const row: Record<string, number | null> = { size };
    for (const s of series) {
      const p = s.points.find((q) => q.size === size);
      row[s.key] = p && p.value !== null && p.value > 0 ? p.value : null;
    }
    return row;
  });
  const values = data.flatMap((row) => series.map((s) => row[s.key])).filter((v): v is number => v !== null && v > 0);
  const lo = values.length ? Math.floor(Math.log10(Math.min(...values))) : 0;
  const hi = values.length ? Math.ceil(Math.log10(Math.max(...values))) : 1;
  const yTicks = Array.from({ length: Math.max(1, hi - lo) + 1 }, (_, i) => 10 ** (lo + i));
  const colorOf = (s: PerfSeries) => (s.isReference ? "var(--text-secondary)" : SERIES[s.colorIndex % SERIES.length]);
  return (
    <ChartFrame
      title={title}
      note={note}
      table={
        <table className="data">
          <thead>
            <tr>
              <th>Candidate</th>
              {sizes.map((n) => (
                <th key={n} className="num">
                  n={n.toLocaleString()}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {series.map((s) => (
              <tr key={s.key}>
                <td className="mono">{s.label}</td>
                {sizes.map((n) => {
                  const p = s.points.find((q) => q.size === n);
                  return (
                    <td key={n} className="num">
                      {!p ? "—" : p.value !== null ? format(p.value) : p.status}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      }
    >
      <ResponsiveContainer width="100%" height={320}>
        <LineChart data={data} margin={{ left: 8, right: 24, top: 8, bottom: 8 }}>
          <CartesianGrid stroke="var(--grid)" />
          <XAxis dataKey="size" scale="log" type="number" domain={["dataMin", "dataMax"]} ticks={sizes} tickFormatter={(v: number) => v.toLocaleString()} {...AXIS} />
          <YAxis scale="log" type="number" domain={[yTicks[0], yTicks[yTicks.length - 1]]} ticks={yTicks} allowDataOverflow tickFormatter={(v: number) => format(v)} width={78} {...AXIS} label={{ value: unit, angle: -90, position: "insideLeft", fill: "var(--text-secondary)", fontSize: 12 }} />
          <Tooltip
            {...TOOLTIP}
            labelFormatter={(v) => `n = ${Number(v).toLocaleString()}`}
            formatter={(v, name) => [v === null || v === undefined ? "no measurement" : format(Number(v)), series.find((s) => s.key === name)?.label ?? String(name)]}
          />
          <Legend formatter={(v: string) => <span className="mono" style={{ color: "var(--text-primary)" }}>{series.find((s) => s.key === v)?.label ?? v}</span>} />
          {series.map((s) => (
            <Line
              key={s.key}
              dataKey={s.key}
              stroke={colorOf(s)}
              strokeWidth={2}
              strokeDasharray={s.isReference ? "6 4" : undefined}
              dot={{ r: 4, strokeWidth: 2, stroke: "var(--surface-1)", fill: colorOf(s) }}
              activeDot={{ r: 5, strokeWidth: 2, stroke: "var(--surface-1)" }}
              connectNulls={false}
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </ChartFrame>
  );
}

export function ComponentBars({ components }: { components: Record<string, number | null> }) {
  const data = Object.entries(components).map(([k, v]) => ({ label: k.replace(/_/g, " "), value: v }));
  return (
    <ResponsiveContainer width="100%" height={200}>
      <BarChart data={data} layout="vertical" margin={{ left: 8, right: 36, top: 0, bottom: 0 }}>
        <XAxis type="number" domain={[0, 100]} hide />
        <YAxis type="category" dataKey="label" width={110} {...AXIS} />
        <Tooltip {...TOOLTIP} cursor={{ fill: "var(--surface-2)" }} formatter={(v) => [v === null ? "no evidence" : `${Number(v).toFixed(1)} / 100`, "score"]} />
        <Bar dataKey="value" radius={[0, 4, 4, 0]} maxBarSize={14} background={{ fill: "var(--grid)", radius: 4 }}>
          {data.map((d) => (
            <Cell key={d.label} fill="var(--seq-2)" />
          ))}
          <LabelList dataKey="value" position="right" formatter={(v: any) => (v === null || v === undefined ? "n/a" : Number(v).toFixed(0))} style={{ fill: "var(--text-primary)", fontSize: 12 }} />
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}
