export const fmt = (v: number | null | undefined, digits = 1) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : v.toFixed(digits);

export const fmtMs = (v: number | null | undefined) => {
  if (v === null || v === undefined) return "—";
  if (v < 0.01) return `${(v * 1000).toFixed(1)} µs`;
  if (v < 1000) return `${v.toFixed(v < 10 ? 3 : 1)} ms`;
  return `${(v / 1000).toFixed(2)} s`;
};

export const fmtBytes = (v: number | null | undefined) => {
  if (v === null || v === undefined) return "—";
  if (v < 1024) return `${v} B`;
  if (v < 1024 ** 2) return `${(v / 1024).toFixed(1)} KiB`;
  return `${(v / 1024 ** 2).toFixed(2)} MiB`;
};

export const fmtDate = (iso: string | null | undefined) => {
  if (!iso) return "—";
  const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return d.toLocaleString();
};

export const pct = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined ? "—" : `${(v * 100).toFixed(digits)}%`;

export const humanize = (s: string | null | undefined) => (s ? s.replace(/_/g, " ") : "—");

export const COMPONENTS = ["correctness", "performance", "memory", "static_quality", "coverage", "human_review"] as const;
