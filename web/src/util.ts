import type { Status } from "./types";
import { useEffect, useRef } from "react";

export const STATUS_LABEL: Record<Status, string> = {
  queued: "Queued",
  processing: "Processing",
  auto_approved: "Auto-approved",
  needs_review: "Needs review",
  approved: "Approved",
  failed: "Failed",
};

export type ConfLevel = "high" | "mid" | "low" | "none";
export function level(c: number | null | undefined): ConfLevel {
  if (c == null) return "none";
  if (c >= 0.85) return "high";
  if (c >= 0.6) return "mid";
  return "low";
}

export function fmtMoney(v: string | null | undefined, cur?: string | null): string {
  if (v == null || v === "") return "-";
  const n = Number(v);
  if (Number.isNaN(n)) return v;
  return `${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${cur ? " " + cur : ""}`;
}

export function fmtPct(v: number | null | undefined): string {
  return v == null ? "-" : `${Math.round(v * 100)}%`;
}

export function ago(iso: string): string {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function usePoll(fn: () => void, ms: number, deps: unknown[]) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    ref.current();
    const t = setInterval(() => ref.current(), ms);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}
