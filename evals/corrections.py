"""Learning-from-corrections experiment.

Take the 5 vendors with the worst dev accuracy, apply simulated human corrections (ground truth)
on 3 of their dev documents each, re-run those vendors' test documents with the corrected
documents available as few-shot examples, and compare with the run that had none.
"""

from __future__ import annotations

import json
from typing import Any

from docextract.config import Settings
from docextract.llm import Recorder, set_recorder
from docextract.pipeline import InMemoryFewShotStore

from . import metrics
from .run import (
    CACHE,
    RESULTS,
    Gold,
    load_gold,
    load_rows,
    make_example,
    run_config,
    run_docs,
    save_rows,
)

N_VENDORS = 5
N_CORRECTED = 3


def _errors(row: dict[str, Any]) -> int:
    return sum(1 for c in row["cmp"].values() if not c["match"])


def _accuracy(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    total = sum(len(r["cmp"]) for r in rows)
    wrong = sum(_errors(r) for r in rows)
    return round(1 - wrong / total, 4)


def _exact(rows: list[dict[str, Any]]) -> float:
    return round(sum(1 for r in rows if r["exact"]) / len(rows), 4) if rows else 0.0


def worst_vendors(dev_rows: list[dict[str, Any]], k: int = N_VENDORS) -> list[str]:
    by: dict[str, list[dict[str, Any]]] = {}
    for r in dev_rows:
        by.setdefault(r["vendor"], []).append(r)
    ranked = sorted(by, key=lambda v: (_accuracy(by[v]), _exact(by[v]), v))
    return ranked[:k]


def run_corrections(settings: Settings, concurrency: int, replay: bool) -> dict[str, Any]:
    if replay:
        raise SystemExit("corrections experiment has no replay mode")
    dev_dir, test_dir = RESULTS / "dev_no_fewshot", RESULTS / "test_no_fewshot"
    if not (dev_dir / "per_doc.jsonl").exists():
        run_config("dev", "no_fewshot", settings, concurrency, None, False)
    if not (test_dir / "per_doc.jsonl").exists():
        run_config("test", "no_fewshot", settings, concurrency, None, False)
    dev_rows, test_rows = load_rows(dev_dir), load_rows(test_dir)
    vendors = worst_vendors(dev_rows)
    dev_by_id = {r["id"]: r for r in dev_rows}
    golds_dev = {g.id: g for g in load_gold("dev")}
    store = InMemoryFewShotStore()
    corrected: dict[str, list[str]] = {}
    for v in vendors:
        cand = [r for r in dev_rows if r["vendor"] == v]
        cand.sort(key=lambda r: (-_errors(r), r["id"]))
        pick = [r["id"] for r in cand[:N_CORRECTED]]
        corrected[v] = pick
        for i in pick:
            store.add(make_example(golds_dev[i]))
    targets: list[Gold] = [g for g in load_gold("test") if g.meta["vendor"] in vendors]
    rec = Recorder(mode="record")
    set_recorder(rec)
    print(f"== corrections: vendors {vendors}, {len(targets)} test docs")
    after_rows = run_docs(targets, settings, store, concurrency, "test/corrections")
    set_recorder(None)
    rec.save(CACHE / "test_corrections.json.gz")
    ids = {g.id for g in targets}
    before_rows = [r for r in test_rows if r["id"] in ids]
    out: dict[str, Any] = {"vendors": [], "corrected_dev_docs": corrected}
    for v in vendors:
        b = [r for r in before_rows if r["vendor"] == v]
        a = [r for r in after_rows if r["vendor"] == v]
        out["vendors"].append(
            {
                "vendor": v,
                "dev_accuracy": _accuracy([r for r in dev_rows if r["vendor"] == v]),
                "n_test_docs": len(b),
                "before": {"field_accuracy": _accuracy(b), "doc_exact": _exact(b)},
                "after": {"field_accuracy": _accuracy(a), "doc_exact": _exact(a)},
            }
        )
    out["overall"] = {
        "n_test_docs": len(before_rows),
        "before": {
            "field_accuracy": _accuracy(before_rows),
            "doc_exact": _exact(before_rows),
            "field_f1": metrics.field_scores(before_rows)["micro"]["f1"],
        },
        "after": {
            "field_accuracy": _accuracy(after_rows),
            "doc_exact": _exact(after_rows),
            "field_f1": metrics.field_scores(after_rows)["micro"]["f1"],
        },
    }
    outdir = RESULTS / "test_corrections"
    save_rows(after_rows, outdir, out)
    _ = dev_by_id
    print(json.dumps(out["overall"], indent=1))
    for v in out["vendors"]:
        print(v)
    return out
