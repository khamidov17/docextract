from __future__ import annotations

import json
from pathlib import Path

import pytest

from docextract.config import Settings
from docextract.llm import FakeChatModel, structured
from docextract.pipeline import InMemoryFewShotStore, build_graph, process_file
from docextract.pipeline.confidence import compute_confidence
from docextract.pipeline.fewshot import FewShotExample
from docextract.pipeline.nodes import route_status
from docextract.pipeline.state import Word
from docextract.pipeline.text import assign_lines, layout_text
from docextract.schema import ExtractedField, Issue, LLMExtraction

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "docs"


def ef(v: str, src: str | None = None) -> dict[str, str | None]:
    return {"value": v, "source": src or v}


def good_raw(path: Path) -> str:
    lab = json.loads((ROOT / "data" / "labels" / f"{path.stem}.json").read_text())
    out: dict[str, object] = {}
    keys = ("vendor_name", "vendor_tax_id", "invoice_number", "issue_date", "due_date", "currency")
    keys += ("bill_to_name", "subtotal", "tax", "total", "shipping", "discount")
    for k in keys:
        v = lab.get(k)
        out[k] = {"value": None if v is None else str(v), "source": None if v is None else str(v)}
    out["line_items"] = [
        {"description": i["description"], "quantity": str(i["quantity"]),
         "unit_price": str(i["unit_price"]), "amount": str(i["amount"]), "source": None}
        for i in lab["line_items"]
    ]  # fmt: skip
    return json.dumps(out)


def first_digital() -> Path:
    for f in sorted((ROOT / "data" / "labels").glob("*.json")):
        m = json.loads(f.read_text())["_meta"]
        if not m["scanned"] and m["file"].endswith(".pdf") and m["template"] == "classic":
            return DOCS / m["file"]
    raise AssertionError("no digital classic doc")


def test_structured_parses_and_retries() -> None:
    model = FakeChatModel(responses=["not json at all", '```json\n{"doc_type": "receipt"}\n```'])
    from pydantic import BaseModel

    class Out(BaseModel):
        doc_type: str

    obj, usage = structured(model, Out, [], node="t")
    assert obj.doc_type == "receipt"
    assert len(model.calls) == 2
    assert usage.tokens > 0


def test_end_to_end_with_fake_model_auto_approves() -> None:
    path = first_digital()
    model = FakeChatModel(responses=[good_raw(path)])
    res = process_file(path, Settings(llm_provider="fake"), model=model)
    assert res.issues == []
    assert res.status == "auto_approved"
    assert res.document.total is not None
    assert min(res.confidence[f] for f in ("vendor_name", "total", "issue_date")) >= 0.95
    assert res.boxes["total"] and 0 <= res.boxes["total"][0].x0 < res.boxes["total"][0].x1 <= 1
    assert [t.node for t in res.trace][:2] == ["load", "classify"]
    assert res.tokens > 0


def test_wrong_total_triggers_repair_and_review() -> None:
    path = first_digital()
    good = json.loads(good_raw(path))
    bad = json.loads(good_raw(path))
    bad["total"] = ef("1.23")
    model = FakeChatModel(responses=[json.dumps(bad), json.dumps(bad)])
    res = process_file(path, Settings(llm_provider="fake"), model=model)
    assert any(i.code == "total_sum" for i in res.issues)
    assert res.status == "needs_review"
    assert "repair" in [t.node for t in res.trace]
    assert res.confidence["total"] <= 0.5

    # a repair that fixes it is kept, but the disagreement caps confidence
    model2 = FakeChatModel(responses=[json.dumps(bad), json.dumps(good)])
    res2 = process_file(path, Settings(llm_provider="fake"), model=model2)
    assert res2.issues == []
    assert res2.confidence["total"] <= 0.6


def test_hallucinated_value_gets_low_confidence() -> None:
    path = first_digital()
    raw = json.loads(good_raw(path))
    raw["invoice_number"] = ef("ZZ-99999")
    model = FakeChatModel(responses=[json.dumps(raw)])
    res = process_file(path, Settings(llm_provider="fake", enable_repair=False), model=model)
    assert res.confidence["invoice_number"] < 0.5
    assert res.status == "needs_review"


def test_no_repair_config_skips_repair_node() -> None:
    path = first_digital()
    bad = json.loads(good_raw(path))
    bad["subtotal"] = ef("1.00")
    model = FakeChatModel(responses=[json.dumps(bad)])
    res = process_file(path, Settings(llm_provider="fake", enable_repair=False), model=model)
    assert "repair" not in [t.node for t in res.trace]


def test_few_shot_examples_are_in_prompt() -> None:
    path = first_digital()
    raw = json.loads(good_raw(path))
    store = InMemoryFewShotStore()
    vendor = raw["vendor_name"]["value"]
    store.add(
        FewShotExample(vendor_name=vendor, text="EXAMPLE DOC", fields={"invoice_number": "X-1"})
    )
    model = FakeChatModel(responses=[json.dumps(raw)])
    process_file(path, Settings(llm_provider="fake"), few_shot_store=store, model=model)
    prompt = " ".join(str(m.content) for m in model.calls[0])
    assert "EXAMPLE DOC" in prompt and "X-1" in prompt


def test_graph_compiles() -> None:
    g = build_graph(Settings(llm_provider="fake"), model=FakeChatModel(responses=["{}"]))
    assert {"load", "classify", "extract", "validate", "repair", "confidence", "route"} <= set(
        g.get_graph().nodes
    )


def mkwords(rows: list[list[str]]) -> list[Word]:
    words: list[Word] = []
    for r, row in enumerate(rows):
        for c, t in enumerate(row):
            words.append(
                Word(text=t, page=0, bbox=(0.1 + 0.15 * c, 0.1 + 0.05 * r, 0.2 + 0.15 * c,
                                           0.13 + 0.05 * r), conf=0.9, line=-1)
            )  # fmt: skip
    assign_lines(words)
    return words


def test_confidence_uses_ocr_confidence_and_missing_values() -> None:
    words = mkwords([["Acme", "Ltd"], ["Total", "$10.00"], ["Date:", "2026-01-02"]])
    from datetime import date
    from decimal import Decimal

    from docextract.schema import Document

    doc = Document(vendor_name="Acme Ltd", currency="USD", issue_date=date(2026, 1, 2),
                   subtotal=Decimal("10"), tax=Decimal("0"), total=Decimal("10"))  # fmt: skip
    raw = LLMExtraction(
        vendor_name=ExtractedField(value="Acme Ltd", source="Acme Ltd"),
        total=ExtractedField(value="10.00", source="Total $10.00"),
        issue_date=ExtractedField(value="2026-01-02", source="Date: 2026-01-02"),
    )
    conf, boxes, _ = compute_confidence(doc, raw, words, [])
    assert conf["vendor_name"] > 0.8 and conf["total"] > 0.8 and conf["issue_date"] > 0.8
    assert conf["tax"] == 0.0 or conf["tax"] < 0.5  # "0" not found in the text
    assert boxes["total"][0].y0 > boxes["vendor_name"][0].y0
    assert layout_text(words).count("\n") >= 3


def test_route_status() -> None:
    conf = {f: 0.95 for f in ("vendor_name", "issue_date", "currency", "subtotal", "tax", "total")}
    assert route_status("invoice", conf, [], 0.85) == "auto_approved"
    assert route_status("invoice", {**conf, "total": 0.8}, [], 0.85) == "needs_review"
    assert route_status("invoice", conf, [Issue(code="x", message="m")], 0.85) == "needs_review"
    assert route_status("other", conf, [], 0.85) == "needs_review"
    assert route_status("invoice", {**conf, "due_date": 0.4}, [], 0.85) == "needs_review"


@pytest.mark.parametrize("name", ["doc_002", "doc_003"])
def test_text_extraction_digital_and_scanned(name: str) -> None:
    from docextract.pipeline.text import load_document

    f = next(DOCS.glob(f"{name}.*"))
    r = load_document(f)
    assert r["words"] and "total" in r["text"].lower()
    assert r["is_scanned"] == (f.suffix != ".pdf" or r["ocr_ms"] > 0)
