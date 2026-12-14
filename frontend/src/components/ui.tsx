import type { ReactNode } from "react";
import { ApiError } from "../lib/api";
import { humanize } from "../lib/format";
import type { Tier } from "../lib/types";

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold">{title}</h1>
        {subtitle && <div className="muted mt-1">{subtitle}</div>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, children, actions, className = "" }: { title?: ReactNode; children: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <section className={`card p-4 ${className}`}>
      {(title || actions) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          {title && <h2 className="text-[15px] font-semibold">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="card px-4 py-3">
      <div className="text-2xl font-semibold tabular-nums">{value}</div>
      <div className="muted text-[13px]">{label}</div>
      {hint && <div className="muted mt-1 text-[12px]">{hint}</div>}
    </div>
  );
}

// Status colors always travel with an icon and a text label (never color alone).
const TIER_STYLE: Record<Tier, { icon: string; color: string; label: string }> = {
  all_passed: { icon: "✓", color: "var(--status-good)", label: "all passed" },
  partial: { icon: "!", color: "var(--status-warning)", label: "partial" },
  critical_failure: { icon: "✕", color: "var(--status-critical)", label: "critical failure" },
  not_evaluable: { icon: "–", color: "var(--status-neutral)", label: "not evaluable" },
};

export const TIERS: Tier[] = ["all_passed", "partial", "critical_failure", "not_evaluable"];
export const tierColor = (t: Tier) => TIER_STYLE[t].color;
export const tierLabel = (t: Tier) => TIER_STYLE[t].label;

export function TierBadge({ tier }: { tier: Tier | null }) {
  if (!tier) return <span className="muted">—</span>;
  const s = TIER_STYLE[tier];
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[13px] font-medium">
      <span
        aria-hidden
        className="inline-flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold text-white"
        style={{ background: s.color }}
      >
        {s.icon}
      </span>
      {s.label}
    </span>
  );
}

const TEST_STATUS: Record<string, { icon: string; color: string }> = {
  passed: { icon: "✓", color: "var(--status-good)" },
  failed: { icon: "✕", color: "var(--status-critical)" },
  error: { icon: "✕", color: "var(--status-critical)" },
  wrong_exception: { icon: "✕", color: "var(--status-critical)" },
  missing_exception: { icon: "✕", color: "var(--status-critical)" },
  timeout: { icon: "⏱", color: "var(--status-serious)" },
  memory_error: { icon: "▲", color: "var(--status-serious)" },
  crashed: { icon: "✕", color: "var(--status-critical)" },
  skipped: { icon: "–", color: "var(--status-neutral)" },
};

export function TestStatus({ status }: { status: string }) {
  const s = TEST_STATUS[status] ?? { icon: "?", color: "var(--status-neutral)" };
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap text-[13px]">
      <span aria-hidden style={{ color: s.color }} className="font-bold">
        {s.icon}
      </span>
      {humanize(status)}
    </span>
  );
}

export function Badge({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span title={title} className="inline-block whitespace-nowrap rounded border px-1.5 py-px text-[12px]" style={{ borderColor: "var(--border)", background: "var(--surface-2)" }}>
      {children}
    </span>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return <div className="muted py-8 text-center">{label}</div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  const msg = error instanceof ApiError ? `${error.message} (${error.code})` : error instanceof Error ? error.message : String(error);
  return (
    <div role="alert" className="rounded-md border px-3 py-2 text-[13px]" style={{ borderColor: "var(--status-critical)", color: "var(--status-critical)" }}>
      {msg}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="muted py-8 text-center">{children}</div>;
}

export function Pagination({ page, pages, total, onPage }: { page: number; pages: number; total: number; onPage: (p: number) => void }) {
  if (pages <= 1) return <div className="muted mt-3 text-[13px]">{total} item(s)</div>;
  return (
    <div className="mt-3 flex items-center gap-2 text-[13px]">
      <button className="btn" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        Previous
      </button>
      <span className="muted">
        Page {page} of {pages} · {total} items
      </span>
      <button className="btn" disabled={page >= pages} onClick={() => onPage(page + 1)}>
        Next
      </button>
    </div>
  );
}

export function Select({
  value,
  onChange,
  options,
  label,
}: {
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[];
  label: string;
}) {
  return (
    <label className="flex items-center gap-2 text-[13px]">
      <span className="muted">{label}</span>
      <select className="input" value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

export function ScoreBar({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  return (
    <span className="inline-flex items-center gap-2" title={`${value.toFixed(1)} / 100`}>
      <span className="relative inline-block h-1.5 w-14 overflow-hidden rounded" style={{ background: "var(--grid)" }}>
        <span className="absolute inset-y-0 left-0 rounded" style={{ width: `${Math.max(0, Math.min(100, value))}%`, background: "var(--seq-2)" }} />
      </span>
      <span className="tabular-nums">{value.toFixed(0)}</span>
    </span>
  );
}
