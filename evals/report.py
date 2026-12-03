"""Assemble evals/metrics.json, evals/REPORT.md (and optionally baseline.json) from run results."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from typing import Any

from .run import RESULTS, ROOT, load_rows

EVALS = ROOT / "evals"


def _load(name: str) -> dict[str, Any] | None:
    p = RESULTS / name / "metrics.json"
    return json.loads(p.read_text()) if p.exists() else None


def _f(x: float | None, nd: int = 3) -> str:
    return "n/a" if x is None else f"{x:.{nd}f}"


def secs(a: float, b: float) -> str:
    return f"{a / 1000:.1f}s / {b / 1000:.1f}s"


def table(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def build() -> dict[str, Any]:
    names = ["test_full", "test_no_repair", "test_no_fewshot", "dev_full", "dev_no_fewshot"]
    data: dict[str, Any] = {n: _load(n) for n in names}
    data["corrections"] = _load("test_corrections")
    return {k: v for k, v in data.items() if v}


def error_analysis(name: str) -> tuple[Counter[str], list[str]]:
    rows = load_rows(RESULTS / name)
    c: Counter[str] = Counter()
    ex: list[str] = []
    for r in rows:
        for f, cm in r["cmp"].items():
            if not cm["match"]:
                c[f] += 1
                if len(ex) < 8 and f in ("total", "tax", "subtotal", "issue_date", "vendor_name"):
                    ex.append(f"{r['id']} {f}: pred={r['pred'].get(f)!r}")
    return c, ex


def render(m: dict[str, Any]) -> str:
    t = m.get("test_full")
    if not t:
        return "# Evaluation report\n\nNo test run yet.\n"
    L: list[str] = ["# Evaluation report", ""]
    L.append(
        f"Test split: {t['n_docs']} labelled documents (provider `{t['provider']}`, model "
        f"`{t['model']}`). Dev split (100 docs) was used for prompt work, the few-shot pool and "
        f"threshold tuning; every number below is on test unless stated.\n"
    )
    fm = t["field"]["micro"]
    aa = t["auto_approve"]
    L += ["## Headline", ""]
    L.append(
        table(
            ["metric", "value"],
            [
                ["field F1 (micro)", _f(fm["f1"])],
                ["field precision / recall", f"{_f(fm['precision'])} / {_f(fm['recall'])}"],
                ["document exact match (all header fields)", _f(t["doc_exact_match"])],
                ["line-item F1", _f(t["line_items"]["f1"])],
                ["validation pass rate", _f(t["validation_pass_rate"])],
                [f"auto-approve precision @ {aa['threshold']}", _f(aa["precision"])],
                [f"auto-approve coverage @ {aa['threshold']}", _f(aa["coverage"])],
            ],
        )
    )
    L += ["", "## Per field", ""]
    L.append(
        table(
            ["field", "precision", "recall", "F1", "accuracy"],
            [
                [f, _f(v["precision"]), _f(v["recall"]), _f(v["f1"]), _f(v["accuracy"])]
                for f, v in t["field"]["per_field"].items()
            ],
        )
    )
    L += ["", "## Digital vs scanned", ""]
    L.append(
        table(
            ["kind", "docs", "field F1", "doc exact", "line-item F1"],
            [
                [k, str(v["n"]), _f(v["field_f1"]), _f(v["doc_exact"]), _f(v["line_item_f1"])]
                for k, v in t["by_kind"].items()
            ],
        )
    )
    L += ["", "## By template", ""]
    L.append(
        table(
            ["template", "docs", "field F1", "doc exact", "line-item F1"],
            [
                [k, str(v["n"]), _f(v["field_f1"]), _f(v["doc_exact"]), _f(v["line_item_f1"])]
                for k, v in t["by_template"].items()
            ],
        )
    )
    L += ["", "## Calibration (header-field confidence vs accuracy)", ""]
    L.append(
        table(
            ["confidence bucket", "fields", "accuracy"],
            [[c["bucket"], str(c["n"]), _f(c["accuracy"])] for c in t["calibration"]],
        )
    )
    L += ["", "## Auto-approve trade-off", ""]
    dev = m.get("dev_full")
    for label, s in (("test", t), ("dev (used to pick the threshold)", dev)):
        if not s:
            continue
        L += [f"**{label}**", ""]
        L.append(
            table(
                ["threshold", "auto-approved docs", "coverage", "precision"],
                [
                    [str(x["threshold"]), str(x["auto_approved"]), _f(x["coverage"]),
                     _f(x["precision"])]
                    for x in s["threshold_sweep"]
                ],
            )
        )  # fmt: skip
        L.append("")
    L += ["## Ablations (test)", ""]
    rows = []
    for key, label in (("test_full", "full"), ("test_no_repair", "no repair"),
                       ("test_no_fewshot", "no few-shot")):  # fmt: skip
        s = m.get(key)
        if s:
            rows.append([
                label, _f(s["field"]["micro"]["f1"]), _f(s["doc_exact_match"]),
                _f(s["line_items"]["f1"]), _f(s["validation_pass_rate"]),
                _f(s["auto_approve"]["precision"]), _f(s["auto_approve"]["coverage"]),
                f"${s['cost_latency']['mean_cost_usd']:.4f}",
            ])  # fmt: skip
    L.append(table(["config", "field F1", "doc exact", "line-item F1", "validation pass",
                    "auto-approve precision", "coverage", "cost/doc"], rows))  # fmt: skip
    cor = m.get("corrections")
    if cor:
        L += ["", "## Learning from corrections", ""]
        L.append(
            "Five vendors with the worst dev accuracy; 3 of their dev documents were corrected "
            "(ground truth) and stored as few-shot examples; their test documents were re-run.\n"
        )
        L.append(
            table(
                [
                    "vendor",
                    "dev acc",
                    "test docs",
                    "field acc before",
                    "field acc after",
                    "doc exact before",
                    "doc exact after",
                ],
                [
                    [
                        v["vendor"],
                        _f(v["dev_accuracy"]),
                        str(v["n_test_docs"]),
                        _f(v["before"]["field_accuracy"]),
                        _f(v["after"]["field_accuracy"]),
                        _f(v["before"]["doc_exact"]),
                        _f(v["after"]["doc_exact"]),
                    ]
                    for v in cor["vendors"]
                ],
            )  # fmt: skip
        )
        o = cor["overall"]
        L.append(
            f"\nOverall ({o['n_test_docs']} docs): field F1 {_f(o['before']['field_f1'])} -> "
            f"{_f(o['after']['field_f1'])}, doc exact {_f(o['before']['doc_exact'])} -> "
            f"{_f(o['after']['doc_exact'])}."
        )
    cl = t["cost_latency"]
    L += ["", "## Cost and latency (test, full config)", ""]
    L.append(
        table(
            ["metric", "value"],
            [
                ["latency p50 / p95 (excl. OCR)", secs(cl["p50_ms"], cl["p95_ms"])],
                ["OCR p50 / p95 (scanned only)", secs(cl["ocr_p50_ms"], cl["ocr_p95_ms"])],
                ["tokens per doc", f"{cl['mean_tokens']:.0f}"],
                ["LLM calls per doc", f"{cl['llm_calls_per_doc']:.2f}"],
                ["USD per doc", f"${cl['mean_cost_usd']:.4f}"],
                ["USD for the whole test split", f"${cl['total_cost_usd']:.2f}"],
            ],
        )
    )  # fmt: skip
    if (RESULTS / "test_full" / "per_doc.jsonl").exists():
        errs, ex = error_analysis("test_full")
        L += ["", "## Where it fails (test, full)", ""]
        L.append(", ".join(f"{f}: {n}" for f, n in errs.most_common()) or "no field errors")
        if ex:
            L += ["", "Examples:", ""] + [f"- {e}" for e in ex]
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", action="store_true")
    a = ap.parse_args()
    m = build()
    (EVALS / "metrics.json").write_text(json.dumps(m, indent=1))
    (EVALS / "REPORT.md").write_text(render(m))
    if a.baseline and "test_full" in m:
        t = m["test_full"]
        (EVALS / "baseline.json").write_text(
            json.dumps(
                {
                    "split": "test",
                    "config": "full",
                    "field_f1": t["field"]["micro"]["f1"],
                    "doc_exact_match": t["doc_exact_match"],
                    "auto_approve_precision": t["auto_approve"]["precision"],
                    "auto_approve_coverage": t["auto_approve"]["coverage"],
                    "threshold": t["threshold"],
                },
                indent=1,
            )
        )
    print("wrote evals/metrics.json and evals/REPORT.md")


if __name__ == "__main__":
    main()
