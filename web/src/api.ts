import type { DocDetail, DocList, DocData, LineItem, Stats } from "./types";
import { mockDetail, mockList, mockStats } from "./mock";

const MOCK = import.meta.env.VITE_MOCK === "1";

async function j<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = body.detail ?? msg;
    } catch {
      /* ignore */
    }
    throw new Error(String(msg));
  }
  return res.json() as Promise<T>;
}

export const api = {
  async list(status: string, q: string, page = 1): Promise<DocList> {
    if (MOCK) return mockList(status, q);
    const p = new URLSearchParams({ page: String(page) });
    if (status && status !== "all") p.set("status", status);
    if (q) p.set("q", q);
    return j(await fetch(`/api/documents?${p}`));
  },
  async stats(): Promise<Stats> {
    if (MOCK) return mockStats;
    return j(await fetch("/api/stats"));
  },
  async get(id: number): Promise<DocDetail> {
    if (MOCK) return mockDetail(id);
    return j(await fetch(`/api/documents/${id}`));
  },
  async upload(files: File[]): Promise<{ id: number; status: string; filename?: string; duplicate?: boolean }[]> {
    if (MOCK) return files.map((f, i) => ({ id: 100 + i, status: "queued", filename: f.name }));
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return j(await fetch("/api/documents", { method: "POST", body: fd }));
  },
  async patch(id: number, fields: Partial<DocData>, line_items?: LineItem[]): Promise<DocDetail> {
    if (MOCK) return mockDetail(id);
    return j(
      await fetch(`/api/documents/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fields, line_items }),
      }),
    );
  },
  async approve(id: number): Promise<DocDetail> {
    if (MOCK) return mockDetail(id);
    return j(await fetch(`/api/documents/${id}/approve`, { method: "POST" }));
  },
  async reprocess(id: number): Promise<void> {
    if (MOCK) return;
    await j(await fetch(`/api/documents/${id}/reprocess`, { method: "POST" }));
  },
  pageUrl: (id: number, n: number) => (MOCK ? "" : `/api/documents/${id}/pages/${n}.png`),
};
