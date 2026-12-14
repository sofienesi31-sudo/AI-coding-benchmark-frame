import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Badge, Card, ErrorBox, Loading, PageHeader } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { Role, User } from "../lib/types";

interface SettingsOut {
  version: string;
  env: string;
  database_backend: string;
  execution: Record<string, string | number | boolean | null>;
  static_analysis_tools: string[];
  auth: { jwt_secret_configured: boolean; token_minutes: number };
  embedded_worker: boolean;
  cors_origins: string[];
  users: number;
}

export function SettingsPage() {
  const s = useQuery({ queryKey: ["settings"], queryFn: () => api<SettingsOut>("/settings") });
  return (
    <>
      <PageHeader title="Settings" subtitle="Read-only view of the server configuration. Change it through environment variables (see .env.example) and restart." />
      {s.isLoading ? (
        <Loading />
      ) : s.error ? (
        <ErrorBox error={s.error} />
      ) : (
        <div className="grid gap-4 xl:grid-cols-2">
          <Card title="Execution sandbox">
            <div className="mb-2 text-[13px]">
              {s.data!.execution.available ? (
                <span style={{ color: "var(--status-good)" }}>✓ available</span>
              ) : (
                <span style={{ color: "var(--status-critical)" }}>✕ unavailable</span>
              )}{" "}
              <span className="muted">{String(s.data!.execution.detail ?? "")}</span>
            </div>
            <p className="muted mb-2 text-[12px]">
              Checked from the API process. In the Docker Compose deployment only the worker has Docker access, so this check can report the sandbox as unavailable
              while the worker runs jobs normally.
            </p>
            <KV rows={Object.entries(s.data!.execution).filter(([k]) => k !== "available" && k !== "detail")} />
            {s.data!.execution.mode === "safe" && (
              <p className="mt-2 text-[13px]" style={{ color: "var(--status-serious)" }}>
                ! Safe mode validates and statically analyses code without executing it. No tests or performance are measured in this mode.
              </p>
            )}
          </Card>
          <Card title="Server">
            <KV
              rows={[
                ["version", s.data!.version],
                ["environment", s.data!.env],
                ["database", s.data!.database_backend],
                ["embedded worker", String(s.data!.embedded_worker)],
                ["static analysis tools", s.data!.static_analysis_tools.join(", ")],
                ["JWT secret configured", String(s.data!.auth.jwt_secret_configured)],
                ["token lifetime", `${s.data!.auth.token_minutes} min`],
                ["CORS origins", s.data!.cors_origins.join(", ") || "(none)"],
              ]}
            />
          </Card>
          <UsersCard />
        </div>
      )}
    </>
  );
}

function KV({ rows }: { rows: [string, unknown][] }) {
  return (
    <table className="data text-[13px]">
      <tbody>
        {rows.map(([k, v]) => (
          <tr key={k}>
            <td className="muted w-48">{k.replace(/_/g, " ")}</td>
            <td className="mono">{v === null || v === undefined ? "—" : String(v)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function UsersCard() {
  const client = useQueryClient();
  const { user: me } = useAuth();
  const users = useQuery({ queryKey: ["users"], queryFn: () => api<{ items: User[] }>("/users?page_size=200") });
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("reviewer");
  const create = useMutation({
    mutationFn: () => api<User>("/users", { method: "POST", json: { email, display_name: name, password, role } }),
    onSuccess: () => {
      setEmail("");
      setName("");
      setPassword("");
      client.invalidateQueries({ queryKey: ["users"] });
    },
  });
  const update = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Partial<User> }) => api(`/users/${id}`, { method: "PATCH", json: patch }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["users"] }),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };

  return (
    <Card title="Users" className="xl:col-span-2">
      {users.isLoading ? (
        <Loading />
      ) : users.error ? (
        <ErrorBox error={users.error} />
      ) : (
        <table className="data mb-4">
          <thead>
            <tr>
              <th>Email</th>
              <th>Name</th>
              <th>Role</th>
              <th>Status</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {users.data!.items.map((u) => (
              <tr key={u.id}>
                <td>{u.email}</td>
                <td>{u.display_name}</td>
                <td>
                  {u.id === me?.id ? (
                    <Badge>{u.role}</Badge>
                  ) : (
                    <select className="input" value={u.role} onChange={(e) => update.mutate({ id: u.id, patch: { role: e.target.value as Role } })} aria-label={`Role of ${u.email}`}>
                      <option value="admin">admin</option>
                      <option value="reviewer">reviewer</option>
                      <option value="viewer">viewer</option>
                    </select>
                  )}
                </td>
                <td>{u.is_active ? "active" : "disabled"}</td>
                <td>
                  {u.id !== me?.id && (
                    <button className="btn text-[12px]" onClick={() => update.mutate({ id: u.id, patch: { is_active: !u.is_active } })}>
                      {u.is_active ? "Disable" : "Enable"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {update.error && <ErrorBox error={update.error} />}
      <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
        <input className="input" type="email" placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} required aria-label="New user email" />
        <input className="input" placeholder="display name" value={name} onChange={(e) => setName(e.target.value)} required aria-label="New user name" />
        <input className="input" type="password" placeholder="initial password (min 8)" minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="new-password" aria-label="New user password" />
        <select className="input" value={role} onChange={(e) => setRole(e.target.value as Role)} aria-label="New user role">
          <option value="reviewer">reviewer</option>
          <option value="viewer">viewer</option>
          <option value="admin">admin</option>
        </select>
        <button className="btn btn-primary" disabled={create.isPending}>
          Add user
        </button>
      </form>
      {create.error && <div className="mt-2"><ErrorBox error={create.error} /></div>}
    </Card>
  );
}
