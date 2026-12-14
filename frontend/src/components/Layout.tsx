import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../lib/auth";
import type { Role } from "../lib/types";

const NAV: { to: string; label: string; roles: Role[] }[] = [
  { to: "/", label: "Overview", roles: ["admin", "viewer", "reviewer"] },
  { to: "/tasks", label: "Tasks", roles: ["admin", "viewer", "reviewer"] },
  { to: "/candidates", label: "Candidates", roles: ["admin", "viewer"] },
  { to: "/results", label: "Results", roles: ["admin", "viewer"] },
  { to: "/performance", label: "Performance", roles: ["admin", "viewer"] },
  { to: "/review", label: "Review workspace", roles: ["admin", "reviewer"] },
  { to: "/reports", label: "Reports", roles: ["admin", "viewer"] },
  { to: "/dataset", label: "Dataset", roles: ["admin"] },
  { to: "/settings", label: "Settings", roles: ["admin"] },
];

function useTheme() {
  const [theme, setTheme] = useState<"light" | "dark">(
    () => (localStorage.getItem("aicb.theme") as "light" | "dark" | null) ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  );
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("aicb.theme", theme);
  }, [theme]);
  return [theme, setTheme] as const;
}

export function Layout() {
  const { user, logout } = useAuth();
  const [theme, setTheme] = useTheme();
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 flex h-screen w-56 shrink-0 flex-col border-r px-3 py-4" style={{ borderColor: "var(--border)", background: "var(--surface-1)" }}>
        <div className="mb-5 px-2">
          <div className="text-[15px] font-semibold leading-tight">AI Coding Benchmark</div>
          <div className="muted text-[12px]">evaluation & review</div>
        </div>
        <nav className="flex flex-col gap-0.5">
          {NAV.filter((n) => user && n.roles.includes(user.role)).map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.to === "/"}
              className={({ isActive }) => `rounded-md px-2 py-1.5 text-[14px] ${isActive ? "font-semibold" : ""}`}
              style={({ isActive }) => (isActive ? { background: "var(--surface-2)", color: "var(--accent)" } : undefined)}
            >
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto space-y-2 px-2 text-[12px]">
          <button className="btn w-full text-[12px]" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
            {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
          <div className="muted truncate" title={user?.email}>
            {user?.display_name} · {user?.role}
          </div>
          <button className="btn w-full text-[12px]" onClick={logout}>
            Sign out
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 px-8 py-6">
        <Outlet />
      </main>
    </div>
  );
}
