"""Scoring: normalisation, per-field P/R/F1, line items, calibration, auto-approve trade-off."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from statistics import median
from typing import Any

from rapidfuzz import fuzz

from docextract.pipeline.nodes import route_status
from docextract.pipeline.normalize import alnum, norm_str
from docextract.schema import HEADER_FIELDS, REQUIRED_FIELDS, Document, Issue

STRING_FIELDS = {"vendor_name", "bill_to_name"}
ID_FIELDS = {"vendor_tax_id", "invoice_number"}  # compared exactly (alnum), stricter than fuzzy
BUCKETS = [(0.0, 0.5), (0.5, 0.7), (0.7, 0.85), (0.85, 0.95), (0.95, 1.0001)]
FUZZY = 90


def _present(v: Any) -> bool:
    return v is not None and v != ""


def field_match(f: str, pred: Any, gold: Any) -> bool:
    if not _present(pred) and not _present(gold):
        return True
    if not _present(pred) or not _present(gold):
        return False
    if f in ("subtotal", "tax", "total"):
        return bool(abs(Decimal(pred) - Decimal(gold)) < Decimal("0.005"))
    if f in ("issue_date", "due_date"):
        return bool(pred == gold)
    if f == "currency":
        return str(pred).upper() == str(gold).upper()
    if f == "doc_type":
        return bool(pred == gold)
    if f in ID_FIELDS:
        return alnum(str(pred)) == alnum(str(gold))
    return fuzz.ratio(norm_str(str(pred)), norm_str(str(gold))) >= FUZZY


def compare_doc(pred: Document, gold: Document) -> dict[str, dict[str, bool]]:
    """Per header field: {present_pred, present_gold, match}."""
    out: dict[str, dict[str, bool]] = {}
    for f in HEADER_FIELDS:
        p, g = getattr(pred, f), getattr(gold, f)
        out[f] = {
            "pred": _present(p),
            "gold": _present(g),
            "match": field_match(f, p, g),
        }
    return out


def line_item_counts(pred: Document, gold: Document) -> tuple[int, int, int]:
    """(tp, n_pred, n_gold): one-to-one greedy match on description (fuzzy) + amount."""
    cands: list[tuple[float, int, int]] = []
    for i, p in enumerate(pred.line_items):
        for j, g in enumerate(gold.line_items):
            if abs(p.amount - g.amount) >= Decimal("0.005"):
                continue
            sc = fuzz.ratio(alnum(p.description), alnum(g.description))  # OCR drops spaces
            if sc >= 80:
                cands.append((sc, i, j))
    cands.sort(reverse=True)
    used_p: set[int] = set()
    used_g: set[int] = set()
    tp = 0
    for _, i, j in cands:
        if i in used_p or j in used_g:
            continue
        used_p.add(i)
        used_g.add(j)
        tp += 1
    return tp, len(pred.line_items), len(gold.line_items)


def prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4)}


def field_scores(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Per-field P/R/F1/accuracy and micro-averaged field F1 over result rows."""
    tp: dict[str, int] = defaultdict(int)
    fp: dict[str, int] = defaultdict(int)
    fn: dict[str, int] = defaultdict(int)
    ok: dict[str, int] = defaultdict(int)
    n = 0
    for r in rows:
        n += 1
        for f, c in r["cmp"].items():
            if c["match"]:
                ok[f] += 1
                if c["gold"]:
                    tp[f] += 1
            else:
                if c["pred"]:
                    fp[f] += 1
                if c["gold"]:
                    fn[f] += 1
    per = {
        f: {**prf(tp[f], fp[f], fn[f]), "accuracy": round(ok[f] / n, 4) if n else 0.0}
        for f in HEADER_FIELDS
    }
    micro = prf(sum(tp.values()), sum(fp.values()), sum(fn.values()))
    return {"n": n, "per_field": per, "micro": micro}


def line_item_scores(rows: Iterable[dict[str, Any]]) -> dict[str, float]:
    tp = npred = ngold = 0
    for r in rows:
        a, b, c = r["items"]
        tp, npred, ngold = tp + a, npred + b, ngold + c
    return prf(tp, npred - tp, ngold - tp)


def doc_exact(rows: list[dict[str, Any]]) -> float:
    return round(sum(1 for r in rows if r["exact"]) / len(rows), 4) if rows else 0.0


def group_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    fs = field_scores(rows)
    return {
        "n": len(rows),
        "field_f1": fs["micro"]["f1"],
        "doc_exact": doc_exact(rows),
        "line_item_f1": line_item_scores(rows)["f1"],
    }


def calibration(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    inst: list[tuple[float, bool]] = []
    for r in rows:
        for f in HEADER_FIELDS:
            if f == "doc_type" or f not in r["conf"]:
                continue
            inst.append((r["conf"][f], r["cmp"][f]["match"]))
    out = []
    for lo, hi in BUCKETS:
        sel = [ok for c, ok in inst if lo <= c < hi]
        out.append(
            {
                "bucket": f"{lo:.2f}-{min(hi, 1.0):.2f}",
                "n": len(sel),
                "accuracy": round(sum(sel) / len(sel), 4) if sel else None,
            }
        )
    return out


def status_at(row: dict[str, Any], threshold: float) -> str:
    issues = [Issue(code="x", message="") for _ in range(row["n_issues"])]
    return route_status(row["doc_type_pred"], row["conf"], issues, threshold)


def auto_approve(rows: list[dict[str, Any]], threshold: float) -> dict[str, Any]:
    auto = [r for r in rows if status_at(r, threshold) == "auto_approved"]
    correct = sum(1 for r in auto if r["exact"])
    return {
        "threshold": threshold,
        "auto_approved": len(auto),
        "coverage": round(len(auto) / len(rows), 4) if rows else 0.0,
        "precision": round(correct / len(auto), 4) if auto else None,
    }


def threshold_sweep(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        auto_approve(rows, t) for t in (0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.92, 0.95, 0.97, 0.99)
    ]


def pick_threshold(sweep: list[dict[str, Any]], target: float = 0.98) -> float:
    ok = [s for s in sweep if s["precision"] is not None and s["precision"] >= target]
    if not ok:
        return max(s["threshold"] for s in sweep)
    return float(max(ok, key=lambda s: (s["coverage"], -s["threshold"]))["threshold"])


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    k = min(len(v) - 1, max(0, round(q * (len(v) - 1))))
    return round(v[k], 1)


def cost_latency(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ms = [max(0.0, r["ms"] - r["ocr_ms"]) for r in rows]
    ocr = [r["ocr_ms"] for r in rows if r["scanned"]]
    return {
        "p50_ms": pct(ms, 0.5),
        "p95_ms": pct(ms, 0.95),
        "ocr_p50_ms": pct(ocr, 0.5),
        "ocr_p95_ms": pct(ocr, 0.95),
        "mean_tokens": round(sum(r["tokens"] for r in rows) / len(rows), 1) if rows else 0.0,
        "mean_cost_usd": round(sum(r["cost_usd"] for r in rows) / len(rows), 5) if rows else 0.0,
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
        "llm_calls_per_doc": round(sum(r["llm_calls"] for r in rows) / len(rows), 2)
        if rows
        else 0.0,
        "median_ms_all": round(median([r["ms"] for r in rows]), 1) if rows else 0.0,
    }


def summarize(rows: list[dict[str, Any]], threshold: float) -> dict[str, Any]:
    fs = field_scores(rows)
    digital = [r for r in rows if not r["scanned"]]
    scanned = [r for r in rows if r["scanned"]]
    templates = sorted({r["template"] for r in rows})
    return {
        "n_docs": len(rows),
        "field": fs,
        "line_items": line_item_scores(rows),
        "doc_exact_match": doc_exact(rows),
        "validation_pass_rate": round(sum(1 for r in rows if r["n_issues"] == 0) / len(rows), 4)
        if rows
        else 0.0,
        "by_kind": {"digital": group_summary(digital), "scanned": group_summary(scanned)},
        "by_template": {
            t: group_summary([r for r in rows if r["template"] == t]) for t in templates
        },
        "calibration": calibration(rows),
        "auto_approve": auto_approve(rows, threshold),
        "threshold_sweep": threshold_sweep(rows),
        "cost_latency": cost_latency(rows),
        "required_fields": REQUIRED_FIELDS,
    }
