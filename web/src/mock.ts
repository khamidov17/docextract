import type { DocDetail, DocList, DocRow, Stats, Status } from "./types";

const vendors = ["Northwind Traders", "Acme Supplies", "Lumen Cafe", "Baltic Freight", "Samarkand Foods", "Helix Labs"];
const statuses: Status[] = ["needs_review", "auto_approved", "approved", "needs_review", "processing", "failed", "queued"];

export const mockRows: DocRow[] = Array.from({ length: 14 }, (_, i) => ({
  id: i + 1,
  filename: `invoice_${String(i + 1).padStart(3, "0")}.pdf`,
  status: statuses[i % statuses.length],
  doc_type: "invoice",
  vendor_name: vendors[i % vendors.length],
  invoice_number: `INV-${2400 + i}`,
  issue_date: `2026-03-${String((i % 27) + 1).padStart(2, "0")}`,
  total: (120 + i * 37.5).toFixed(2),
  currency: i % 4 === 3 ? "EUR" : "USD",
  min_confidence: [0.52, 0.97, 0.93, 0.71, null, null, null][i % 7],
  created_at: new Date(Date.now() - i * 3600_000).toISOString(),
}));

export function mockList(status?: string, q?: string): DocList {
  let items = mockRows;
  if (status && status !== "all") items = items.filter((r) => r.status === status);
  if (q) items = items.filter((r) => (r.vendor_name ?? "").toLowerCase().includes(q.toLowerCase()));
  const counts: Record<string, number> = { all: mockRows.length };
  for (const r of mockRows) counts[r.status] = (counts[r.status] ?? 0) + 1;
  return { items, total: items.length, page: 1, page_size: 50, counts };
}

export const mockStats: Stats = {
  counts: { needs_review: 4, auto_approved: 2, approved: 2, processing: 2, failed: 2, queued: 2 },
  total: 14,
  auto_approve_rate: 0.64,
  docs_today: 9,
  avg_cost_usd: 0.0031,
  avg_ms: 4200,
};

export function mockDetail(id: number): DocDetail {
  return {
    id,
    filename: `invoice_${String(id).padStart(3, "0")}.pdf`,
    status: "needs_review",
    doc_type: "invoice",
    created_at: new Date().toISOString(),
    processed_at: new Date().toISOString(),
    pages: 1,
    trace: [
      { node: "text", ms: 120 },
      { node: "classify", ms: 900, tokens: 410, cost_usd: 0.0004 },
      { node: "extract", ms: 2800, tokens: 1800, cost_usd: 0.002 },
      { node: "validate", ms: 1 },
      { node: "confidence", ms: 4 },
    ],
    history: [{ version: 1, source: "machine", created_at: new Date().toISOString() }],
    extraction: {
      version: 1,
      source: "machine",
      data: {
        doc_type: "invoice",
        vendor_name: "Northwind Traders",
        vendor_tax_id: "TX-882190",
        invoice_number: "INV-2401",
        issue_date: "2026-03-04",
        due_date: "2026-04-03",
        currency: "USD",
        bill_to_name: "Contoso Ltd",
        subtotal: "425.00",
        tax: "34.00",
        total: "469.00",
        line_items: [
          { description: "Standing desk frame", quantity: "1", unit_price: "300.00", amount: "300.00" },
          { description: "Cable tray", quantity: "5", unit_price: "25.00", amount: "125.00" },
        ],
      },
      confidence: {
        vendor_name: 0.98, invoice_number: 0.95, issue_date: 0.92, due_date: 0.9, currency: 0.99,
        bill_to_name: 0.88, subtotal: 0.9, tax: 0.55, total: 0.58, vendor_tax_id: 0.7,
        "line_items.0.amount": 0.95, "line_items.1.amount": 0.62,
      },
      boxes: {
        vendor_name: [{ page: 0, x0: 0.08, y0: 0.06, x1: 0.4, y1: 0.1 }],
        invoice_number: [{ page: 0, x0: 0.62, y0: 0.06, x1: 0.92, y1: 0.09 }],
        issue_date: [{ page: 0, x0: 0.62, y0: 0.1, x1: 0.92, y1: 0.13 }],
        total: [{ page: 0, x0: 0.7, y0: 0.62, x1: 0.92, y1: 0.66 }],
        tax: [{ page: 0, x0: 0.7, y0: 0.57, x1: 0.92, y1: 0.6 }],
        subtotal: [{ page: 0, x0: 0.7, y0: 0.52, x1: 0.92, y1: 0.55 }],
      },
      issues: [{ code: "sum_mismatch", fields: ["total"], message: "subtotal + tax (459.00) does not equal total (469.00)" }],
    },
  };
}
