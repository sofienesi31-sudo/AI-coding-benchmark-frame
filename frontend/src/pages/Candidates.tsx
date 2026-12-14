import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Code } from "../components/Code";
import { Badge, Card, ErrorBox, Loading, PageHeader, Pagination, Select } from "../components/ui";
import { api, qs } from "../lib/api";
import { humanize } from "../lib/format";
import type { Page, Solution } from "../lib/types";

const KINDS = ["correct", "inefficient", "edge_case_bug", "incorrect_assumption", "poor_error_handling", "maintainability"];

export function CandidatesPage() {
  const [kind, setKind] = useState("");
  const [origin, setOrigin] = useState("");
  const [taskKey, setTaskKey] = useState("");
  const [page, setPage] = useState(1);
  const [openId, setOpenId] = useState<string | null>(null);
  const list = useQuery({
    queryKey: ["solutions-list", kind, origin, taskKey, page],
    queryFn: () => api<Page<Solution>>(`/solutions${qs({ kind, origin, task_key: taskKey, page, page_size: 50 })}`),
    placeholderData: keepPreviousData,
  });
  const detail = useQuery({ queryKey: ["solution", openId], queryFn: () => api<Solution>(`/solutions/${openId}`), enabled: !!openId });
  const reset = <T,>(fn: (v: T) => void) => (v: T) => {
    fn(v);
    setPage(1);
  };

  return (
    <>
      <PageHeader
        title="Candidate solutions"
        subtitle="All dataset candidates are synthetic and written for this benchmark. Flawed kinds are deliberate and documented; the label is hidden from reviewers."
      />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Card>
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <input className="input w-36" placeholder="Task key" value={taskKey} onChange={(e) => reset(setTaskKey)(e.target.value.toUpperCase())} aria-label="Filter by task key" />
            <Select label="Kind" value={kind} onChange={reset(setKind)} options={[{ value: "", label: "All" }, ...KINDS.map((k) => ({ value: k, label: humanize(k) }))]} />
            <Select label="Origin" value={origin} onChange={reset(setOrigin)} options={[{ value: "", label: "All" }, { value: "dataset", label: "dataset" }, { value: "submitted", label: "submitted" }]} />
          </div>
          {list.isLoading ? (
            <Loading />
          ) : list.error ? (
            <ErrorBox error={list.error} />
          ) : (
            <>
              <table className="data">
                <thead>
                  <tr>
                    <th>Task</th>
                    <th>Candidate</th>
                    <th>Kind</th>
                    <th>Title</th>
                    <th className="num">Lines</th>
                  </tr>
                </thead>
                <tbody>
                  {list.data!.items.map((s) => (
                    <tr key={s.id} className="row-link" onClick={() => setOpenId(s.id)} style={s.id === openId ? { background: "var(--surface-2)" } : undefined}>
                      <td className="mono">{s.task_key}</td>
                      <td className="mono">{s.candidate_key}</td>
                      <td>
                        <Badge>{humanize(s.identity?.kind)}</Badge>
                      </td>
                      <td>{s.identity?.title}</td>
                      <td className="num">{s.lines}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <Pagination page={list.data!.page} pages={list.data!.pages} total={list.data!.total} onPage={setPage} />
            </>
          )}
        </Card>
        <div className="xl:sticky xl:top-6 xl:self-start">
          {!openId ? (
            <Card>
              <p className="muted">Select a candidate to see its code and documented flaw.</p>
            </Card>
          ) : detail.isLoading ? (
            <Loading />
          ) : detail.error ? (
            <ErrorBox error={detail.error} />
          ) : (
            <Card
              title={
                <>
                  <span className="mono">{detail.data!.task_key}</span> · <span className="mono">{detail.data!.candidate_key}</span>
                </>
              }
              actions={
                <Link className="text-[13px] underline" to={`/tasks/${detail.data!.task_key}`}>
                  Task
                </Link>
              }
            >
              {detail.data!.identity && (
                <div className="mb-3 text-[13px]">
                  <div className="flex flex-wrap gap-1">
                    <Badge>{humanize(detail.data!.identity.kind)}</Badge>
                    {detail.data!.identity.synthetic && <Badge>synthetic</Badge>}
                    <Badge>{detail.data!.origin}</Badge>
                  </div>
                  <div className="mt-2 font-medium">{detail.data!.identity.title}</div>
                  <p className="muted mt-1">{detail.data!.identity.rationale}</p>
                  {detail.data!.identity.expected_outcome && <p className="mt-1">Expected outcome: {detail.data!.identity.expected_outcome}</p>}
                </div>
              )}
              <Code code={detail.data!.code ?? ""} maxHeight={600} />
              <div className="muted mono mt-2 text-[11px]">sha256 {detail.data!.code_sha256}</div>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
