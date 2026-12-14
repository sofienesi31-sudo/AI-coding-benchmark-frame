import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Code } from "../components/Code";
import { Badge, Card, ErrorBox, Loading, PageHeader, ScoreBar, TestStatus, TierBadge } from "../components/ui";
import { api } from "../lib/api";
import { COMPONENTS, fmtBytes, fmtMs, humanize, pct } from "../lib/format";
import type { EvaluationDetail, PerfPointOut, TestResultOut } from "../lib/types";

interface CompareOut {
  task_key: string;
  evaluations: EvaluationDetail[];
  tests: {
    case_key: string;
    visibility: string;
    critical: boolean;
    input_display: string;
    expected_display: string | null;
    differs: boolean;
    results: (TestResultOut | null)[];
  }[];
  performance: { size: number; results: (PerfPointOut | null)[] }[];
  differing_tests: number;
}

export function ComparePage() {
  const [params] = useSearchParams();
  const ids = params.get("ids") ?? "";
  const [onlyDiff, setOnlyDiff] = useState(true);
  const q = useQuery({ queryKey: ["compare", ids], queryFn: () => api<CompareOut>(`/results/compare?ids=${ids}`), enabled: !!ids });
  if (!ids) return <div className="muted p-8">Select candidates on the Results page to compare them.</div>;
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const c = q.data!;
  const evs = c.evaluations;
  const cols = `repeat(${evs.length}, minmax(0, 1fr))`;
  const tests = onlyDiff ? c.tests.filter((t) => t.differs) : c.tests;

  return (
    <>
      <PageHeader
        title={`Compare · ${c.task_key}`}
        subtitle={`${evs.length} candidates · ${c.differing_tests} of ${c.tests.length} tests have different outcomes`}
        actions={
          <Link className="btn" to={`/tasks/${c.task_key}`}>
            Task
          </Link>
        }
      />

      {/* Header row: identity, tier, scores */}
      <div className="mb-4 grid gap-3" style={{ gridTemplateColumns: cols }}>
        {evs.map((e) => (
          <div key={e.id} className="card p-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <Link to={`/results/${e.id}`} className="mono font-semibold underline">
                  {e.candidate_key}
                </Link>
                <div className="mt-1 flex flex-wrap gap-1">
                  {e.kind && <Badge>{humanize(e.kind)}</Badge>}
                  <span className="muted text-[12px]">rank {e.rank ?? "—"}</span>
                </div>
              </div>
              <TierBadge tier={e.tier} />
            </div>
            <p className="muted mt-2 text-[12px]">{e.tier_reason}</p>
            <table className="data mt-2 text-[12.5px]">
              <tbody>
                <tr>
                  <td className="font-semibold">composite</td>
                  <td>
                    <ScoreBar value={e.composite} />
                  </td>
                </tr>
                {COMPONENTS.map((k) => (
                  <tr key={k}>
                    <td>{humanize(k)}</td>
                    <td>
                      <ScoreBar value={e.components[k]} />
                    </td>
                  </tr>
                ))}
                <tr>
                  <td>tests passed</td>
                  <td className="tabular-nums">
                    {e.counts.passed}/{e.counts.total} · {e.counts.critical_failed} critical failed
                  </td>
                </tr>
                <tr>
                  <td>coverage</td>
                  <td>{pct(e.coverage_ratio, 1)}</td>
                </tr>
                <tr>
                  <td>time growth</td>
                  <td>{e.growth ? `${e.growth.label} (k≈${e.growth.exponent.toFixed(2)})` : "—"}</td>
                </tr>
                <tr>
                  <td>static findings</td>
                  <td>{e.static.findings.length}</td>
                </tr>
              </tbody>
            </table>
          </div>
        ))}
      </div>

      {/* Code side by side */}
      <div className="mb-4 grid gap-3" style={{ gridTemplateColumns: cols }}>
        {evs.map((e) => {
          const marks: Record<number, string> = {};
          for (const f of e.static.findings) if (f.line) marks[f.line] = `${f.rule}: ${f.message}`;
          return (
            <div key={e.id} className="min-w-0">
              <div className="mono mb-1 text-[12px] font-semibold">{e.candidate_key}</div>
              {e.code ? <Code code={e.code} marks={marks} maxHeight={460} /> : <p className="muted">Code unavailable.</p>}
            </div>
          );
        })}
      </div>

      {/* Test outcomes aligned */}
      <Card
        title="Test outcomes"
        actions={
          <label className="flex items-center gap-2 text-[13px]">
            <input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} /> only tests with different outcomes
          </label>
        }
      >
        {tests.length === 0 ? (
          <p className="muted text-[13px]">All candidates have the same outcome on every test.</p>
        ) : (
          <div className="max-h-[600px] overflow-auto">
            <table className="data text-[12.5px]">
              <thead>
                <tr>
                  <th>Case</th>
                  <th>Input</th>
                  <th>Expected</th>
                  {evs.map((e) => (
                    <th key={e.id} className="mono">
                      {e.candidate_key}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {tests.map((t) => (
                  <tr key={t.case_key}>
                    <td className="mono whitespace-nowrap">
                      {t.case_key}
                      {t.critical && <span className="ml-1 font-bold" style={{ color: "var(--status-critical)" }} title="critical test">*</span>}
                      <div className="muted">{t.visibility}</div>
                    </td>
                    <td className="mono max-w-[220px] truncate" title={t.input_display}>
                      {t.input_display}
                    </td>
                    <td className="mono max-w-[140px] truncate" title={t.expected_display ?? undefined}>
                      {t.expected_display ?? "—"}
                    </td>
                    {t.results.map((r, i) => (
                      <td key={i} className="align-top">
                        {r ? (
                          <>
                            <TestStatus status={r.status} />
                            {r.status !== "passed" && (
                              <div className="mono muted mt-0.5 max-w-[220px] truncate text-[11.5px]" title={r.actual_display ?? r.reason ?? undefined}>
                                {r.error_type ? `${r.error_type}` : r.actual_display ? `got ${r.actual_display}` : r.reason}
                              </div>
                            )}
                          </>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {c.performance.length > 0 && (
        <Card title="Performance (median of repeated runs)" className="mt-4">
          <table className="data text-[12.5px]">
            <thead>
              <tr>
                <th className="num">n</th>
                {evs.map((e) => (
                  <th key={e.id} className="num mono">
                    {e.candidate_key}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {c.performance.map((row) => (
                <tr key={row.size}>
                  <td className="num">{row.size.toLocaleString()}</td>
                  {row.results.map((p, i) => (
                    <td key={i} className="num">
                      {!p ? "—" : p.status === "ok" ? (
                        <>
                          {fmtMs(p.median_ms)} <span className="muted">· {fmtBytes(p.peak_memory_bytes)}</span>
                          {p.output_verified === false && <span title={p.verification_note ?? undefined}> · output mismatch</span>}
                        </>
                      ) : (
                        humanize(p.status)
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted mt-2 text-[12px]">Measured in the same run and container. Differences under ~10% are within typical run-to-run noise.</p>
        </Card>
      )}
    </>
  );
}
