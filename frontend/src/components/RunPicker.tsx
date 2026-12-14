import { fmtDate } from "../lib/format";
import type { Run } from "../lib/types";

export function RunPicker({ runs, value, onChange }: { runs: Run[]; value: string; onChange: (id: string) => void }) {
  const completed = runs.filter((r) => r.status === "completed");
  if (!completed.length) return <span className="muted text-[13px]">No completed runs</span>;
  return (
    <label className="flex items-center gap-2 text-[13px]">
      <span className="muted">Run</span>
      <select className="input max-w-[340px]" value={value} onChange={(e) => onChange(e.target.value)}>
        {completed.map((r) => (
          <option key={r.id} value={r.id}>
            {r.name ?? r.id.slice(0, 8)} · {fmtDate(r.finished_at)} · {r.executor}
          </option>
        ))}
      </select>
    </label>
  );
}
