import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { api } from "../lib/api";
import { fmtBytes, fmtDate, humanize } from "../lib/format";

interface Version {
  id: string;
  version: string;
  content_sha256: string;
  tasks: number;
  test_cases: number;
  candidates: number;
  is_active: boolean;
  build_info: Record<string, unknown>;
  source: string | null;
  created_at: string;
}

interface Validation {
  valid: boolean;
  errors?: string[];
  tasks?: number;
  candidates?: number;
  candidates_by_kind?: Record<string, number>;
  by_category?: Record<string, number>;
}

export function DatasetPage() {
  const client = useQueryClient();
  const versions = useQuery({ queryKey: ["dataset-versions"], queryFn: () => api<Version[]>("/dataset/versions") });
  const files = useQuery({ queryKey: ["dataset-files"], queryFn: () => api<{ filename: string; size_bytes: number }[]>("/dataset/files") });
  const validation = useMutation({ mutationFn: () => api<Validation>("/dataset/validate") });
  const refresh = () => {
    client.invalidateQueries({ queryKey: ["dataset-versions"] });
    client.invalidateQueries({ queryKey: ["overview"] });
    client.invalidateQueries({ queryKey: ["tasks"] });
  };
  const importFile = useMutation({ mutationFn: (filename: string) => api("/dataset/import", { method: "POST", json: { filename, activate: true } }), onSuccess: refresh });
  const activate = useMutation({ mutationFn: (id: string) => api(`/dataset/versions/${id}/activate`, { method: "POST" }), onSuccess: refresh });

  return (
    <>
      <PageHeader
        title="Dataset management"
        subtitle={
          <>
            Tasks are authored as YAML and compiled with <span className="mono">aicb dataset build</span>, which runs every reference in the sandbox and fails on any disagreement with authored expectations.
          </>
        }
      />
      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Versions in the database">
          {versions.isLoading ? (
            <Loading />
          ) : versions.error ? (
            <ErrorBox error={versions.error} />
          ) : (
            <table className="data">
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Content hash</th>
                  <th className="num">Tasks</th>
                  <th className="num">Tests</th>
                  <th className="num">Candidates</th>
                  <th>Imported</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {versions.data!.map((v) => (
                  <tr key={v.id}>
                    <td>
                      v{v.version} {v.is_active && <Badge>active</Badge>}
                    </td>
                    <td className="mono text-[12px]" title={v.content_sha256}>
                      {v.content_sha256.slice(0, 12)}
                    </td>
                    <td className="num">{v.tasks}</td>
                    <td className="num">{v.test_cases.toLocaleString()}</td>
                    <td className="num">{v.candidates}</td>
                    <td>{fmtDate(v.created_at)}</td>
                    <td>
                      {!v.is_active && (
                        <button className="btn text-[12px]" onClick={() => activate.mutate(v.id)} disabled={activate.isPending}>
                          Activate
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {activate.error && <ErrorBox error={activate.error} />}
        </Card>
        <Card title="Compiled dataset files">
          {files.isLoading ? (
            <Loading />
          ) : files.error ? (
            <ErrorBox error={files.error} />
          ) : (
            <table className="data">
              <thead>
                <tr>
                  <th>File</th>
                  <th className="num">Size</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {files.data!.map((f) => (
                  <tr key={f.filename}>
                    <td className="mono">{f.filename}</td>
                    <td className="num">{fmtBytes(f.size_bytes)}</td>
                    <td>
                      <button className="btn text-[12px]" onClick={() => importFile.mutate(f.filename)} disabled={importFile.isPending}>
                        Import & activate
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="muted mt-2 text-[12px]">Importing is idempotent: the same version with the same content hash is a no-op; a different hash under an existing version number is rejected.</p>
          {importFile.error && <ErrorBox error={importFile.error} />}
          {importFile.isSuccess && <p className="mt-2 text-[13px]">✓ {String((importFile.data as { status?: string })?.status ?? "imported")}</p>}
        </Card>
        <Card title="Validate authored task files" actions={<button className="btn" onClick={() => validation.mutate()} disabled={validation.isPending}>Validate YAML</button>}>
          <p className="muted text-[13px]">Schema validation of the YAML sources only: nothing is executed.</p>
          {validation.error && <ErrorBox error={validation.error} />}
          {validation.data &&
            (validation.data.valid ? (
              <div className="mt-2 text-[13px]">
                <div style={{ color: "var(--status-good)" }}>
                  ✓ Valid: {validation.data.tasks} tasks, {validation.data.candidates} candidates
                </div>
                <div className="muted mt-1">
                  {Object.entries(validation.data.candidates_by_kind ?? {})
                    .map(([k, n]) => `${humanize(k)} ${n}`)
                    .join(" · ")}
                </div>
              </div>
            ) : (
              <ul className="mt-2 list-disc pl-5 text-[13px]" style={{ color: "var(--status-critical)" }}>
                {validation.data.errors?.map((e) => (
                  <li key={e}>{e}</li>
                ))}
              </ul>
            ))}
        </Card>
      </div>
    </>
  );
}
