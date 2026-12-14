import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RunPicker } from "../components/RunPicker";
import { Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { api, download } from "../lib/api";
import { fmtBytes, fmtDate } from "../lib/format";
import { useSelectedRun } from "../lib/hooks";
import type { Page } from "../lib/types";

interface Report {
  id: string;
  run_id: string;
  format: "json" | "csv" | "html";
  filename: string;
  size_bytes: number;
  content_sha256: string;
  created_at: string;
}

const FORMATS: { value: Report["format"]; label: string; note: string }[] = [
  { value: "json", label: "JSON", note: "Full machine-readable record: every test, perf point, finding and score component." },
  { value: "csv", label: "CSV", note: "One row per candidate evaluation, for spreadsheets and pandas." },
  { value: "html", label: "HTML", note: "Self-contained human-readable report with tables and failure details." },
];

export function ReportsPage() {
  const client = useQueryClient();
  const { runId, setRun, runs } = useSelectedRun();
  const reports = useQuery({ queryKey: ["reports", runId], queryFn: () => api<Page<Report>>(`/reports?run_id=${runId}&page_size=100`), enabled: !!runId });
  const create = useMutation({
    mutationFn: (format: string) => api<Report>("/reports", { method: "POST", json: { run_id: runId, format } }),
    onSuccess: (r) => {
      client.invalidateQueries({ queryKey: ["reports"] });
      download(`/reports/${r.id}/download`, r.filename);
    },
  });

  return (
    <>
      <PageHeader title="Reports" subtitle="Reports are generated from the stored measurements of one run; nothing is estimated or filled in." actions={<RunPicker runs={runs} value={runId} onChange={setRun} />} />
      {!runId ? (
        <Card>
          <p className="muted">No completed benchmark run yet.</p>
        </Card>
      ) : (
        <>
          <div className="mb-4 grid gap-3 md:grid-cols-3">
            {FORMATS.map((f) => (
              <div key={f.value} className="card flex flex-col p-4">
                <div className="font-semibold">{f.label}</div>
                <p className="muted mb-3 flex-1 text-[13px]">{f.note}</p>
                <button className="btn btn-primary" disabled={create.isPending} onClick={() => create.mutate(f.value)}>
                  Generate & download
                </button>
              </div>
            ))}
          </div>
          {create.error && <ErrorBox error={create.error} />}
          <Card title="Generated reports for this run">
            {reports.isLoading ? (
              <Loading />
            ) : reports.error ? (
              <ErrorBox error={reports.error} />
            ) : reports.data!.items.length === 0 ? (
              <p className="muted text-[13px]">None yet.</p>
            ) : (
              <table className="data">
                <thead>
                  <tr>
                    <th>File</th>
                    <th>Format</th>
                    <th className="num">Size</th>
                    <th>SHA-256</th>
                    <th>Created</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {reports.data!.items.map((r) => (
                    <tr key={r.id}>
                      <td className="mono">{r.filename}</td>
                      <td>{r.format}</td>
                      <td className="num">{fmtBytes(r.size_bytes)}</td>
                      <td className="mono text-[12px]">{r.content_sha256.slice(0, 16)}…</td>
                      <td>{fmtDate(r.created_at)}</td>
                      <td>
                        <button className="btn text-[12px]" onClick={() => download(`/reports/${r.id}/download`, r.filename)}>
                          Download
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </>
      )}
    </>
  );
}
