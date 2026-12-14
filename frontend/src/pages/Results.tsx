import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { RunPicker } from "../components/RunPicker";
import { Badge, Card, ErrorBox, Loading, PageHeader, Pagination, ScoreBar, Select, TierBadge, TIERS, tierLabel } from "../components/ui";
import { api, qs } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, humanize, pct } from "../lib/format";
import { useSelectedRun } from "../lib/hooks";
import type { EvaluationSummary, Page, Run } from "../lib/types";

const KINDS = ["correct", "inefficient", "edge_case_bug", "incorrect_assumption", "poor_error_handling", "maintainability"];
const CATEGORIES = ["algorithms", "data_structures", "python_fundamentals", "data_processing", "advanced_python"];

export function ResultsPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const { runId, setRun, runs } = useSelectedRun();
  const [tier, setTier] = useState("");
  const [kind, setKind] = useState("");
  const [category, setCategory] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<EvaluationSummary[]>([]);
  const taskKey = params.get("task") ?? "";

  const results = useQuery({
    queryKey: ["results", runId, taskKey, tier, kind, category, page],
    queryFn: () => api<Page<EvaluationSummary>>(`/results${qs({ run_id: runId, task_key: taskKey, tier, kind, category, page, page_size: 50 })}`),
    enabled: !!runId,
    placeholderData: keepPreviousData,
  });

  const toggle = (e: EvaluationSummary) =>
    setSelected((cur) => {
      if (cur.some((x) => x.id === e.id)) return cur.filter((x) => x.id !== e.id);
      const sameTask = cur.filter((x) => x.task_key === e.task_key);
      return [...sameTask, e].slice(-4);
    });
  const resetPage = <T,>(fn: (v: T) => void) => (v: T) => {
    fn(v);
    setPage(1);
  };

  return (
    <>
      <PageHeader
        title="Results"
        subtitle="Candidates are ranked within each task by tier first; the composite score only orders candidates inside the same tier."
        actions={<RunPicker runs={runs} value={runId} onChange={setRun} />}
      />
      {can("admin") && <RunLauncher runs={runs} />}
      <Card>
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <input
            className="input w-36"
            placeholder="Task key"
            value={taskKey}
            onChange={(e) => {
              const next = new URLSearchParams(params);
              if (e.target.value) next.set("task", e.target.value.toUpperCase());
              else next.delete("task");
              setParams(next, { replace: true });
              setPage(1);
            }}
            aria-label="Filter by task key"
          />
          <Select label="Category" value={category} onChange={resetPage(setCategory)} options={[{ value: "", label: "All" }, ...CATEGORIES.map((c) => ({ value: c, label: humanize(c) }))]} />
          <Select label="Tier" value={tier} onChange={resetPage(setTier)} options={[{ value: "", label: "All" }, ...TIERS.map((t) => ({ value: t, label: tierLabel(t) }))]} />
          <Select label="Kind" value={kind} onChange={resetPage(setKind)} options={[{ value: "", label: "All" }, ...KINDS.map((k) => ({ value: k, label: humanize(k) }))]} />
          <div className="ml-auto flex items-center gap-2">
            <span className="muted text-[13px]">{selected.length ? `${selected.length} selected (${selected[0].task_key})` : "Select 2–4 candidates of one task to compare"}</span>
            <button className="btn btn-primary" disabled={selected.length < 2} onClick={() => navigate(`/compare?ids=${selected.map((s) => s.id).join(",")}`)}>
              Compare side by side
            </button>
          </div>
        </div>
        {!runId ? (
          <div className="muted py-8 text-center">No completed benchmark run yet.</div>
        ) : results.error ? (
          <ErrorBox error={results.error} />
        ) : results.isLoading ? (
          <Loading />
        ) : (
          <>
            <table className="data">
              <thead>
                <tr>
                  <th aria-label="select" />
                  <th>Task</th>
                  <th className="num">Rank</th>
                  <th>Candidate</th>
                  <th>Kind (dataset label)</th>
                  <th>Tier</th>
                  <th>Composite</th>
                  <th className="num">Tests passed</th>
                  <th className="num">Critical failed</th>
                  <th>Time growth</th>
                </tr>
              </thead>
              <tbody>
                {results.data!.items.map((r) => (
                  <tr key={r.id} className="row-link" onClick={() => navigate(`/results/${r.id}`)}>
                    <td onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" checked={selected.some((s) => s.id === r.id)} onChange={() => toggle(r)} aria-label={`select ${r.candidate_key}`} />
                    </td>
                    <td>
                      <div className="mono whitespace-nowrap">{r.task_key}</div>
                      <div className="muted text-[12px]">{r.task_title}</div>
                    </td>
                    <td className="num">{r.rank ?? "—"}</td>
                    <td className="mono">{r.candidate_key}</td>
                    <td>{humanize(r.kind)}</td>
                    <td title={r.tier_reason ?? undefined}>
                      <TierBadge tier={r.tier} />
                    </td>
                    <td>
                      <ScoreBar value={r.composite} />
                    </td>
                    <td className="num">
                      {r.counts.passed ?? 0}/{r.counts.total ?? 0}
                    </td>
                    <td className="num">{r.counts.critical_failed ?? 0}</td>
                    <td className="text-[12px]">{r.growth ? `${r.growth.label} (k≈${r.growth.exponent.toFixed(2)})` : <span className="muted">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pagination page={results.data!.page} pages={results.data!.pages} total={results.data!.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}

function RunLauncher({ runs }: { runs: Run[] }) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [tasks, setTasks] = useState("");
  const [perf, setPerf] = useState(true);
  const [sizes, setSizes] = useState("100,1000,10000");
  const launch = useMutation({
    mutationFn: () =>
      api<Run>("/benchmark/run", {
        method: "POST",
        json: {
          name: name || null,
          task_keys: tasks.trim() ? tasks.split(/[\s,]+/).filter(Boolean).map((t) => t.toUpperCase()) : null,
          run_perf: perf,
          perf_sizes: perf && sizes.trim() ? sizes.split(/[\s,]+/).map(Number).filter((n) => n > 0) : null,
        },
      }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["runs"] });
      setOpen(false);
    },
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api(`/benchmark/runs/${id}/cancel`, { method: "POST" }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["runs"] }),
  });
  const active = runs.filter((r) => r.status === "queued" || r.status === "running");
  const recentFailed = runs.filter((r) => r.status === "failed").slice(0, 1);

  return (
    <div className="mb-4 space-y-2">
      {active.map((r) => (
        <div key={r.id} className="card flex items-center justify-between px-4 py-2 text-[13px]">
          <span>
            <Badge>{r.status}</Badge> <b>{r.name ?? r.id.slice(0, 8)}</b> · {r.progress.tasks_done ?? 0}/{r.progress.tasks_total ?? "?"} tasks
            {r.progress.current && <span className="muted"> · evaluating {r.progress.current}</span>}
            {r.status === "queued" && <span className="muted"> · waiting for a worker process</span>}
          </span>
          <button className="btn text-[12px]" onClick={() => cancel.mutate(r.id)}>
            Cancel
          </button>
        </div>
      ))}
      {recentFailed.map((r) => (
        <div key={r.id} className="text-[13px]" style={{ color: "var(--status-critical)" }}>
          ✕ Run {r.name ?? r.id.slice(0, 8)} failed {fmtDate(r.finished_at)}: {r.error}
        </div>
      ))}
      {!open ? (
        <button className="btn" onClick={() => setOpen(true)}>
          New benchmark run
        </button>
      ) : (
        <div className="card space-y-3 p-4">
          <div className="flex flex-wrap gap-3">
            <input className="input w-56" placeholder="Run name (optional)" value={name} onChange={(e) => setName(e.target.value)} />
            <input className="input w-80" placeholder="Task keys, e.g. TASK-001 TASK-002 (blank = all)" value={tasks} onChange={(e) => setTasks(e.target.value)} />
            <label className="flex items-center gap-2 text-[13px]">
              <input type="checkbox" checked={perf} onChange={(e) => setPerf(e.target.checked)} /> performance
            </label>
            {perf && <input className="input w-48" placeholder="sizes" value={sizes} onChange={(e) => setSizes(e.target.value)} aria-label="Performance sizes" />}
          </div>
          <p className="muted text-[12px]">The API only queues the run. A separate worker process executes candidate code in the sandbox. A full run of all 100 tasks takes a while.</p>
          {launch.error && <ErrorBox error={launch.error} />}
          <div className="flex gap-2">
            <button className="btn btn-primary" disabled={launch.isPending} onClick={() => launch.mutate()}>
              Queue run
            </button>
            <button className="btn" onClick={() => setOpen(false)}>
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function CountsLine({ e }: { e: EvaluationSummary }) {
  return (
    <span className="text-[13px]">
      {e.counts.passed ?? 0}/{e.counts.total ?? 0} tests · {e.counts.critical_failed ?? 0} critical failed · coverage {pct(e.coverage_ratio)}{" "}
      <Link className="underline" to={`/results/${e.id}`}>
        details
      </Link>
    </span>
  );
}
