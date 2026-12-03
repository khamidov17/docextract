"""Render a DocSpec to PDF (reportlab) with six layout templates."""

from __future__ import annotations

import random
import zlib
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .spec import DocSpec, fmt_money, fmt_qty

A4 = (595.0, 842.0)


def fmt_date(d: Any, fmt: str) -> str:
    if "%B" in fmt or "%b" in fmt:
        return str(d.strftime(fmt).replace(f"{d.day:02d}", str(d.day), 1))
    return str(d.strftime(fmt))


class Page:
    """Tiny top-down text cursor over a reportlab canvas with automatic page breaks."""

    def __init__(self, c: Canvas, w: float, h: float, margin: float = 40, bottom: float = 60):
        self.c, self.w, self.h = c, w, h
        self.m, self.bottom = margin, bottom
        self.y = h - margin
        self.page_no = 1
        self.on_new: Any = None

    def text(
        self,
        x: float,
        y: float,
        s: str,
        font: str = "Helvetica",
        size: float = 10,
        align: str = "l",
        color: Any = colors.black,
        maxw: float | None = None,
    ) -> None:
        if maxw:
            while stringWidth(s, font, size) > maxw and size > 5:
                size -= 0.5
        self.c.setFillColor(color)
        self.c.setFont(font, size)
        if align == "r":
            self.c.drawRightString(x, y, s)
        elif align == "c":
            self.c.drawCentredString(x, y, s)
        else:
            self.c.drawString(x, y, s)

    def line(self, x0: float, y0: float, x1: float, y1: float, wd: float = 0.6) -> None:
        self.c.setLineWidth(wd)
        self.c.setStrokeColor(colors.black)
        self.c.line(x0, y0, x1, y1)

    def ensure(self, need: float) -> bool:
        if self.y - need < self.bottom:
            self.c.showPage()
            self.page_no += 1
            self.y = self.h - self.m
            if self.on_new:
                self.on_new(self)
            return True
        return False


def _money(s: DocSpec, v: Any, symbol: bool = False) -> str:
    return fmt_money(v, s.doc.currency, s.european_numbers, symbol=symbol)


def _meta_lines(s: DocSpec) -> list[tuple[str, str]]:
    d, v = s.doc, s.vendor
    out: list[tuple[str, str]] = []
    if s.show_number and d.invoice_number:
        out.append((v.inv_label, d.invoice_number))
    assert d.issue_date
    out.append((v.date_label, fmt_date(d.issue_date, s.date_format)))
    if s.show_due and d.due_date:
        out.append((v.due_label, fmt_date(d.due_date, s.date_format)))
    return out


def _vendor_block(p: Page, s: DocSpec, x: float, y: float, size: float = 10,
                  align: str = "l") -> float:  # fmt: skip
    p.text(x, y, s.vendor.name, "Helvetica-Bold", size + 4, align)
    y -= size + 4
    p.text(x, y, s.vendor.address, "Helvetica", size - 1, align)
    y -= size + 2
    if s.show_tax_id and s.doc.vendor_tax_id:
        p.text(
            x, y, f"{s.vendor.tax_id_label}: {s.doc.vendor_tax_id}", "Helvetica", size - 1, align
        )
        y -= size + 2
    return y


def _totals(p: Page, s: DocSpec, x_label: float, x_val: float, labels: dict[str, str],
            font: str = "Helvetica", size: float = 10, show_cur: bool = True) -> None:  # fmt: skip
    d = s.doc
    rows: list[tuple[str, str, bool]] = [(labels["subtotal"], _money(s, d.subtotal), False)]
    if d.discount:
        rows.append((s.discount_label, "-" + _money(s, d.discount), False))
    if d.shipping:
        rows.append((s.shipping_label, _money(s, d.shipping), False))
    rows.append((s.vendor.tax_label if labels.get("tax") is None else labels["tax"],
                 _money(s, d.tax), False))  # fmt: skip
    cur = f" {d.currency}" if show_cur else ""
    rows.append((labels["total"], _money(s, d.total, symbol=True) if not show_cur
                 else _money(s, d.total) + cur, True))  # fmt: skip
    p.ensure(len(rows) * (size + 6) + 10)
    for label, val, bold in rows:
        f = font + "-Bold" if bold and font != "Courier" else font
        if font == "Courier" and bold:
            f = "Courier-Bold"
        p.text(x_label, p.y, label, f, size)
        p.text(x_val, p.y, val, f, size, "r")
        p.y -= size + 6


def _table(p: Page, s: DocSpec, cols: list[tuple[str, float, str]], header_fill: Any,
           row_h: float = 18, grid: bool = True, size: float = 9.5) -> None:  # fmt: skip
    """cols = (title, x, align) with x = left edge for 'l' or right edge for 'r'."""
    x_left, x_right = p.m, p.w - p.m

    def header() -> None:
        p.c.setFillColor(header_fill)
        p.c.rect(x_left, p.y - 4, x_right - x_left, row_h, stroke=0, fill=1)
        for title, x, al in cols:
            p.text(x, p.y + 2, title, "Helvetica-Bold", size, al)
        p.y -= row_h

    header()
    prev = p.on_new

    def on_new(pg: Page) -> None:
        if prev:
            prev(pg)
        header()

    p.on_new = on_new
    for it in s.doc.line_items:
        p.ensure(row_h + 4)
        vals = [
            it.description,
            fmt_qty(it.quantity),
            _money(s, it.unit_price),
            _money(s, it.amount),
        ]
        for (_title, x, al), v in zip(cols, vals[-len(cols) :], strict=False):
            maxw = (cols[1][1] - cols[0][1] - 12) if v is it.description and len(cols) > 1 else None
            p.text(x, p.y + 2, v, "Helvetica", size, al, maxw=maxw)
        if grid:
            p.line(x_left, p.y - 4, x_right, p.y - 4, 0.3)
        p.y -= row_h
    p.on_new = prev
    p.y -= 8


def _classic(c: Canvas, s: DocSpec, multipage: bool = False) -> None:
    W, H = A4
    p = Page(c, W, H)
    y = _vendor_block(p, s, 40, H - 50)
    p.text(W - 40, H - 50, s.title, "Helvetica-Bold", 24, "r", colors.HexColor("#1f3a5f"))
    my = H - 78
    for lab, val in _meta_lines(s):
        p.text(W - 150, my, f"{lab}:", "Helvetica-Bold", 9.5, "r")
        p.text(W - 40, my, val, "Helvetica", 9.5, "r")
        my -= 13
    p.y = min(y, my) - 24
    if s.doc.bill_to_name:
        p.text(40, p.y, "Bill To:", "Helvetica-Bold", 9.5)
        p.text(40, p.y - 13, s.doc.bill_to_name, "Helvetica", 10)
        p.y -= 40
    if multipage:
        p.on_new = lambda pg: pg.text(
            40, pg.h - 40, f"{s.vendor.name} - {s.title} {s.doc.invoice_number or ''} (cont.)",
            "Helvetica-Oblique", 9)  # fmt: skip
    cols = [("Description", 44, "l"), ("Qty", 330, "r"), ("Unit Price", 430, "r"),
            ("Amount", W - 44, "r")]  # fmt: skip
    _table(p, s, cols, colors.HexColor("#dfe7f2"), row_h=16 if multipage else 18)
    _totals(p, s, W - 220, W - 44, {"subtotal": "Subtotal", "total": "Total"}, show_cur=False)
    p.text(40, 40, f"Thank you for your business. {s.vendor.name}", "Helvetica-Oblique", 8)


def _two_column(c: Canvas, s: DocSpec) -> None:
    W, H = A4
    p = Page(c, W, H)
    c.setFillColor(colors.HexColor("#eef1f5"))
    c.rect(0, 0, 190, H, stroke=0, fill=1)
    y = _vendor_block(p, s, 20, H - 50, size=9)
    y -= 14
    for lab, val in _meta_lines(s):
        p.text(20, y, lab, "Helvetica-Bold", 8.5)
        p.text(20, y - 12, val, "Helvetica", 9.5)
        y -= 30
    if s.doc.bill_to_name:
        p.text(20, y, "Billed to", "Helvetica-Bold", 8.5)
        p.text(20, y - 12, s.doc.bill_to_name, "Helvetica", 9.5, maxw=160)
    p.text(W - 40, H - 52, s.title, "Helvetica-Bold", 26, "r", colors.HexColor("#444444"))
    p.m = 205
    p.y = H - 110
    cols = [("Item", 210, "l"), ("Qty", 395, "r"), ("Rate", 465, "r"), ("Total", W - 40, "r")]
    p.m = 205
    _table(p, s, cols, colors.HexColor("#d9d9d9"), row_h=20, grid=False)
    _totals(p, s, W - 190, W - 40, {"subtotal": "Sub-total", "total": "Amount due"}, show_cur=False)


def _european(c: Canvas, s: DocSpec) -> None:
    W, H = A4
    p = Page(c, W, H)
    _vendor_block(p, s, W - 40, H - 50, align="r")
    p.text(40, H - 55, s.title, "Helvetica-Bold", 20)
    y = H - 85
    for lab, val in _meta_lines(s):
        p.text(40, y, f"{lab}:", "Helvetica", 9.5)
        p.text(150, y, val, "Helvetica-Bold", 9.5)
        y -= 13
    if s.doc.bill_to_name:
        p.text(40, y - 8, "To:", "Helvetica", 9.5)
        p.text(150, y - 8, s.doc.bill_to_name, "Helvetica-Bold", 10)
        y -= 20
    p.y = y - 24
    cols = [("Pos. Description", 44, "l"), ("Qty", 340, "r"), ("Unit price", 440, "r"),
            ("Net amount", W - 44, "r")]  # fmt: skip
    _table(p, s, cols, colors.HexColor("#f0f0f0"), row_h=17, grid=True)
    _totals(p, s, W - 240, W - 44, {"subtotal": "Net total", "total": "Total amount"})
    p.text(40, 50, "Bank: IBAN XX00 0000 0000 0000 0000 00  |  Payment terms: net 30 days",
           "Helvetica", 7.5)  # fmt: skip


def _handwritten(c: Canvas, s: DocSpec) -> None:
    W, H = A4
    p = Page(c, W, H)
    rng = random.Random(zlib.crc32(s.doc_id.encode()))
    x = 40.0
    for ch in s.vendor.name:
        c.saveState()
        c.translate(x, H - 60 + rng.uniform(-2.5, 2.5))
        c.rotate(rng.uniform(-5, 5))
        c.setFont("Times-BoldItalic", 30)
        c.setFillColor(colors.HexColor("#2b2b6b"))
        c.drawString(0, 0, ch)
        c.restoreState()
        x += stringWidth(ch, "Times-BoldItalic", 30) + rng.uniform(-0.5, 1.0)
    y = H - 80
    p.text(40, y, s.vendor.address, "Times-Italic", 10)
    y -= 13
    if s.show_tax_id and s.doc.vendor_tax_id:
        p.text(40, y, f"{s.vendor.tax_id_label} {s.doc.vendor_tax_id}", "Times-Roman", 9)
        y -= 13
    p.text(W - 40, H - 60, s.title.title(), "Times-Bold", 18, "r")
    my = H - 80
    for lab, val in _meta_lines(s):
        p.text(W - 40, my, f"{lab}: {val}", "Times-Roman", 10.5, "r")
        my -= 13
    p.y = min(y, my) - 22
    if s.doc.bill_to_name:
        p.text(40, p.y, f"For: {s.doc.bill_to_name}", "Times-Roman", 11)
        p.y -= 28
    cols = [
        ("Description", 44, "l"),
        ("Qty", 340, "r"),
        ("Price", 440, "r"),
        ("Amount", W - 44, "r"),
    ]
    _table(p, s, cols, colors.white, row_h=18, grid=True)
    _totals(p, s, W - 210, W - 44, {"subtotal": "Subtotal", "total": "TOTAL"},
            font="Helvetica", show_cur=False)  # fmt: skip


def _receipt(c: Canvas, s: DocSpec, width: float, height: float) -> None:
    p = Page(c, width, height, margin=14, bottom=10)
    cx = width / 2
    d = s.doc
    y = height - 24
    p.text(cx, y, s.vendor.name.upper(), "Courier-Bold", 11, "c", maxw=width - 24)
    y -= 12
    p.text(cx, y, s.vendor.address, "Courier", 6.5, "c", maxw=width - 20)
    y -= 10
    if s.show_tax_id and d.vendor_tax_id:
        p.text(
            cx, y, f"{s.vendor.tax_id_label} {d.vendor_tax_id}", "Courier", 7, "c", maxw=width - 20
        )
        y -= 10
    p.text(cx, y - 4, s.title, "Courier-Bold", 10, "c")
    y -= 20
    for lab, val in _meta_lines(s):
        p.text(14, y, f"{lab} {val}", "Courier", 7.5, maxw=width - 28)
        y -= 10
    if d.bill_to_name:
        p.text(14, y, f"Customer: {d.bill_to_name}", "Courier", 7.5, maxw=width - 28)
        y -= 10
    p.line(14, y, width - 14, y, 0.4)
    y -= 12
    for it in d.line_items:
        p.text(14, y, it.description, "Courier", 7.5, maxw=width - 28)
        y -= 9
        p.text(22, y, f"{fmt_qty(it.quantity)} x {_money(s, it.unit_price)}", "Courier", 7)
        p.text(width - 14, y, _money(s, it.amount), "Courier", 7.5, "r")
        y -= 11
    p.line(14, y + 4, width - 14, y + 4, 0.4)
    y -= 6
    rows = [("Subtotal", _money(s, d.subtotal))]
    if d.discount:
        rows.append((s.discount_label, "-" + _money(s, d.discount)))
    rows.append((s.vendor.tax_label, _money(s, d.tax)))
    rows.append(("TOTAL", _money(s, d.total, symbol=True)))
    for lab, val in rows:
        f = "Courier-Bold" if lab == "TOTAL" else "Courier"
        p.text(14, y, lab, f, 8)
        p.text(width - 14, y, val, f, 8, "r")
        y -= 11
    p.text(cx, y - 6, "THANK YOU - COME AGAIN", "Courier", 7, "c")


def receipt_height(s: DocSpec) -> float:
    return 190 + 20 * len(s.doc.line_items)


def render_pdf(s: DocSpec, path: Path) -> None:
    if s.template == "receipt":
        w, h = 226.0, receipt_height(s)
        c = Canvas(str(path), pagesize=(w, h))
        _receipt(c, s, w, h)
    else:
        c = Canvas(str(path), pagesize=A4)
        {
            "classic": lambda: _classic(c, s),
            "multipage": lambda: _classic(c, s, multipage=True),
            "two_column": lambda: _two_column(c, s),
            "european": lambda: _european(c, s),
            "handwritten": lambda: _handwritten(c, s),
        }[s.template]()
    c.setTitle(s.doc_id)
    c.save()
