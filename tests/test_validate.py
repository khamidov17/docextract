from __future__ import annotations

from datetime import date
from decimal import Decimal as D

from docextract.pipeline.validate import validate_document
from docextract.schema import Document, LineItem


def good() -> Document:
    return Document(
        doc_type="invoice",
        vendor_name="Acme",
        issue_date=date(2026, 3, 4),
        due_date=date(2026, 4, 3),
        currency="USD",
        subtotal=D("110.00"),
        tax=D("11.00"),
        total=D("121.00"),
        line_items=[
            LineItem(description="a", quantity=D(2), unit_price=D("30.00"), amount=D("60.00")),
            LineItem(description="b", quantity=D(1), unit_price=D("50.00"), amount=D("50.00")),
        ],
    )


def codes(d: Document) -> set[str]:
    return {i.code for i in validate_document(d)}


def test_valid_document_has_no_issues() -> None:
    assert validate_document(good()) == []


def test_line_amount_mismatch() -> None:
    d = good()
    d.line_items[0].amount = D("61.00")
    assert "line_amount" in codes(d)


def test_subtotal_mismatch() -> None:
    d = good()
    d.subtotal = D("100.00")
    assert "subtotal_sum" in codes(d)


def test_total_mismatch_and_tolerance() -> None:
    d = good()
    d.total = D("121.01")
    assert validate_document(d) == []  # within +-0.01
    d.total = D("125.00")
    assert "total_sum" in codes(d)


def test_shipping_and_discount() -> None:
    d = good()
    d.shipping = D("10.00")
    d.discount = D("5.00")
    d.total = D("126.00")
    assert validate_document(d) == []


def test_due_before_issue_bad_currency_zero_total() -> None:
    d = good()
    d.due_date = date(2026, 3, 1)
    d.currency = "ZZZ"
    assert {"due_before_issue", "bad_currency"} <= codes(d)
    d2 = good()
    d2.total = D("0")
    assert "total_positive" in codes(d2)


def test_missing_required() -> None:
    d = good()
    d.vendor_name = ""
    d.issue_date = None
    issues = validate_document(d)
    missing = {f for i in issues if i.code == "missing_field" for f in i.fields}
    assert missing == {"vendor_name", "issue_date"}
