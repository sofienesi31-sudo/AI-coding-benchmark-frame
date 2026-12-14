import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { Code } from "../components/Code";
import { Badge, Card, ErrorBox, Loading, PageHeader, Pagination } from "../components/ui";
import { api } from "../lib/api";
import { humanize } from "../lib/format";
import type { Criterion, Page } from "../lib/types";

interface QueueItem {
  task_key: string;
  title: string;
  category: string;
  difficulty: string;
  candidates: number;
  reviewed_by_me: number;
}

interface Rubric {
  version: string;
  criteria: Criterion[];
  pairwise_choices: string[];
}

interface MyReview {
  confidence: number;
  overall_comment: string | null;
  scores: { criterion: string; score: number; justification: string; evidence: string | null }[];
  updated_at: string | null;
}

interface Workspace {
  task: { task_key: string; title: string; description: string; input_spec: string; output_spec: string; constraints: string[]; expected_behavior: string; difficulty: string; entry_point: string };
  candidates: { label: string; code: string; my_review: MyReview | null }[];
  blinding: string;
}

interface Pair {
  label_a: string;
  label_b: string;
  my_choice: string | null;
  my_justification: string | null;
}

export function ReviewQueuePage() {
  const navigate = useNavigate();
  const [page, setPage] = useState(1);
  const q = useQuery({ queryKey: ["review-queue", page], queryFn: () => api<Page<QueueItem>>(`/reviews/queue?page=${page}&page_size=50`), placeholderData: keepPreviousData });
  return (
    <>
      <PageHeader title="Review workspace" subtitle="Blind review: candidates are shown under shuffled labels. Their names, dataset labels and automated results are hidden until you submit." />
      <Card>
        {q.isLoading ? (
          <Loading />
        ) : q.error ? (
          <ErrorBox error={q.error} />
        ) : (
          <>
            <table className="data">
              <thead>
                <tr>
                  <th>Task</th>
                  <th>Category</th>
                  <th>Difficulty</th>
                  <th className="num">Reviewed by me</th>
                </tr>
              </thead>
              <tbody>
                {q.data!.items.map((t) => (
                  <tr key={t.task_key} className="row-link" onClick={() => navigate(`/review/${t.task_key}`)}>
                    <td>
                      <span className="mono">{t.task_key}</span> {t.title}
                    </td>
                    <td>{humanize(t.category)}</td>
                    <td>
                      <Badge>{t.difficulty}</Badge>
                    </td>
                    <td className="num">
                      {t.reviewed_by_me === t.candidates ? "✓ " : ""}
                      {t.reviewed_by_me}/{t.candidates}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pagination page={q.data!.page} pages={q.data!.pages} total={q.data!.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}

export function ReviewWorkspacePage() {
  const { key = "" } = useParams();
  const ws = useQuery({ queryKey: ["workspace", key], queryFn: () => api<Workspace>(`/reviews/tasks/${key}`) });
  const rubric = useQuery({ queryKey: ["rubric"], queryFn: () => api<Rubric>("/reviews/rubric"), staleTime: Infinity });
  const [tab, setTab] = useState<"rubric" | "pairwise">("rubric");
  const [label, setLabel] = useState<string>("");
  useEffect(() => {
    if (!label && ws.data?.candidates.length) setLabel(ws.data.candidates[0].label);
  }, [ws.data, label]);

  if (ws.isLoading || rubric.isLoading) return <Loading />;
  if (ws.error) return <ErrorBox error={ws.error} />;
  if (rubric.error) return <ErrorBox error={rubric.error} />;
  const w = ws.data!;
  const current = w.candidates.find((c) => c.label === label);

  return (
    <>
      <PageHeader
        title={`Review · ${w.task.task_key} · ${w.task.title}`}
        subtitle={w.blinding}
        actions={
          <div className="flex gap-1">
            <button className={`btn ${tab === "rubric" ? "btn-primary" : ""}`} onClick={() => setTab("rubric")}>
              Rubric scoring
            </button>
            <button className={`btn ${tab === "pairwise" ? "btn-primary" : ""}`} onClick={() => setTab("pairwise")}>
              Pairwise A/B
            </button>
          </div>
        }
      />
      <details className="card mb-4 p-4">
        <summary className="cursor-pointer font-semibold">Task specification</summary>
        <p className="mt-2 whitespace-pre-line">{w.task.description}</p>
        <dl className="mt-2 grid grid-cols-[140px_1fr] gap-y-1 text-[13px]">
          <dt className="muted">Entry point</dt>
          <dd className="mono">{w.task.entry_point}</dd>
          <dt className="muted">Input</dt>
          <dd className="mono">{w.task.input_spec}</dd>
          <dt className="muted">Output</dt>
          <dd className="mono">{w.task.output_spec}</dd>
          <dt className="muted">Expected</dt>
          <dd>{w.task.expected_behavior}</dd>
          <dt className="muted">Constraints</dt>
          <dd>{w.task.constraints.join(" · ")}</dd>
        </dl>
      </details>
      {tab === "rubric" ? (
        <>
          <div className="mb-3 flex flex-wrap gap-2" role="tablist">
            {w.candidates.map((c) => (
              <button key={c.label} role="tab" aria-selected={c.label === label} className={`btn ${c.label === label ? "btn-primary" : ""}`} onClick={() => setLabel(c.label)}>
                {c.label} {c.my_review ? "✓" : ""}
              </button>
            ))}
          </div>
          {current && (
            <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <div className="min-w-0">
                <Code code={current.code} maxHeight={900} />
              </div>
              <RubricForm key={`${key}-${current.label}`} taskKey={key} label={current.label} criteria={rubric.data!.criteria} existing={current.my_review} />
            </div>
          )}
        </>
      ) : (
        <PairwisePanel taskKey={key} codeByLabel={Object.fromEntries(w.candidates.map((c) => [c.label, c.code]))} />
      )}
    </>
  );
}

type Draft = Record<string, { score: number | null; justification: string; evidence: string }>;

function RubricForm({ taskKey, label, criteria, existing }: { taskKey: string; label: string; criteria: Criterion[]; existing: MyReview | null }) {
  const client = useQueryClient();
  const started = useRef(Date.now());
  const [draft, setDraft] = useState<Draft>(() =>
    Object.fromEntries(
      criteria.map((c) => {
        const s = existing?.scores.find((x) => x.criterion === c.id);
        return [c.id, { score: s?.score ?? null, justification: s?.justification ?? "", evidence: s?.evidence ?? "" }];
      }),
    ),
  );
  const [comment, setComment] = useState(existing?.overall_comment ?? "");
  const [confidence, setConfidence] = useState(existing?.confidence ?? 3);
  const complete = useMemo(() => criteria.every((c) => draft[c.id].score !== null && draft[c.id].justification.trim().length >= 10), [criteria, draft]);
  const save = useMutation({
    mutationFn: () =>
      api(`/reviews/tasks/${taskKey}/candidates/${encodeURIComponent(label)}`, {
        method: "PUT",
        json: {
          scores: criteria.map((c) => ({ criterion: c.id, score: draft[c.id].score, justification: draft[c.id].justification.trim(), evidence: draft[c.id].evidence.trim() || null })),
          overall_comment: comment.trim() || null,
          confidence,
          time_spent_s: Math.round((Date.now() - started.current) / 1000),
        },
      }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["workspace", taskKey] });
      client.invalidateQueries({ queryKey: ["review-queue"] });
    },
  });
  const set = (id: string, patch: Partial<Draft[string]>) => setDraft((d) => ({ ...d, [id]: { ...d[id], ...patch } }));

  return (
    <div className="space-y-3">
      {criteria.map((c) => (
        <fieldset key={c.id} className="card p-3">
          <legend className="sr-only">{c.name}</legend>
          <div className="font-semibold">{c.name}</div>
          <div className="muted mb-2 text-[13px]">{c.question}</div>
          <div className="mb-2 flex flex-wrap gap-1" role="radiogroup" aria-label={`${c.name} score`}>
            {[1, 2, 3, 4, 5].map((n) => (
              <button
                key={n}
                type="button"
                role="radio"
                aria-checked={draft[c.id].score === n}
                title={c.anchors[String(n)]}
                className={`btn min-w-9 ${draft[c.id].score === n ? "btn-primary" : ""}`}
                onClick={() => set(c.id, { score: n })}
              >
                {n}
              </button>
            ))}
          </div>
          {draft[c.id].score !== null && <div className="mb-2 text-[12.5px]">{c.anchors[String(draft[c.id].score)]}</div>}
          <textarea
            className="input w-full text-[13px]"
            rows={2}
            placeholder="Justification (required, at least 10 characters)"
            value={draft[c.id].justification}
            onChange={(e) => set(c.id, { justification: e.target.value })}
          />
          <input className="input mt-1 w-full text-[13px]" placeholder="Evidence (optional): line numbers, a failing input…" value={draft[c.id].evidence} onChange={(e) => set(c.id, { evidence: e.target.value })} />
        </fieldset>
      ))}
      <div className="card space-y-2 p-3">
        <textarea className="input w-full text-[13px]" rows={3} placeholder="Overall comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} />
        <label className="flex items-center gap-2 text-[13px]">
          <span className="muted">Confidence</span>
          <select className="input" value={confidence} onChange={(e) => setConfidence(Number(e.target.value))}>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        {save.error && <ErrorBox error={save.error} />}
        {save.isSuccess && <div className="text-[13px]" style={{ color: "var(--status-good)" }}>✓ Review saved</div>}
        <button className="btn btn-primary" disabled={!complete || save.isPending} onClick={() => save.mutate()}>
          {existing ? "Update review" : "Submit review"}
        </button>
        {!complete && <p className="muted text-[12px]">Score every criterion and justify each score to submit.</p>}
      </div>
    </div>
  );
}

const CHOICES: { value: string; label: string }[] = [
  { value: "a_better", label: "A is better" },
  { value: "b_better", label: "B is better" },
  { value: "equivalent", label: "Equivalent" },
  { value: "both_poor", label: "Both poor" },
  { value: "insufficient_evidence", label: "Insufficient evidence" },
];

function PairwisePanel({ taskKey, codeByLabel }: { taskKey: string; codeByLabel: Record<string, string> }) {
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["pairs", taskKey], queryFn: () => api<{ pairs: Pair[] }>(`/reviews/tasks/${taskKey}/pairs`) });
  const [index, setIndex] = useState(0);
  const [choice, setChoice] = useState("");
  const [justification, setJustification] = useState("");
  const pairs = q.data?.pairs ?? [];
  const pair = pairs[index];
  useEffect(() => {
    setChoice(pair?.my_choice ?? "");
    setJustification(pair?.my_justification ?? "");
  }, [pair?.label_a, pair?.label_b, pair?.my_choice, pair?.my_justification]);
  const save = useMutation({
    mutationFn: () => api(`/reviews/tasks/${taskKey}/pairs`, { method: "PUT", json: { label_a: pair.label_a, label_b: pair.label_b, choice, justification: justification.trim() } }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["pairs", taskKey] });
      if (index < pairs.length - 1) setIndex(index + 1);
    },
  });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  if (!pair) return <p className="muted">This task has fewer than two candidates.</p>;
  const done = pairs.filter((p) => p.my_choice).length;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        {pairs.map((p, i) => (
          <button key={`${p.label_a}-${p.label_b}`} className={`btn text-[12px] ${i === index ? "btn-primary" : ""}`} onClick={() => setIndex(i)}>
            Pair {i + 1} {p.my_choice ? "✓" : ""}
          </button>
        ))}
        <span className="muted">
          {done}/{pairs.length} judged
        </span>
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        {[pair.label_a, pair.label_b].map((l, i) => (
          <div key={l} className="min-w-0">
            <div className="mb-1 font-semibold">
              {i === 0 ? "A" : "B"} <span className="muted font-normal">({l})</span>
            </div>
            <Code code={codeByLabel[l] ?? ""} maxHeight={560} />
          </div>
        ))}
      </div>
      <div className="card space-y-2 p-3">
        <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Pairwise judgment">
          {CHOICES.map((c) => (
            <button key={c.value} role="radio" aria-checked={choice === c.value} className={`btn ${choice === c.value ? "btn-primary" : ""}`} onClick={() => setChoice(c.value)}>
              {c.label}
            </button>
          ))}
        </div>
        <textarea className="input w-full text-[13px]" rows={2} placeholder="Justification (required, at least 10 characters)" value={justification} onChange={(e) => setJustification(e.target.value)} />
        {save.error && <ErrorBox error={save.error} />}
        <button className="btn btn-primary" disabled={!choice || justification.trim().length < 10 || save.isPending} onClick={() => save.mutate()}>
          Save judgment
        </button>
      </div>
    </div>
  );
}
