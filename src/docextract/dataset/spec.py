"""Random document spec + ground-truth label for one synthetic document."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from docextract.schema import Document, LineItem

from .vendors import ITEM_CATALOGS, VENDORS, Vendor

CUSTOMERS = [
    "Acme Holdings", "Orchid Retail Group", "Delta Manufacturing", "Sunrise Clinics",
    "Pioneer Schools", "Redwood Studios", "Atlas Builders", "Zenith Travel",
    "Kingfisher Pubs", "Lumen Labs", "Harbor Foods", "Quartz Interiors",
]  # fmt: skip
ZERO_DP = {"JPY", "UZS"}
SYMBOL = {"USD": "$", "EUR": "EUR", "GBP": "GBP", "UZS": "UZS", "JPY": "JPY"}


@dataclass
class DocSpec:
    doc_id: str
    vendor: Vendor
    template: str
    doc: Document
    title: str  # printed title: INVOICE / RECEIPT / QUOTATION
    european_numbers: bool
    date_format: str
    show_tax_id: bool
    show_bill_to: bool
    show_due: bool
    show_number: bool
    discount_label: str = "Discount"
    shipping_label: str = "Shipping"
    meta: dict[str, Any] = field(default_factory=dict)


def q(v: Decimal, cur: str) -> Decimal:
    return v.quantize(Decimal(1) if cur in ZERO_DP else Decimal("0.01"), ROUND_HALF_UP)


def fmt_money(v: Decimal, cur: str, european: bool, symbol: bool = True) -> str:
    dp = 0 if cur in ZERO_DP else 2
    s = f"{abs(v):,.{dp}f}"
    if european:
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
    if cur == "USD" and symbol:
        s = "$" + s
    elif cur == "GBP" and symbol:
        s = "£" + s if False else "GBP " + s
    elif cur == "EUR" and symbol:
        s = s + " EUR" if european else "EUR " + s
    elif cur in ("JPY", "UZS") and symbol:
        s = f"{cur} {s}"
    return ("-" if v < 0 else "") + s


def fmt_qty(v: Decimal) -> str:
    return f"{v:f}" if v != v.to_integral() else f"{int(v)}"


def make_spec(index: int, seed: int) -> DocSpec:
    rng = random.Random(seed * 100003 + index)
    vendor = VENDORS[index % len(VENDORS)]
    cur = vendor.currency
    template = vendor.template
    if rng.random() < 0.12:  # occasional deviation from the vendor's usual template
        template = rng.choice(["classic", "two_column", "handwritten"])
        if template == "classic" and vendor.template == "receipt":
            template = "receipt"
    doc_type = "receipt" if template == "receipt" else "invoice"
    if template != "receipt" and rng.random() < 0.04:
        doc_type = "other"
    title = {"receipt": "RECEIPT", "invoice": "INVOICE", "other": "QUOTATION"}[doc_type]
    if template == "european" and doc_type == "invoice":
        title = "INVOICE / RECHNUNG" if vendor.currency == "EUR" else "INVOICE"
    european = cur not in ZERO_DP and (
        template == "european" or (cur == "EUR" and rng.random() < 0.5)
    )

    n_items = {"multipage": rng.randint(22, 48), "receipt": rng.randint(2, 7)}.get(
        template, rng.randint(2, 9)
    )
    cat = ITEM_CATALOGS[vendor.catalog]
    scale = {"USD": 1, "EUR": 1, "GBP": 1, "JPY": 140, "UZS": 12500}[cur]
    items: list[LineItem] = []
    for _ in range(n_items):
        desc, lo, hi = rng.choice(cat)
        if template == "multipage" and rng.random() < 0.5:
            desc = f"{desc} - ref {rng.randint(100, 999)}"
        unit = q(Decimal(rng.uniform(lo, hi) * scale), cur)
        if cur == "UZS":
            unit = (unit / 1000).quantize(Decimal(1)) * 1000
        qty = Decimal(rng.choice([1, 1, 2, 3, 4, 5, 10]))
        if template != "receipt" and cur not in ZERO_DP and rng.random() < 0.15:
            qty = Decimal(rng.choice(["0.5", "1.5", "2.5", "7.5"]))
        items.append(LineItem(description=desc, quantity=qty, unit_price=unit,
                              amount=q(qty * unit, cur)))  # fmt: skip
    subtotal = sum((i.amount for i in items), Decimal(0))
    discount = shipping = None
    if rng.random() < 0.2:
        discount = q(subtotal * Decimal(rng.choice(["0.05", "0.1", "0.15"])), cur)
    if rng.random() < 0.25 and template != "receipt":
        shipping = q(Decimal(rng.uniform(8, 60) * scale), cur)
        if cur == "UZS":
            shipping = (shipping / 1000).quantize(Decimal(1)) * 1000
    tax = q((subtotal - (discount or 0)) * vendor.tax_rate, cur)
    total = subtotal - (discount or Decimal(0)) + (shipping or Decimal(0)) + tax

    issue = date(2025, 1, 1) + timedelta(days=rng.randint(0, 560))
    show_due = doc_type == "invoice" and rng.random() < 0.8
    due = issue + timedelta(days=rng.choice([14, 30, 30, 45])) if show_due else None
    n9 = rng.randint(100_000_000, 999_999_999)
    n7 = rng.randint(1_000_000, 9_999_999)
    n2 = rng.randint(10, 99)
    show_tax_id = rng.random() < 0.7
    tax_id = vendor.tax_id_fmt.format(n=n2, n7=n7, n9=n9) if show_tax_id else None
    show_number = not (doc_type != "invoice" and rng.random() < 0.4) and rng.random() < 0.93
    number = f"{vendor.prefix}-{rng.randint(1000, 99999)}" if show_number else None
    show_bill_to = doc_type != "receipt" or rng.random() < 0.3
    bill_to = rng.choice(CUSTOMERS) if show_bill_to else None
    doc = Document(
        doc_type=doc_type, vendor_name=vendor.name, vendor_tax_id=tax_id, invoice_number=number,
        issue_date=issue, due_date=due, currency=cur, bill_to_name=bill_to, subtotal=subtotal,
        tax=tax, total=total, shipping=shipping, discount=discount, line_items=items,
    )  # fmt: skip
    return DocSpec(
        doc_id=f"doc_{index:03d}", vendor=vendor, template=template, doc=doc, title=title,
        european_numbers=european, date_format=vendor.date_format, show_tax_id=show_tax_id,
        show_bill_to=show_bill_to, show_due=show_due, show_number=show_number,
        discount_label=rng.choice(["Discount", "Volume discount", "Promo discount"]),
        shipping_label=rng.choice(["Shipping", "Delivery", "Freight"]),
    )  # fmt: skip
