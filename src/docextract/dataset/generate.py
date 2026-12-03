"""python -m docextract.dataset.generate --n 300 --seed 7"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import tempfile
from pathlib import Path

from .render import render_pdf
from .scan import make_scan
from .spec import make_spec

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"


def generate(n: int = 300, seed: int = 7, out: Path = DATA, n_dev: int = 100) -> None:
    docs, labels = out / "docs", out / "labels"
    for d in (docs, labels):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    rng = random.Random(seed)
    order = list(range(n))
    rng.shuffle(order)
    dev_ids = set(order[:n_dev])
    split: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(n):
            spec = make_spec(i, seed)
            srng = random.Random(seed * 7919 + i)
            scanned = srng.random() < 0.30
            pdf = Path(tmp) / f"{spec.doc_id}.pdf"
            render_pdf(spec, pdf)
            dpi = None
            poor = False
            if scanned:
                path, dpi, poor = make_scan(pdf, docs / spec.doc_id, srng, seed * 31 + i)
            else:
                path = docs / f"{spec.doc_id}.pdf"
                shutil.copy(pdf, path)
            sp = "dev" if i in dev_ids else "test"
            split[spec.doc_id] = sp
            label = json.loads(spec.doc.model_dump_json())
            label["_meta"] = {
                "doc_id": spec.doc_id, "file": path.name, "split": sp, "template": spec.template,
                "vendor": spec.vendor.name, "scanned": scanned, "dpi": dpi, "poor_scan": poor,
                "european_numbers": spec.european_numbers, "date_format": spec.date_format,
            }  # fmt: skip
            (labels / f"{spec.doc_id}.json").write_text(json.dumps(label, indent=1))
    (out / "split.json").write_text(json.dumps(split, indent=1, sort_keys=True))
    size = sum(f.stat().st_size for f in docs.iterdir())
    print(f"wrote {n} docs, {size / 1e6:.1f} MB")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=DATA)
    a = ap.parse_args()
    generate(a.n, a.seed, a.out)


if __name__ == "__main__":
    main()
