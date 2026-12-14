import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { RateBarChart, TierStackChart } from "../components/charts";
import { Card, ErrorBox, Loading, PageHeader, Stat, TierBadge, TIERS } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, humanize, pct } from "../lib/format";
import type { Tier } from "../lib/types";

interface Overview {
  dataset: {
    version: string;
    content_sha256: string;
    tasks: number;
    test_cases: number;
    candidates: number;
    by_category: Record<string, number>;
    by_difficulty: Record<string, number>;
    candidates_by_kind: Record<string, number>;
  } | null;
  runs: Record<string, number>;
  latest_run: {
    run_id: string;
    name: string | null;
    finished_at: string | null;
    candidates: number;
    tiers: Partial<Record<Tier, number>>;
    by_category: Record<string, { candidates: number; all_passed: number; test_pass_rate: number | null }>;
    tiers_by_kind?: Record<string, Partial<Record<Tier, number>>>;
    flawed_detection?: { flawed: number; detected: number; rate: number | null };
  } | null;
  reviews: { reviews: number; pairwise: number; reviewers: number };
}

const KIND_ORDER = ["correct", "inefficient", "maintainability", "edge_case_bug", "incorrect_assumption", "poor_error_handling"];

export function OverviewPage() {
  const { can } = useAuth();
  const q = useQuery({ queryKey: ["overview"], queryFn: () => api<Overview>("/analytics/overview") });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const o = q.data!;
  const d = o.dataset;
  const lr = o.latest_run;
  const kindRows = lr?.tiers_by_kind
    ? Object.entries(lr.tiers_by_kind)
        .sort(([a], [b]) => (KIND_ORDER.indexOf(a) + 99) % 99 - ((KIND_ORDER.indexOf(b) + 99) % 99))
        .map(([kind, counts]) => ({ group: humanize(kind), counts }))
    : [];

  return (
    <>
      <PageHeader
        title="Overview"
        subtitle={d ? <>Dataset <b>v{d.version}</b> · <span className="mono">{d.content_sha256.slice(0, 12)}</span></> : "No dataset imported yet."}
      />
      <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="tasks" value={d?.tasks ?? "—"} />
        <Stat label="test cases" value={d?.test_cases.toLocaleString() ?? "—"} />
        <Stat label="candidate solutions" value={d?.candidates ?? "—"} />
        <Stat label="completed runs" value={o.runs.completed ?? 0} hint={o.runs.running ? `${o.runs.running} running` : undefined} />
        <Stat
          label="flawed candidates detected"
          value={lr?.flawed_detection?.rate != null ? pct(lr.flawed_detection.rate, 1) : "—"}
          hint={lr?.flawed_detection ? `${lr.flawed_detection.detected} of ${lr.flawed_detection.flawed} in latest run` : "requires a run"}
        />
        <Stat label="human reviews" value={o.reviews.reviews} hint={`${o.reviews.pairwise} pairwise · ${o.reviews.reviewers} reviewer(s)`} />
      </div>

      {!lr ? (
        <Card title="No completed benchmark run yet">
          <p className="muted">
            {can("admin") ? (
              <>
                Queue one from the <Link className="underline" to="/results">Results</Link> page; a worker process executes it in the sandbox.
              </>
            ) : (
              "An administrator needs to queue a benchmark run."
            )}
          </p>
        </Card>
      ) : (
        <>
          <div className="muted mb-3 text-[13px]">
            Latest completed run {lr.name ? <b>{lr.name}</b> : <span className="mono">{lr.run_id.slice(0, 8)}</span>} · finished {fmtDate(lr.finished_at)} · {lr.candidates} candidates
          </div>
          <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-4">
            {TIERS.map((t) => (
              <div key={t} className="card px-4 py-3">
                <div className="text-2xl font-semibold tabular-nums">{lr.tiers[t] ?? 0}</div>
                <TierBadge tier={t} />
              </div>
            ))}
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            {kindRows.length > 0 && <TierStackChart rows={kindRows} />}
            <RateBarChart
              title="Test pass rate by category"
              note="Share of executed test cases passed by all candidates in the category (latest run). Includes deliberately flawed candidates."
              rows={Object.entries(lr.by_category).map(([label, v]) => ({ label, value: v.test_pass_rate }))}
            />
          </div>
        </>
      )}

      {d && (
        <div className="mt-4 grid gap-4 md:grid-cols-3">
          <Card title="Tasks by category">
            <CountTable rows={d.by_category} />
          </Card>
          <Card title="Tasks by difficulty">
            <CountTable rows={d.by_difficulty} order={["easy", "medium", "hard"]} />
          </Card>
          {can("admin", "viewer") && (
            <Card title="Candidates by kind">
              <CountTable rows={d.candidates_by_kind} order={KIND_ORDER} />
            </Card>
          )}
        </div>
      )}
    </>
  );
}

function CountTable({ rows, order }: { rows: Record<string, number>; order?: string[] }) {
  const entries = Object.entries(rows).sort(([a], [b]) => (order ? order.indexOf(a) - order.indexOf(b) : a.localeCompare(b)));
  return (
    <table className="data">
      <tbody>
        {entries.map(([k, v]) => (
          <tr key={k}>
            <td>{humanize(k)}</td>
            <td className="num">{v}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
