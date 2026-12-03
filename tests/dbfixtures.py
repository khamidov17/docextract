"""Shared helpers for API and worker tests. Only ever touches a database named *_test."""

from __future__ import annotations

import io
import os
from decimal import Decimal

import psycopg
import pytest
from reportlab.pdfgen import canvas

from docextract import db
from docextract.schema import Box, Document, ExtractionResult, Issue, LineItem, TraceEvent

TEST_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://docextract:docextract@localhost:5434/docextract_test"
)


@pytest.fixture
def db_url() -> str:
    assert psycopg.conninfo.conninfo_to_dict(TEST_URL)["dbname"].endswith("_test")
    try:
        conn = db.connect(TEST_URL)
    except psycopg.OperationalError:
        if os.environ.get("CI"):
            raise
        pytest.skip("test database not reachable")
    with conn:
        db.migrate(conn)
        db.reset_database_for_tests(conn)
    return TEST_URL


def make_pdf(text: str = "Invoice") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 750, text)
    c.save()
    return buf.getvalue()


def fake_result(vendor: str = "Acme Ltd", total: str = "110.00", status: str = "needs_review"):
    doc = Document(
        doc_type="invoice",
        vendor_name=vendor,
        invoice_number="INV-1",
        issue_date="2026-03-04",
        currency="USD",
        subtotal=Decimal("100.00"),
        tax=Decimal("10.00"),
        total=Decimal(total),
        line_items=[
            LineItem(
                description="Widget",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            )
        ],
    )
    return ExtractionResult(
        document=doc,
        status=status,
        confidence={"vendor_name": 0.95, "total": 0.5, "line_items.0.amount": 0.9},
        boxes={"vendor_name": [Box(page=0, x0=0.1, y0=0.1, x1=0.4, y1=0.15)]},
        issues=[Issue(code="sum", message="check", fields=["total"])],
        trace=[TraceEvent(node="extract", ms=10.0, tokens=100, cost_usd=0.001)],
        text=f"{vendor}\nInvoice INV-1\nTotal {total}",
        n_pages=1,
        tokens=100,
        cost_usd=0.001,
        ms=12.0,
    )
