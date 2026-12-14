import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, StrictMode, Suspense, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Loading } from "./components/ui";
import "./index.css";
const CandidatesPage = lazy(() => import("./pages/Candidates").then((m) => ({ default: m.CandidatesPage })));
const ComparePage = lazy(() => import("./pages/Compare").then((m) => ({ default: m.ComparePage })));
const DatasetPage = lazy(() => import("./pages/Dataset").then((m) => ({ default: m.DatasetPage })));
const EvaluationPage = lazy(() => import("./pages/Evaluation").then((m) => ({ default: m.EvaluationPage })));
import { LoginPage } from "./pages/Login";
const OverviewPage = lazy(() => import("./pages/Overview").then((m) => ({ default: m.OverviewPage })));
const PerformancePage = lazy(() => import("./pages/Performance").then((m) => ({ default: m.PerformancePage })));
const ReportsPage = lazy(() => import("./pages/Reports").then((m) => ({ default: m.ReportsPage })));
const ResultsPage = lazy(() => import("./pages/Results").then((m) => ({ default: m.ResultsPage })));
const ReviewQueuePage = lazy(() => import("./pages/Review").then((m) => ({ default: m.ReviewQueuePage })));
const ReviewWorkspacePage = lazy(() => import("./pages/Review").then((m) => ({ default: m.ReviewWorkspacePage })));
const SettingsPage = lazy(() => import("./pages/Settings").then((m) => ({ default: m.SettingsPage })));
const TaskDetailPage = lazy(() => import("./pages/TaskDetail").then((m) => ({ default: m.TaskDetailPage })));
const TasksPage = lazy(() => import("./pages/Tasks").then((m) => ({ default: m.TasksPage })));
import { AuthProvider, useAuth } from "./lib/auth";
import type { Role } from "./lib/types";

document.documentElement.dataset.theme =
  localStorage.getItem("aicb.theme") ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: (n, err: any) => n < 2 && !(err?.status >= 400 && err?.status < 500), staleTime: 15_000 } },
});

function Guard({ roles, children }: { roles?: Role[]; children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <Loading />;
  if (!user) return <Navigate to="/login" replace />;
  if (roles && !roles.includes(user.role)) return <div className="muted p-8">Your role ({user.role}) cannot open this page.</div>;
  return <>{children}</>;
}

const VA: Role[] = ["admin", "viewer"];

function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <Guard>
            <Layout />
          </Guard>
        }
      >
        <Route index element={<OverviewPage />} />
        <Route path="tasks" element={<TasksPage />} />
        <Route path="tasks/:key" element={<TaskDetailPage />} />
        <Route path="candidates" element={<Guard roles={VA}><CandidatesPage /></Guard>} />
        <Route path="results" element={<Guard roles={VA}><ResultsPage /></Guard>} />
        <Route path="results/:id" element={<Guard roles={VA}><EvaluationPage /></Guard>} />
        <Route path="compare" element={<Guard roles={VA}><ComparePage /></Guard>} />
        <Route path="performance" element={<Guard roles={VA}><PerformancePage /></Guard>} />
        <Route path="review" element={<Guard roles={["admin", "reviewer"]}><ReviewQueuePage /></Guard>} />
        <Route path="review/:key" element={<Guard roles={["admin", "reviewer"]}><ReviewWorkspacePage /></Guard>} />
        <Route path="reports" element={<Guard roles={VA}><ReportsPage /></Guard>} />
        <Route path="dataset" element={<Guard roles={["admin"]}><DatasetPage /></Guard>} />
        <Route path="settings" element={<Guard roles={["admin"]}><SettingsPage /></Guard>} />
        <Route path="*" element={<div className="muted p-8">Page not found.</div>} />
      </Route>
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <Suspense fallback={<Loading />}>
            <App />
          </Suspense>
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  </StrictMode>,
);
