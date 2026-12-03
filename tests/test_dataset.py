from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from docextract.dataset.generate import generate
from docextract.schema import Document

TOL = Decimal("0.01")


def test_generate_small(tmp_path: Path) -> None:
    generate(n=12, seed=3, out=tmp_path, n_dev=4)
    labels = sorted((tmp_path / "labels").glob("*.json"))
    assert len(labels) == 12
    split = json.loads((tmp_path / "split.json").read_text())
    assert sum(1 for v in split.values() if v == "dev") == 4
    for f in labels:
        raw = json.loads(f.read_text())
        meta = raw.pop("_meta")
        assert (tmp_path / "docs" / meta["file"]).exists()
        d = Document.model_validate(raw)
        assert d.total and d.subtotal is not None and d.tax is not None
        assert abs(sum(i.amount for i in d.line_items) - d.subtotal) <= TOL
        for i in d.line_items:
            assert abs(i.quantity * i.unit_price - i.amount) <= TOL
        assert abs(d.subtotal - (d.discount or 0) + (d.shipping or 0) + d.tax - d.total) <= TOL


def test_deterministic(tmp_path: Path) -> None:
    generate(n=5, seed=11, out=tmp_path / "a", n_dev=1)
    generate(n=5, seed=11, out=tmp_path / "b", n_dev=1)
    for f in (tmp_path / "a" / "labels").glob("*.json"):
        assert f.read_text() == (tmp_path / "b" / "labels" / f.name).read_text()
