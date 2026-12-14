import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { Code } from "../components/Code";
import { Badge, Card, ErrorBox, Loading, PageHeader, ScoreBar, TierBadge } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { humanize } from "../lib/format";
import { useSelectedRun } from "../lib/hooks";
import type { EvaluationSummary, Page, Solution, TaskDetail, TestCaseOut } from "../lib/types";

export function TaskDetailPage() {
  const { key = "" } = useParams();
  const { can } = useAuth();
  const task = useQuery({ queryKey: ["task", key], queryFn: () => api<TaskDetail>(`/tasks/${key}`) });
  const tests = useQuery({ queryKey: ["task-tests", key], queryFn: () => api<{ items: TestCaseOut[]; hidden_details_visible: boolean }>(`/tasks/${key}/tests`) });
  const isViewer = can("admin", "viewer");
  const { runId } = useSelectedRun();
  const solutions = useQuery({
    queryKey: ["solutions", key],
    queryFn: () => api<Page<Solution>>(`/solutions?task_key=${key}&page_size=50`),
    enabled: isViewer,
  });
  const results = useQuery({
    queryKey: ["results", runId, key],
    queryFn: () => api<Page<EvaluationSummary>>(`/results?run_id=${runId}&task_key=${key}&page_size=50`),
    enabled: isViewer && !!runId,
  });
  if (task.isLoading) return <Loading />;
  if (task.error) return <ErrorBox error={task.error} />;
  const t = task.data!;

  return (
    <>
      <PageHeader
        title={`${t.task_key} · ${t.title}`}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <Badge>{humanize(t.category)} / {humanize(t.subcategory)}</Badge>
            <Badge>{t.difficulty}</Badge>
            <span className="mono text-[12px]">entry point {t.invocation.entry_point} ({t.invocation.kind})</span>
            <span className="text-[12px]">dataset v{t.dataset_version} · synthetic task</span>
          </span>
        }
        actions={can("admin", "reviewer") ? <Link className="btn" to={`/review/${t.task_key}`}>Open in review workspace</Link> : undefined}
      />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="space-y-4">
          <Card title="Specification">
            <p className="whitespace-pre-line">{t.description}</p>
            <dl className="mt-3 grid grid-cols-[140px_1fr] gap-x-3 gap-y-2 text-[13px]">
              <dt className="muted">Input</dt>
              <dd className="mono">{t.input_spec}</dd>
              <dt className="muted">Output</dt>
              <dd className="mono">{t.output_spec}</dd>
              <dt className="muted">Expected behavior</dt>
              <dd>{t.expected_behavior}</dd>
              <dt className="muted">Comparison</dt>
              <dd className="mono">{JSON.stringify(t.comparison)}</dd>
              <dt className="muted">Limits</dt>
              <dd>
                {t.limits.timeout_s}s per test{t.limits.memory_mb ? `, ${t.limits.memory_mb} MB` : ""}
              </dd>
              {t.performance && (
                <>
                  <dt className="muted">Performance</dt>
                  <dd>
                    sizes {t.performance.sizes.map((n) => n.toLocaleString()).join(", ")} · {t.performance.repeats} repeats · {t.performance.timeout_s}s budget
                    {t.performance.note && <div className="muted">{t.performance.note}</div>}
                  </dd>
                </>
              )}
            </dl>
          </Card>
          <Card title="Constraints">
            <ul className="list-disc space-y-1 pl-5">
              {t.constraints.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          </Card>
          <Card title={`Test cases (${t.public_tests} public, ${t.hidden_tests} hidden)`}>
            {!tests.data?.hidden_details_visible && <p className="muted mb-2 text-[12px]">Hidden test inputs and expected values are visible to administrators only.</p>}
            <div className="max-h-[420px] overflow-auto">
              <table className="data">
                <thead>
                  <tr>
                    <th>Case</th>
                    <th>Tags</th>
                    <th>Input</th>
                    <th>Expected</th>
                  </tr>
                </thead>
                <tbody>
                  {(tests.data?.items ?? []).map((c) => (
                    <tr key={c.case_key}>
                      <td className="mono whitespace-nowrap">
                        {c.case_key}
                        {c.critical && <span title="critical test" className="ml-1 font-bold" style={{ color: "var(--status-critical)" }}>*</span>}
                      </td>
                      <td className="text-[12px]">{c.tags.join(", ")}</td>
                      <td className="mono max-w-[280px] truncate text-[12px]" title={c.input_display}>{c.input_display ?? <span className="muted">hidden</span>}</td>
                      <td className="mono max-w-[200px] truncate text-[12px]" title={c.expected_display}>{c.expected_display ?? <span className="muted">hidden</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted mt-2 text-[12px]">* critical test: a failure places the candidate in the critical-failure tier.</p>
          </Card>
        </div>
        <div className="space-y-4">
          <Card title="Known failure patterns">
            <ul className="space-y-2">
              {t.known_failure_patterns.map((f) => (
                <li key={f.id}>
                  <span className="mono text-[12px]">{f.id}</span>
                  <div>{f.description}</div>
                </li>
              ))}
            </ul>
          </Card>
          {isViewer && (
            <Card title="Candidates" actions={runId ? <Link className="text-[13px] underline" to={`/results?run=${runId}&task=${t.task_key}`}>All results</Link> : undefined}>
              <table className="data">
                <thead>
                  <tr>
                    <th>Candidate</th>
                    <th>Kind</th>
                    <th>Tier (selected run)</th>
                    <th>Composite</th>
                  </tr>
                </thead>
                <tbody>
                  {(solutions.data?.items ?? []).map((s) => {
                    const r = results.data?.items.find((x) => x.candidate_id === s.id);
                    return (
                      <tr key={s.id}>
                        <td className="mono">{r ? <Link className="underline" to={`/results/${r.id}`}>{s.candidate_key}</Link> : s.candidate_key}</td>
                        <td>{humanize(s.identity?.kind)}</td>
                        <td>{r ? <TierBadge tier={r.tier} /> : <span className="muted">not run</span>}</td>
                        <td>
                          <ScoreBar value={r?.composite} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </Card>
          )}
          {t.reference_code && (
            <Card title="Reference implementation (admin only)">
              <Code code={t.reference_code} />
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
