import { useCallback, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { DocRow } from "../types";
import { StatusPill } from "../components/Badge";
import { usePoll, fmtMoney } from "../util";

export default function Upload() {
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [rows, setRows] = useState<DocRow[]>([]);
  const input = useRef<HTMLInputElement>(null);

  const refresh = useCallback(() => {
    api.list("all", "").then((r) => setRows(r.items.slice(0, 30))).catch(() => {});
  }, []);
  usePoll(refresh, 2000, []);

  async function send(files: File[]) {
    if (!files.length) return;
    setBusy(true);
    setErr(null);
    try {
      await api.upload(files);
      refresh();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page narrow">
      <h1>Upload documents</h1>
      <p className="muted">Invoices and receipts as PDF, PNG or JPEG. Duplicates are detected by content hash.</p>
      <div
        className={`drop ${over ? "over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); send(Array.from(e.dataTransfer.files)); }}
        onClick={() => input.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
      >
        <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 16V4M7 9l5-5 5 5M4 16v3a1 1 0 001 1h14a1 1 0 001-1v-3" />
        </svg>
        <strong>{busy ? "Uploading..." : "Drop files here or click to browse"}</strong>
        <span className="muted">Many files at once are fine</span>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
          onChange={(e) => { send(Array.from(e.target.files ?? [])); e.target.value = ""; }}
        />
      </div>
      {err && <div className="banner err">{err}</div>}

      <h2>Recent documents</h2>
      {rows.length === 0 ? (
        <div className="empty">Nothing uploaded yet.</div>
      ) : (
        <ul className="feed">
          {rows.map((r) => (
            <li key={r.id}>
              <Link to={`/documents/${r.id}`}>{r.filename}</Link>
              <span className="muted grow">{r.vendor_name ?? ""}</span>
              <span className="num">{r.total ? fmtMoney(r.total, r.currency) : ""}</span>
              <StatusPill status={r.status} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
