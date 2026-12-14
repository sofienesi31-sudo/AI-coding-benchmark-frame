import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api } from "./api";
import type { Page, Run } from "./types";

export function useRuns(status?: string) {
  return useQuery({
    queryKey: ["runs", status],
    queryFn: () => api<Page<Run>>(`/benchmark/runs?page_size=100${status ? `&status_filter=${status}` : ""}`),
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "queued" || r.status === "running") ? 3000 : false),
  });
}

/** Selected run id, kept in the URL (?run=) so views are shareable. Defaults to the latest completed run. */
export function useSelectedRun() {
  const [params, setParams] = useSearchParams();
  const runs = useRuns();
  const completed = (runs.data?.items ?? []).filter((r) => r.status === "completed");
  const runId = params.get("run") ?? completed[0]?.id ?? "";
  const setRun = (id: string) => {
    const next = new URLSearchParams(params);
    next.set("run", id);
    setParams(next, { replace: true });
  };
  return { runId, setRun, runs: runs.data?.items ?? [], completed, loading: runs.isLoading };
}
