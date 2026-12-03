import { useCallback, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import type { DocList } from "../types";
import { ConfBadge, StatusPill } from "../components/Badge";
import { STATUS_LABEL, fmtMoney, usePoll } from "../util";

const TABS = ["all", "needs_review", "auto_approved", "approved", "processing", "queued", "failed"] as const;

export default function Queue() {
  const nav = useNavigate();
  const [tab, setTab] = useState<string>("needs_review");
  const [q, setQ] = useState("");
  const [data, setData] = useState<DocList | null>(null);
  const load = useCallback(() => {
    api.list(tab, q).then(setData).catch(() => {});
  }, [tab, q]);
  usePoll(load, 3000, [tab, q]);

  return (
    <div className="page">
      <div className="row between">
        <h1>Queue</h1>
        <input className="search" placeholder="Search vendor, number, filename" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="tabs">
        {TABS.map((t) => (
          <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {t === "all" ? "All" : STATUS_LABEL[t]}
            <span className="count">{data?.counts?.[t] ?? 0}</span>
          </button>
        ))}
      </div>
      <div className="card flush">
        <table className="tbl">
          <thead>
            <tr>
              <th>Vendor</th><th>Number</th><th>Date</th><th className="r">Total</th><th>Min conf.</th><th>Status</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((r) => (
              <tr key={r.id} onClick={() => nav(`/documents/${r.id}`)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && nav(`/documents/${r.id}`)}>
                <td>
                  <div className="strong">{r.vendor_name ?? <span className="muted">{r.filename}</span>}</div>
                  {r.vendor_name && <div className="muted small">{r.filename}</div>}
                </td>
                <td>{r.invoice_number ?? "-"}</td>
                <td>{r.issue_date ?? "-"}</td>
                <td className="r num">{fmtMoney(r.total, r.currency)}</td>
                <td><ConfBadge value={r.min_confidence} /></td>
                <td><StatusPill status={r.status} /></td>
              </tr>
            ))}
          </tbody>
        </table>
        {data && data.items.length === 0 && <div className="empty">No documents here.</div>}
      </div>
    </div>
  );
}
