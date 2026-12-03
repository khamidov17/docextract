export type Status =
  | "queued"
  | "processing"
  | "auto_approved"
  | "needs_review"
  | "approved"
  | "failed";

export interface LineItem {
  description: string;
  quantity: string;
  unit_price: string;
  amount: string;
}

export interface DocData {
  doc_type: string;
  vendor_name: string;
  vendor_tax_id?: string | null;
  invoice_number?: string | null;
  issue_date: string;
  due_date?: string | null;
  currency: string;
  bill_to_name?: string | null;
  subtotal: string;
  tax: string;
  total: string;
  line_items: LineItem[];
  [k: string]: unknown;
}

/** Normalised 0..1 box; page is zero-based (the page image URL is one-based). */
export interface Box {
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface Issue {
  code?: string;
  fields?: string[];
  message: string;
}

export interface TraceEvent {
  node: string;
  ms: number;
  tokens?: number;
  cost_usd?: number;
}

export interface Extraction {
  version: number;
  data: DocData;
  confidence: Record<string, number>;
  boxes: Record<string, Box[]>;
  issues: Issue[];
  source: "machine" | "human";
  tokens?: number;
  cost_usd?: number;
  ms?: number;
  created_at?: string;
}

export interface DocDetail {
  id: number;
  filename: string;
  status: Status;
  doc_type: string | null;
  created_at: string;
  processed_at: string | null;
  pages: number;
  extraction: Extraction | null;
  trace: TraceEvent[];
  history: { version: number; source: string; created_at: string }[];
  error?: string | null;
}

export interface DocRow {
  id: number;
  filename: string;
  status: Status;
  doc_type: string | null;
  vendor_name: string | null;
  invoice_number: string | null;
  issue_date: string | null;
  total: string | null;
  currency: string | null;
  min_confidence: number | null;
  created_at: string;
}

export interface DocList {
  items: DocRow[];
  total: number;
  page: number;
  page_size: number;
  counts: Record<string, number>;
}

export interface Stats {
  counts: Record<string, number>;
  total: number;
  auto_approve_rate: number | null;
  docs_today: number;
  avg_cost_usd: number | null;
  avg_ms: number | null;
}
