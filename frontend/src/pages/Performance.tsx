import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { PerfChart, type PerfSeries } from "../components/charts";
import { RunPicker } from "../components/RunPicker";
import { Card, ErrorBox, Loading, PageHeader, TierBadge } from "../components/ui";
import { api } from "../lib/api";
import { fmtBytes, fmtMs } from "../lib/format";
import { useSelectedRun } from "../lib/hooks";
import type { Growth, Page, TaskSummary, Tier } from "../lib/types";

interface PerfOut {
  task_key: string;
  note: string;
  series: {
    evaluation_id: string;
    candidate_key: string;
    is_reference: boolean;
    tier: Tier | null;
    growth: Growth | null;
    memory_growth: Growth | null;
    points: { size: number; status: string; median_ms: number | null; min_ms: number | null; max_ms: number | null; cv: number | null; peak_memory_bytes: number | null; output_verified: boolean | null }[];
  }[];
}

export function PerformancePage() {
  const [params, setParams] = useSearchParams();
  const { runId, setRun, runs } = useSelectedRun();
  const taskKey = params.get("task") ?? "";
  const tasks = useQuery({ queryKey: ["perf-tasks"], queryFn: () => api<Page<TaskSummary>>("/tasks?has_performance=true&page_size=100") });
  const perfTasks = (tasks.data?.items ?? []).filter((t) => t.has_performance);
  const selectedTask = taskKey || perfTasks[0]?.task_key || "";
  const perf = useQuery({
    queryKey: ["perf", runId, selectedTask],
    queryFn: () => api<PerfOut>(`/analytics/runs/${runId}/performance?task_key=${selectedTask}`),
    enabled: !!runId && !!selectedTask,
  });

  const setTask = (k: string) => {
    const next = new URLSearchParams(params);
    next.set("task", k);
    setParams(next, { replace: true });
  };

  // Color follows the candidate (stable order by candidate key), never its rank.
  const data = perf.data;
  const keys = (data?.series ?? []).filter((s) => !s.is_reference).map((s) => s.candidate_key).sort();
  const toSeries = (measure: "time" | "memory"): PerfSeries[] =>
    (data?.series ?? []).map((s) => ({
      key: s.evaluation_id,
      label: s.is_reference ? "reference" : s.candidate_key,
      isReference: s.is_reference,
      colorIndex: Math.max(0, keys.indexOf(s.candidate_key)),
      points: s.points.map((p) => ({ size: p.size, status: p.status, value: p.status === "ok" ? (measure === "time" ? p.median_ms : p.peak_memory_bytes) : null })),
    }));
  const anyMeasured = (data?.series ?? []).some((s) => s.points.some((p) => p.status === "ok"));

  return (
    <>
      <PageHeader
        title="Performance"
        subtitle="Median wall time and peak traced memory across input sizes. Growth exponents are fitted across sizes, never inferred from one measurement."
        actions={
          <>
            <label className="flex items-center gap-2 text-[13px]">
              <span className="muted">Task</span>
              <select className="input" value={selectedTask} onChange={(e) => setTask(e.target.value)}>
                {perfTasks.map((t) => (
                  <option key={t.task_key} value={t.task_key}>
                    {t.task_key} · {t.title}
                  </option>
                ))}
              </select>
            </label>
            <RunPicker runs={runs} value={runId} onChange={setRun} />
          </>
        }
      />
      {!runId ? (
        <Card>
          <p className="muted">No completed benchmark run yet.</p>
        </Card>
      ) : perf.isLoading || tasks.isLoading ? (
        <Loading />
      ) : perf.error ? (
        <ErrorBox error={perf.error} />
      ) : !anyMeasured ? (
        <Card>
          <p className="muted">This run has no performance measurements for {selectedTask}. The task may not have been included, or the run was queued without performance.</p>
        </Card>
      ) : (
        <div className="space-y-4">
          <div className="grid gap-4 2xl:grid-cols-2">
            <PerfChart title={`Median time · ${selectedTask}`} series={toSeries("time")} unit="median time" format={fmtMs} note="Log-log axes. Dashed gray line = reference implementation." />
            <PerfChart title={`Peak memory · ${selectedTask}`} series={toSeries("memory")} unit="peak memory" format={fmtBytes} note="tracemalloc peak during the call; excludes interpreter baseline." />
          </div>
          <Card title="Growth estimates">
            <table className="data text-[13px]">
              <thead>
                <tr>
                  <th>Candidate</th>
                  <th>Tier</th>
                  <th>Time growth</th>
                  <th className="num">slope</th>
                  <th className="num">R²</th>
                  <th>Memory growth</th>
                  <th className="num">max CV</th>
                  <th>Caveats</th>
                </tr>
              </thead>
              <tbody>
                {data!.series.map((s) => {
                  const cvs = s.points.map((p) => p.cv).filter((v): v is number => v !== null);
                  return (
                    <tr key={s.evaluation_id}>
                      <td className="mono">{s.is_reference ? "reference" : s.candidate_key}</td>
                      <td>{s.is_reference ? <span className="muted">—</span> : <TierBadge tier={s.tier} />}</td>
                      <td>{s.growth?.label ?? "—"}</td>
                      <td className="num">{s.growth ? s.growth.exponent.toFixed(2) : "—"}</td>
                      <td className="num">{s.growth ? s.growth.r_squared.toFixed(3) : "—"}</td>
                      <td>{s.memory_growth?.label ?? "—"}</td>
                      <td className="num">{cvs.length ? `${(Math.max(...cvs) * 100).toFixed(1)}%` : "—"}</td>
                      <td className="muted text-[12px]">{s.growth?.caveats.join(" ") ?? ""}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <p className="muted mt-2 text-[12px]">{data!.note} Slope is the least-squares exponent k in time ∝ n^k over the measured sizes; it describes this run, not a proof of asymptotic complexity.</p>
          </Card>
        </div>
      )}
    </>
  );
}
