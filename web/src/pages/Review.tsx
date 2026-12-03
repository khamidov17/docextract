import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import type { DocData, DocDetail, LineItem } from "../types";
import { ConfBadge, StatusPill } from "../components/Badge";
import { level } from "../util";

const FIELDS: { key: keyof DocData & string; label: string; type?: "select"; options?: string[] }[] = [
  { key: "vendor_name", label: "Vendor" },
  { key: "vendor_tax_id", label: "Vendor tax ID" },
  { key: "invoice_number", label: "Invoice number" },
  { key: "doc_type", label: "Type", type: "select", options: ["invoice", "receipt", "other"] },
  { key: "issue_date", label: "Issue date" },
  { key: "due_date", label: "Due date" },
  { key: "currency", label: "Currency" },
  { key: "bill_to_name", label: "Bill to" },
  { key: "subtotal", label: "Subtotal" },
  { key: "tax", label: "Tax" },
  { key: "total", label: "Total" },
];

const LI_COLS: (keyof LineItem)[] = ["description", "quantity", "unit_price", "amount"];

const str = (v: unknown) => (v == null ? "" : String(v));

export default function Review() {
  const { id: idParam } = useParams();
  const id = Number(idParam);
  const nav = useNavigate();
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [draft, setDraft] = useState<DocData | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [queue, setQueue] = useState<number[]>([]);
  const refs = useRef<Record<string, HTMLInputElement | HTMLSelectElement | null>>({});

  const load = useCallback(() => {
    api.get(id).then((d) => {
      setDoc(d);
      setDraft(d.extraction ? structuredClone(d.extraction.data) : null);
      setErr(null);
    }).catch((e: Error) => setErr(e.message));
  }, [id]);

  useEffect(() => {
    setDoc(null);
    setDraft(null);
    setPage(1);
    setMsg(null);
    load();
  }, [load]);

  // Keep polling while the document is still being processed.
  useEffect(() => {
    if (!doc || (doc.status !== "queued" && doc.status !== "processing")) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [doc, load]);

  useEffect(() => {
    api.list("needs_review", "").then((r) => setQueue(r.items.map((x) => x.id))).catch(() => {});
  }, [id]);

  const original = doc?.extraction?.data ?? null;
  const conf = doc?.extraction?.confidence ?? {};
  const boxes = doc?.extraction?.boxes ?? {};

  const changed = useMemo(() => {
    if (!draft || !original) return { fields: {} as Partial<DocData>, items: false, any: false };
    const fields: Record<string, string> = {};
    for (const f of FIELDS) {
      if (str(draft[f.key]) !== str(original[f.key])) fields[f.key] = str(draft[f.key]);
    }
    const items = JSON.stringify(draft.line_items) !== JSON.stringify(original.line_items);
    return { fields: fields as Partial<DocData>, items, any: Object.keys(fields).length > 0 || items };
  }, [draft, original]);

  const go = useCallback((delta: 1 | -1) => {
    if (!queue.length) return;
    const i = queue.indexOf(id);
    const next = i === -1 ? (delta === 1 ? 0 : queue.length - 1) : i + delta;
    if (next >= 0 && next < queue.length) nav(`/documents/${queue[next]}`);
  }, [queue, id, nav]);

  const save = useCallback(async () => {
    if (!draft || !changed.any) return doc;
    setBusy(true);
    setErr(null);
    try {
      const d = await api.patch(id, changed.fields, changed.items ? draft.line_items : undefined);
      setDoc(d);
      setDraft(d.extraction ? structuredClone(d.extraction.data) : draft);
      setMsg("Saved. Corrections will be used as examples for this vendor.");
      return d;
    } catch (e) {
      setErr((e as Error).message);
      return null;
    } finally {
      setBusy(false);
    }
  }, [draft, changed, id, doc]);

  const approve = useCallback(async () => {
    if (!doc || doc.status === "approved") return;
    if (changed.any) {
      const d = await save();
      if (!d) return;
    }
    setBusy(true);
    try {
      const d = await api.approve(id);
      setDoc(d);
      setMsg("Approved.");
      const i = queue.indexOf(id);
      const nextId = queue.filter((x) => x !== id)[Math.max(0, i)];
      if (nextId) nav(`/documents/${nextId}`);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }, [doc, changed.any, save, id, queue, nav]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key === "s") {
        e.preventDefault();
        void save();
        return;
      }
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA") {
        if (e.key === "Escape") t.blur();
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "j") go(1);
      else if (e.key === "k") go(-1);
      else if (e.key === "a") void approve();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, approve, save]);

  function setField(key: string, value: string) {
    setDraft((d) => (d ? { ...d, [key]: value } : d));
  }
  function setItem(i: number, col: keyof LineItem, value: string) {
    setDraft((d) => {
      if (!d) return d;
      const items = d.line_items.map((it, n) => (n === i ? { ...it, [col]: value } : it));
      return { ...d, line_items: items };
    });
  }
  function addItem() {
    setDraft((d) => d && { ...d, line_items: [...d.line_items, { description: "", quantity: "1", unit_price: "0.00", amount: "0.00" }] });
  }
  function removeItem(i: number) {
    setDraft((d) => d && { ...d, line_items: d.line_items.filter((_, n) => n !== i) });
  }

  function onBoxClick(key: string) {
    setFocus(key);
    const el = refs.current[key];
    if (el) {
      el.focus();
      el.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }

  if (err && !doc) return <div className="page"><div className="banner err">{err}</div><Link to="/queue">Back to queue</Link></div>;
  if (!doc) return <div className="page"><div className="empty">Loading...</div></div>;

  const active = hover ?? focus;
  const pageBoxes = Object.entries(boxes).flatMap(([key, list]) =>
    list.filter((b) => b.page === page).map((b, n) => ({ key, b, n })),
  );
  const pos = queue.indexOf(id);

  return (
    <div className="review">
      <section className="left">
        <div className="bar">
          <Link to="/queue" className="back">&larr; Queue</Link>
          <span className="fname">{doc.filename}</span>
          {doc.pages > 1 && (
            <span className="pager">
              <button disabled={page <= 1} onClick={() => setPage(page - 1)}>&lsaquo;</button>
              {page} / {doc.pages}
              <button disabled={page >= doc.pages} onClick={() => setPage(page + 1)}>&rsaquo;</button>
            </span>
          )}
        </div>
        <div className="canvas">
          <div className="paper">
            {api.pageUrl(id, page) ? (
              <img src={api.pageUrl(id, page)} alt={`Page ${page}`} draggable={false} />
            ) : (
              <div className="paper-ph" />
            )}
            {pageBoxes.map(({ key, b, n }) => (
              <button
                key={`${key}-${n}`}
                className={`box c-${level(conf[key])} ${active === key ? "active" : ""}`}
                style={{
                  left: `${b.bbox[0] * 100}%`,
                  top: `${b.bbox[1] * 100}%`,
                  width: `${(b.bbox[2] - b.bbox[0]) * 100}%`,
                  height: `${(b.bbox[3] - b.bbox[1]) * 100}%`,
                }}
                title={key}
                onMouseEnter={() => setHover(key)}
                onMouseLeave={() => setHover(null)}
                onClick={() => onBoxClick(key)}
                aria-label={`Field ${key}`}
              />
            ))}
          </div>
        </div>
      </section>

      <section className="right">
        <div className="bar">
          <StatusPill status={doc.status} />
          {doc.extraction?.source === "human" && <span className="tag">edited</span>}
          <span className="grow" />
          <span className="muted small">{pos >= 0 ? `${pos + 1} of ${queue.length} to review` : ""}</span>
          <button className="btn ghost" onClick={() => go(-1)} title="Previous (k)">k</button>
          <button className="btn ghost" onClick={() => go(1)} title="Next (j)">j</button>
        </div>

        {doc.status === "failed" && (
          <div className="banner err">
            Processing failed{doc.error ? `: ${doc.error}` : "."}
            <button className="btn" onClick={() => api.reprocess(id).then(load)}>Retry</button>
          </div>
        )}
        {(doc.status === "queued" || doc.status === "processing") && <div className="banner info">Extraction in progress...</div>}

        {doc.extraction && draft && (
          <>
            {doc.extraction.issues.length > 0 && (
              <div className="banner warn">
                <strong>{doc.extraction.issues.length} validation issue{doc.extraction.issues.length > 1 ? "s" : ""}</strong>
                <ul>
                  {doc.extraction.issues.map((is, i) => (
                    <li key={i}>
                      {is.field ? <code>{is.field}</code> : null} {is.message}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="form">
              {FIELDS.map((f) => (
                <label
                  key={f.key}
                  className={`field ${active === f.key ? "active" : ""} ${str(draft[f.key]) !== str(original?.[f.key]) ? "dirty" : ""}`}
                  onMouseEnter={() => setHover(f.key)}
                  onMouseLeave={() => setHover(null)}
                >
                  <span className="lbl">
                    {f.label}
                    <ConfBadge value={conf[f.key]} />
                  </span>
                  {f.type === "select" ? (
                    <select
                      ref={(el) => { refs.current[f.key] = el; }}
                      value={str(draft[f.key])}
                      onFocus={() => setFocus(f.key)}
                      onChange={(e) => setField(f.key, e.target.value)}
                    >
                      {f.options!.map((o) => <option key={o}>{o}</option>)}
                    </select>
                  ) : (
                    <input
                      ref={(el) => { refs.current[f.key] = el; }}
                      value={str(draft[f.key])}
                      onFocus={() => setFocus(f.key)}
                      onChange={(e) => setField(f.key, e.target.value)}
                      className={f.key === "total" || f.key === "subtotal" || f.key === "tax" ? "num" : ""}
                    />
                  )}
                </label>
              ))}
            </div>

            <h3>Line items</h3>
            <div className="card flush">
              <table className="tbl li">
                <thead>
                  <tr>
                    <th>Description</th><th className="r">Qty</th><th className="r">Unit price</th><th className="r">Amount</th><th />
                  </tr>
                </thead>
                <tbody>
                  {draft.line_items.map((it, i) => (
                    <tr key={i}>
                      {LI_COLS.map((c) => {
                        const key = `line_items.${i}.${c}`;
                        return (
                          <td
                            key={c}
                            className={active === key ? "active" : ""}
                            onMouseEnter={() => setHover(key)}
                            onMouseLeave={() => setHover(null)}
                          >
                            <input
                              ref={(el) => { refs.current[key] = el; }}
                              className={c === "description" ? "" : "num r"}
                              value={it[c]}
                              onFocus={() => setFocus(key)}
                              onChange={(e) => setItem(i, c, e.target.value)}
                            />
                            {conf[key] != null && level(conf[key]) !== "high" && <i className={`dot c-${level(conf[key])}`} title={`confidence ${conf[key].toFixed(2)}`} />}
                          </td>
                        );
                      })}
                      <td><button className="x" onClick={() => removeItem(i)} aria-label="Remove line">&times;</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <button className="btn ghost add" onClick={addItem}>+ Add line</button>
            </div>

            <div className="actions">
              <span className="muted small">{err ? <span className="errtxt">{err}</span> : msg}</span>
              <span className="grow" />
              <button className="btn" disabled={busy || !changed.any} onClick={() => void save()}>Save</button>
              <button className="btn primary" disabled={busy || doc.status === "approved"} onClick={() => void approve()}>
                {doc.status === "approved" ? "Approved" : changed.any ? "Save and approve" : "Approve"} <kbd>a</kbd>
              </button>
            </div>

            <details className="trace">
              <summary>Pipeline trace ({doc.trace.length} steps)</summary>
              <table className="tbl">
                <tbody>
                  {doc.trace.map((t, i) => (
                    <tr key={i}>
                      <td>{t.node}</td>
                      <td className="r num">{Math.round(t.ms)} ms</td>
                      <td className="r num">{t.tokens ?? 0} tok</td>
                      <td className="r num">${(t.cost_usd ?? 0).toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          </>
        )}
      </section>
    </div>
  );
}
