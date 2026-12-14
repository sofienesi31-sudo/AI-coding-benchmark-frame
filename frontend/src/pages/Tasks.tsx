import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Badge, Card, ErrorBox, Loading, PageHeader, Pagination, Select } from "../components/ui";
import { api, qs } from "../lib/api";
import { humanize } from "../lib/format";
import type { Page, TaskSummary } from "../lib/types";

interface Facets {
  categories: Record<string, Record<string, number>>;
  difficulties: Record<string, number>;
}

export function TasksPage() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [subcategory, setSubcategory] = useState("");
  const [difficulty, setDifficulty] = useState("");
  const [page, setPage] = useState(1);
  const facets = useQuery({ queryKey: ["facets"], queryFn: () => api<Facets>("/tasks/facets") });
  const tasks = useQuery({
    queryKey: ["tasks", q, category, subcategory, difficulty, page],
    queryFn: () => api<Page<TaskSummary> & { dataset_version: string }>(`/tasks${qs({ q, category, subcategory, difficulty, page, page_size: 25 })}`),
    placeholderData: keepPreviousData,
  });
  const cats = facets.data?.categories ?? {};
  const subs = category ? Object.keys(cats[category] ?? {}) : [];
  const reset = (fn: () => void) => {
    fn();
    setPage(1);
  };

  return (
    <>
      <PageHeader title="Tasks" subtitle={tasks.data ? `Dataset v${tasks.data.dataset_version}` : undefined} />
      <Card>
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <input className="input w-64" placeholder="Search title, key or description" value={q} onChange={(e) => reset(() => setQ(e.target.value))} aria-label="Search tasks" />
          <Select
            label="Category"
            value={category}
            onChange={(v) => reset(() => { setCategory(v); setSubcategory(""); })}
            options={[{ value: "", label: "All" }, ...Object.keys(cats).map((c) => ({ value: c, label: humanize(c) }))]}
          />
          {subs.length > 0 && (
            <Select label="Subcategory" value={subcategory} onChange={(v) => reset(() => setSubcategory(v))} options={[{ value: "", label: "All" }, ...subs.map((s) => ({ value: s, label: humanize(s) }))]} />
          )}
          <Select
            label="Difficulty"
            value={difficulty}
            onChange={(v) => reset(() => setDifficulty(v))}
            options={[{ value: "", label: "All" }, ...["easy", "medium", "hard"].map((d) => ({ value: d, label: d }))]}
          />
        </div>
        {tasks.error ? (
          <ErrorBox error={tasks.error} />
        ) : tasks.isLoading ? (
          <Loading />
        ) : (
          <>
            <table className="data">
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Title</th>
                  <th>Category</th>
                  <th>Difficulty</th>
                  <th className="num">Public tests</th>
                  <th className="num">Hidden tests</th>
                  <th>Perf.</th>
                </tr>
              </thead>
              <tbody>
                {tasks.data!.items.map((t) => (
                  <tr key={t.id} className="row-link" onClick={() => navigate(`/tasks/${t.task_key}`)}>
                    <td className="mono">{t.task_key}</td>
                    <td className="font-medium">{t.title}</td>
                    <td>
                      {humanize(t.category)} <span className="muted">/ {humanize(t.subcategory)}</span>
                    </td>
                    <td>
                      <Badge>{t.difficulty}</Badge>
                    </td>
                    <td className="num">{t.public_tests}</td>
                    <td className="num">{t.hidden_tests}</td>
                    <td>{t.has_performance ? "yes" : <span className="muted">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pagination page={tasks.data!.page} pages={tasks.data!.pages} total={tasks.data!.total} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}
