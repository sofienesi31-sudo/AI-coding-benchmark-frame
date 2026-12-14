import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Code } from "../components/Code";
import { ComponentBars } from "../components/charts";
import { Badge, Card, ErrorBox, Loading, PageHeader, Select, TestStatus, TierBadge } from "../components/ui";
import { api } from "../lib/api";
import { fmt, fmtBytes, fmtMs, humanize, pct } from "../lib/format";
import type { EvaluationDetail, TestResultOut } from "../lib/types";

export function EvaluationPage() {
  const { id = "" } = useParams();
  const q = useQuery({ queryKey: ["evaluation", id], queryFn: () => api<EvaluationDetail>(`/results/${id}`) });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const e = q.data!;
  const marks: Record<number, string> = {};
  for (const f of e.static.findings) if (f.line) marks[f.line] = `${f.tool} ${f.rule}: ${f.message}`;

  return (
    <>
      <PageHeader
        title={`${e.task_key} · ${e.candidate_key}`}
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <TierBadge tier={e.tier} />
            <span>rank {e.rank ?? "—"}</span>
            <span>composite {fmt(e.composite)}</span>
            {e.kind && <Badge title="label assigned by the dataset authors">{humanize(e.kind)}</Badge>}
            {e.identity?.synthetic && <Badge>synthetic candidate</Badge>}
          </span>
        }
        actions={
          <>
            <Link className="btn" to={`/tasks/${e.task_key}`}>
              Task
            </Link>
            <Link className="btn" to={`/results?run=${e.run_id}&task=${e.task_key}`}>
              Other candidates
            </Link>
          </>
        }
      />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="min-w-0 space-y-4">
          <Card title="Code">{e.code ? <Code code={e.code} marks={marks} /> : <p className="muted">Code not available to your role.</p>}</Card>
          <TestTable tests={e.tests} />
        </div>
        <div className="min-w-0 space-y-4">
          <Card title="Why this ranking">
            <p className="mb-2 text-[13px]">
              <b>Tier:</b> {e.tier_reason ?? "—"}
            </p>
            <ul className="list-disc space-y-1 pl-5 text-[13px]">
              {e.explanation.map((x, i) => (
                <li key={i}>{x}</li>
              ))}
            </ul>
          </Card>
          <Card title="Component scores (0–100)">
            <ComponentBars components={e.components} />
            <table className="data mt-2 text-[12px]">
              <thead>
                <tr>
                  <th>Component</th>
                  <th className="num">Weight</th>
                  <th>Note</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(e.components_detail).map(([k, c]) => (
                  <tr key={k}>
                    <td>{humanize(k)}</td>
                    <td className="num">{c.weight}</td>
                    <td className="muted">{c.note ?? (c.score === null ? "no evidence: excluded from composite" : "")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          {e.identity && (
            <Card title="Dataset label (hidden from reviewers)">
              <div className="font-medium">{e.identity.title}</div>
              <p className="muted mt-1 text-[13px]">{e.identity.rationale}</p>
              {e.identity.expected_outcome && <p className="mt-1 text-[13px]">Expected: {e.identity.expected_outcome}</p>}
            </Card>
          )}
          <Card title="Static analysis">
            <div className="mb-2 flex flex-wrap gap-2 text-[12px]">
              {Object.entries(e.static.tools ?? {}).map(([t, v]) => (
                <Badge key={t}>
                  {t}: {v.status}
                  {v.version ? ` ${v.version}` : ""}
                </Badge>
              ))}
            </div>
            <StaticMetrics metrics={e.static.metrics} />
            {e.static.findings.length === 0 ? (
              <p className="muted text-[13px]">No findings.</p>
            ) : (
              <table className="data text-[12px]">
                <thead>
                  <tr>
                    <th>Tool</th>
                    <th>Rule</th>
                    <th>Severity</th>
                    <th className="num">Line</th>
                    <th>Message</th>
                  </tr>
                </thead>
                <tbody>
                  {e.static.findings.map((f, i) => (
                    <tr key={i}>
                      <td>{f.tool}</td>
                      <td className="mono">{f.rule}</td>
                      <td>{f.severity}</td>
                      <td className="num">{f.line ?? "—"}</td>
                      <td>{f.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="muted mt-2 text-[12px]">Style and lint findings affect the static-quality score only; they are never counted as functional failures.</p>
          </Card>
          <Card title="Performance">
            {e.performance.points.length === 0 ? (
              <p className="muted text-[13px]">{e.performance.summary?.note ?? "No performance measurements for this candidate."}</p>
            ) : (
              <>
                <table className="data text-[12px]">
                  <thead>
                    <tr>
                      <th className="num">n</th>
                      <th className="num">median</th>
                      <th className="num">min–max</th>
                      <th className="num">CV</th>
                      <th className="num">peak mem</th>
                      <th>output</th>
                    </tr>
                  </thead>
                  <tbody>
                    {e.performance.points.map((p) => (
                      <tr key={p.workload_key}>
                        <td className="num">{p.size.toLocaleString()}</td>
                        <td className="num">{p.status === "ok" ? fmtMs(p.median_ms) : humanize(p.status)}</td>
                        <td className="num">
                          {p.stats.min_ms != null ? `${fmtMs(p.stats.min_ms as number)} – ${fmtMs(p.stats.max_ms as number)}` : "—"}
                        </td>
                        <td className="num">{p.stats.cv != null ? pct(p.stats.cv as number, 1) : "—"}</td>
                        <td className="num">{fmtBytes(p.peak_memory_bytes)}</td>
                        <td title={p.verification_note ?? undefined}>{p.output_verified === true ? "verified" : p.output_verified === false ? "mismatch" : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {e.performance.summary?.growth && (
                  <p className="mt-2 text-[13px]">
                    Empirical time growth: <b>{e.performance.summary.growth.label}</b> (log-log slope {e.performance.summary.growth.exponent.toFixed(2)}, R²{" "}
                    {e.performance.summary.growth.r_squared.toFixed(3)}, {e.performance.summary.growth.points_used.length} sizes)
                  </p>
                )}
                {(e.performance.summary?.growth?.caveats ?? []).map((c) => (
                  <p key={c} className="muted text-[12px]">
                    {c}
                  </p>
                ))}
              </>
            )}
          </Card>
          <Card title="Coverage & execution">
            <dl className="grid grid-cols-[150px_1fr] gap-y-1 text-[13px]">
              <dt className="muted">Line coverage</dt>
              <dd>{e.coverage ? `${pct(e.coverage.ratio, 1)} (${e.coverage.executed_lines}/${e.coverage.executable_lines} lines)` : "—"}</dd>
              {Object.entries(e.execution ?? {})
                .filter(([, v]) => typeof v !== "object")
                .map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="muted">{humanize(k)}</dt>
                    <dd className="mono text-[12px]">{String(v)}</dd>
                  </div>
                ))}
            </dl>
          </Card>
          <Card title="Limitations of this evaluation">
            <ul className="list-disc space-y-1 pl-5 text-[13px]">
              {e.limitations.map((l) => (
                <li key={l}>{l}</li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}

function StaticMetrics({ metrics }: { metrics: Record<string, any> }) {
  if (!metrics || !metrics.cyclomatic) return null;
  const items: [string, string][] = [
    ["max cyclomatic complexity", String(metrics.cyclomatic.max)],
    ["mean complexity", String(metrics.cyclomatic.average)],
    ["maintainability index", metrics.maintainability_index != null ? Number(metrics.maintainability_index).toFixed(1) : "—"],
    ["source lines", String(metrics.raw?.sloc ?? "—")],
  ];
  return (
    <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-[13px]">
      {items.map(([k, v]) => (
        <span key={k}>
          <span className="muted">{k}</span> <b className="tabular-nums">{v}</b>
        </span>
      ))}
    </div>
  );
}

function TestTable({ tests }: { tests: TestResultOut[] }) {
  const [filter, setFilter] = useState("failing");
  const [open, setOpen] = useState<string | null>(null);
  const shown = tests.filter((t) => (filter === "failing" ? t.status !== "passed" : filter === "all" ? true : t.visibility === filter));
  return (
    <Card
      title={`Tests (${tests.filter((t) => t.status === "passed").length}/${tests.length} passed)`}
      actions={
        <Select
          label="Show"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "failing", label: "Not passed" },
            { value: "all", label: "All" },
            { value: "public", label: "Public" },
            { value: "hidden", label: "Hidden" },
          ]}
        />
      }
    >
      {shown.length === 0 ? (
        <p className="muted text-[13px]">No tests in this view.</p>
      ) : (
        <div className="max-h-[560px] overflow-auto">
          <table className="data text-[12.5px]">
            <thead>
              <tr>
                <th>Case</th>
                <th>Status</th>
                <th>Tags</th>
                <th className="num">Time</th>
                <th>Input</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((t) => (
                <Fragment key={t.case_key}>
                  <tr className="row-link" onClick={() => setOpen(open === t.case_key ? null : t.case_key)}>
                    <td className="mono whitespace-nowrap">
                      {t.case_key}
                      {t.critical && <span className="ml-1 font-bold" style={{ color: "var(--status-critical)" }} title="critical test">*</span>}
                      <span className="muted"> · {t.visibility}</span>
                    </td>
                    <td>
                      <TestStatus status={t.status} />
                    </td>
                    <td>{t.tags.join(", ")}</td>
                    <td className="num">{fmtMs(t.duration_ms)}</td>
                    <td className="mono max-w-[260px] truncate">{t.input_display}</td>
                  </tr>
                  {open === t.case_key && (
                    <tr>
                      <td colSpan={5} style={{ background: "var(--surface-2)" }}>
                        <dl className="grid grid-cols-[110px_1fr] gap-y-1">
                          <dt className="muted">Input</dt>
                          <dd className="mono whitespace-pre-wrap break-all">{t.input_display}</dd>
                          <dt className="muted">Expected</dt>
                          <dd className="mono whitespace-pre-wrap break-all">{t.expected_display ?? "—"}</dd>
                          <dt className="muted">Actual</dt>
                          <dd className="mono whitespace-pre-wrap break-all">{t.actual_display ?? "—"}</dd>
                          {t.reason && (
                            <>
                              <dt className="muted">Reason</dt>
                              <dd>{t.reason}</dd>
                            </>
                          )}
                          {t.error_type && (
                            <>
                              <dt className="muted">Error</dt>
                              <dd className="mono">
                                {t.error_type}
                                {t.error_line ? ` (line ${t.error_line})` : ""}: {t.error_message}
                              </dd>
                            </>
                          )}
                          {t.traceback && (
                            <>
                              <dt className="muted">Traceback</dt>
                              <dd>
                                <pre className="mono max-h-48 overflow-auto text-[11px]">{t.traceback}</pre>
                              </dd>
                            </>
                          )}
                        </dl>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
