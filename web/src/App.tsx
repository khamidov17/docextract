import { useEffect, useState } from "react";
import { NavLink, Route, Routes, Navigate } from "react-router-dom";
import { api } from "./api";
import type { Stats } from "./types";
import { fmtPct, usePoll } from "./util";
import Upload from "./pages/Upload";
import Queue from "./pages/Queue";
import Review from "./pages/Review";

function useTheme() {
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem("theme");
    if (saved === "light" || saved === "dark") return saved;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);
  return [theme, () => setTheme(theme === "dark" ? "light" : "dark")] as const;
}

function StatsStrip() {
  const [s, setS] = useState<Stats | null>(null);
  usePoll(() => api.stats().then(setS).catch(() => {}), 5000, []);
  const items: [string, string][] = [
    ["Auto-approve rate", fmtPct(s?.auto_approve_rate)],
    ["Docs today", s ? String(s.docs_today) : "-"],
    ["Avg cost / doc", s?.avg_cost_usd != null ? `$${s.avg_cost_usd.toFixed(4)}` : "-"],
    ["Needs review", s ? String(s.counts?.needs_review ?? 0) : "-"],
  ];
  return (
    <div className="strip">
      {items.map(([k, v]) => (
        <div className="stat" key={k}>
          <span className="stat-v">{v}</span>
          <span className="stat-k">{k}</span>
        </div>
      ))}
    </div>
  );
}

export default function App() {
  const [theme, toggle] = useTheme();
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden>
            <rect width="32" height="32" rx="7" fill="var(--accent)" />
            <path d="M9 8h10l4 4v12H9z" fill="none" stroke="#fff" strokeWidth="2" />
            <path d="M12 16h8M12 20h6" stroke="#fff" strokeWidth="2" strokeLinecap="round" />
          </svg>
          DocExtract
        </div>
        <nav>
          <NavLink to="/" end>Upload</NavLink>
          <NavLink to="/queue">Queue</NavLink>
          <a href="/api/export.csv">Export CSV</a>
          <a href="/api/export.json">JSON</a>
        </nav>
        <button className="icon-btn" onClick={toggle} aria-label="Toggle theme" title="Toggle theme">
          {theme === "dark" ? "☀" : "☾"}
        </button>
      </header>
      <StatsStrip />
      <main>
        <Routes>
          <Route path="/" element={<Upload />} />
          <Route path="/queue" element={<Queue />} />
          <Route path="/documents/:id" element={<Review />} />
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </main>
    </div>
  );
}
