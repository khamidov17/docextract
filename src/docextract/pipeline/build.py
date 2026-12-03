"""LLMExtraction (strings) -> Document (typed), tolerant of messy model output."""

from __future__ import annotations

from decimal import Decimal

from docextract.schema import Document, LineItem, LLMExtraction

from .normalize import parse_iso, parse_money

_CUR_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "¥": "JPY"}


def _s(v: str | None) -> str | None:
    if v is None:
        return None
    t = str(v).strip()
    return t if t and t.lower() not in ("null", "none", "n/a") else None


def build_document(raw: LLMExtraction, doc_type: str) -> Document:
    cur = (_s(raw.currency.value) or "").strip()
    cur = _CUR_SYMBOLS.get(cur, cur.upper())
    disc = parse_money(raw.discount.value)
    items: list[LineItem] = []
    for it in raw.line_items:
        qty, unit, amt = (
            parse_money(it.quantity),
            parse_money(it.unit_price),
            parse_money(it.amount),
        )
        if qty is None and unit is None and amt is None and not it.description.strip():
            continue
        if amt is None and qty is not None and unit is not None:
            amt = qty * unit
        if qty is None and unit and amt is not None and unit != 0:
            qty = amt / unit
        items.append(
            LineItem(
                description=it.description.strip(),
                quantity=qty if qty is not None else Decimal(0),
                unit_price=unit if unit is not None else Decimal(0),
                amount=amt if amt is not None else Decimal(0),
            )
        )
    dt = doc_type if doc_type in ("invoice", "receipt", "other") else "invoice"
    return Document(
        doc_type=dt,
        vendor_name=_s(raw.vendor_name.value) or "",
        vendor_tax_id=_s(raw.vendor_tax_id.value),
        invoice_number=_s(raw.invoice_number.value),
        issue_date=parse_iso(raw.issue_date.value),
        due_date=parse_iso(raw.due_date.value),
        currency=cur,
        bill_to_name=_s(raw.bill_to_name.value),
        subtotal=parse_money(raw.subtotal.value),
        tax=parse_money(raw.tax.value),
        total=parse_money(raw.total.value),
        shipping=parse_money(raw.shipping.value),
        discount=abs(disc) if disc is not None else None,
        line_items=items,
    )
