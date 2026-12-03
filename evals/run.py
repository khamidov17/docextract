"""python -m evals.run --split test --concurrency 8 [--subset 40] [--config full] [--replay]"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docextract.config import Settings
from docextract.llm import Recorder, set_recorder
from docextract.pipeline import InMemoryFewShotStore, process_file
from docextract.pipeline.fewshot import FewShotExample, FewShotStore
from docextract.pipeline.text import load_document
from docextract.schema import HEADER_FIELDS, Document

from . import metrics

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CACHE = ROOT / "evals" / "cache"
RESULTS = ROOT / "evals" / "results"
TEXT_CACHE = ROOT / ".cache" / "evals_text"
CONFIGS = ("full", "no_repair", "no_fewshot", "corrections")


@dataclass
class Gold:
    id: str
    file: Path
    doc: Document
    meta: dict[str, Any]


def load_gold(split: str | None) -> list[Gold]:
    splits = json.loads((DATA / "split.json").read_text())
    out: list[Gold] = []
    for f in sorted((DATA / "labels").glob("*.json")):
        raw = json.loads(f.read_text())
        meta = raw.pop("_meta")
        if split and splits[meta["doc_id"]] != split:
            continue
        out.append(Gold(meta["doc_id"], DATA / "docs" / meta["file"], Document(**raw), meta))
    return out


def subset_of(golds: list[Gold], n: int) -> list[Gold]:
    """Deterministic, template-balanced subset."""
    by_t: dict[str, list[Gold]] = {}
    for g in golds:
        by_t.setdefault(g.meta["template"], []).append(g)
    out: list[Gold] = []
    i = 0
    while len(out) < n and any(by_t.values()):
        for t in sorted(by_t):
            if by_t[t] and len(out) < n:
                out.append(by_t[t].pop(0))
        i += 1
    return sorted(out, key=lambda g: g.id)


def gold_fields(doc: Document) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for f in HEADER_FIELDS:
        v = getattr(doc, f)
        out[f] = None if v is None or v == "" else str(v)
    return out


def doc_text(g: Gold) -> str:
    p = TEXT_CACHE / f"{g.id}.txt"
    if p.exists():
        return p.read_text()
    p.parent.mkdir(parents=True, exist_ok=True)
    t = str(load_document(g.file)["text"])
    p.write_text(t)
    return t


def make_example(g: Gold) -> FewShotExample:
    return FewShotExample(
        vendor_name=g.doc.vendor_name, doc_id=g.id, text=doc_text(g), fields=gold_fields(g.doc)
    )


class ExcludeSelf:
    """Few-shot view that hides one document (so dev docs are not their own example)."""

    def __init__(self, store: InMemoryFewShotStore, doc_id: str):
        self.store, self.doc_id = store, doc_id

    def examples_for(self, text: str, limit: int = 3) -> list[FewShotExample]:
        hits = self.store.examples_for(text, limit + 1)
        return [e for e in hits if e.doc_id != self.doc_id][:limit]


def build_row(g: Gold, res: Any, wall_ms: float) -> dict[str, Any]:
    cmp = metrics.compare_doc(res.document, g.doc)
    exact = all(c["match"] for c in cmp.values())
    return {
        "id": g.id,
        "vendor": g.meta["vendor"],
        "template": g.meta["template"],
        "scanned": g.meta["scanned"],
        "status": res.status,
        "doc_type_pred": res.document.doc_type,
        "pred": json.loads(res.document.model_dump_json()),
        "conf": res.confidence,
        "issues": [i.message for i in res.issues],
        "n_issues": len(res.issues),
        "cmp": cmp,
        "exact": exact,
        "items": list(metrics.line_item_counts(res.document, g.doc)),
        "tokens": res.tokens,
        "cost_usd": res.cost_usd,
        "ms": wall_ms,
        "ocr_ms": res.ocr_ms,
        "llm_calls": sum(1 for t in res.trace if t.tokens > 0),
    }


def run_docs(
    golds: list[Gold],
    settings: Settings,
    pool: InMemoryFewShotStore | None,
    concurrency: int,
    label: str,
) -> list[dict[str, Any]]:
    done = 0
    t_start = time.time()

    def one(g: Gold) -> dict[str, Any]:
        nonlocal done
        store: FewShotStore | None = ExcludeSelf(pool, g.id) if pool is not None else None
        t0 = time.perf_counter()
        try:
            res = process_file(g.file, settings, few_shot_store=store)
        except KeyError:
            raise
        except Exception as e:  # keep going; a failed document counts as all-wrong
            print(f"  FAILED {g.id}: {e!r}", file=sys.stderr)
            from docextract.schema import ExtractionResult

            res = ExtractionResult(document=Document(), status="needs_review")
        row = build_row(g, res, (time.perf_counter() - t0) * 1000)
        done += 1
        if done % 10 == 0 or done == len(golds):
            print(f"  [{label}] {done}/{len(golds)} ({time.time() - t_start:.0f}s)", flush=True)
        return row

    with ThreadPoolExecutor(concurrency) as ex:
        return list(ex.map(one, golds))


def config_settings(config: str, base: Settings) -> tuple[Settings, bool]:
    """(settings, use_pool)."""
    if config == "no_repair":
        return base.model_copy(update={"enable_repair": False}), True
    if config == "no_fewshot":
        return base, False
    return base, config == "full"


def cache_path(split: str, config: str) -> Path:
    return CACHE / f"{split}_{config}.json.gz"


def save_rows(rows: list[dict[str, Any]], out: Path, summary: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "per_doc.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    (out / "metrics.json").write_text(json.dumps(summary, indent=1))


def load_rows(out: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (out / "per_doc.jsonl").read_text().splitlines() if line]


def run_config(
    split: str,
    config: str,
    settings: Settings,
    concurrency: int,
    subset: int | None,
    replay: bool,
    record: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any], Path]:
    golds = load_gold(split)
    if subset:
        golds = subset_of(golds, subset)
    cfg_settings, use_pool = config_settings(config, settings)
    pool: InMemoryFewShotStore | None = None
    if use_pool and not replay:
        pool = InMemoryFewShotStore()
        for g in load_gold("dev"):
            pool.add(make_example(g))
    rec = None
    if replay:
        rec = Recorder.load(cache_path(split, config))
    elif record:
        rec = Recorder(mode="record")
    set_recorder(rec)
    print(f"== {split} / {config}: {len(golds)} docs, provider={settings.llm_provider}"
          f"{' (replay)' if replay else ''}")  # fmt: skip
    rows = run_docs(golds, cfg_settings, pool, concurrency, f"{split}/{config}")
    set_recorder(None)
    if rec is not None and rec.mode == "record" and not subset:
        rec.save(cache_path(split, config))
    summary = metrics.summarize(rows, settings.auto_approve_threshold)
    summary.update(
        {
            "split": split,
            "config": config,
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "threshold": settings.auto_approve_threshold,
        }
    )
    name = f"{split}_{config}" + (f"_subset{subset}" if subset else "")
    out = RESULTS / name
    if not replay:
        save_rows(rows, out, summary)
    return rows, summary, out


def print_summary(s: dict[str, Any]) -> None:
    f = s["field"]["micro"]
    aa = s["auto_approve"]
    print(
        f"field F1 {f['f1']:.3f} (P {f['precision']:.3f} R {f['recall']:.3f}) | doc exact "
        f"{s['doc_exact_match']:.3f} | items F1 {s['line_items']['f1']:.3f} | validation pass "
        f"{s['validation_pass_rate']:.3f}"
    )
    print(
        f"digital F1 {s['by_kind']['digital']['field_f1']:.3f} (n={s['by_kind']['digital']['n']}) "
        f"scanned F1 {s['by_kind']['scanned']['field_f1']:.3f} (n={s['by_kind']['scanned']['n']})"
    )
    print(f"auto-approve @{aa['threshold']}: precision {aa['precision']} coverage {aa['coverage']}")
    cl = s["cost_latency"]
    print(f"p50 {cl['p50_ms']}ms p95 {cl['p95_ms']}ms | ${cl['mean_cost_usd']}/doc | "
          f"{cl['mean_tokens']} tok/doc")  # fmt: skip
    print("calibration:", [(c["bucket"], c["n"], c["accuracy"]) for c in s["calibration"]])
    print("sweep:", [(t["threshold"], t["precision"], t["coverage"]) for t in s["threshold_sweep"]])


def gate(summary: dict[str, Any]) -> int:
    base = json.loads((ROOT / "evals" / "baseline.json").read_text())
    f1 = summary["field"]["micro"]["f1"]
    prec = summary["auto_approve"]["precision"]
    ok = True
    if f1 < base["field_f1"] - 0.02:
        print(f"GATE FAIL: field F1 {f1} < baseline {base['field_f1']} - 0.02")
        ok = False
    if prec is not None and prec < 0.97:
        print(f"GATE FAIL: auto-approve precision {prec} < 0.97")
        ok = False
    print("gate:", "pass" if ok else "FAIL", f"(F1 {f1}, auto-approve precision {prec})")
    return 0 if ok else 1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test", choices=["dev", "test"])
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--subset", type=int, default=None)
    ap.add_argument("--config", default="full", choices=CONFIGS)
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--gate", action="store_true")
    ap.add_argument("--threshold", type=float, default=None)
    a = ap.parse_args()
    settings = Settings()
    if a.threshold is not None:
        settings = settings.model_copy(update={"auto_approve_threshold": a.threshold})
    if a.config == "corrections":
        from .corrections import run_corrections

        run_corrections(settings, a.concurrency, a.replay)
        return
    _, summary, _ = run_config(a.split, a.config, settings, a.concurrency, a.subset, a.replay)
    print_summary(summary)
    if a.gate:
        sys.exit(gate(summary))


if __name__ == "__main__":
    main()
