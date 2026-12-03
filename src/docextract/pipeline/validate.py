"""Pure-code validation of an extracted Document."""

from __future__ import annotations

from decimal import Decimal

from docextract.schema import REQUIRED_FIELDS, Document, Issue

from .normalize import ISO_4217

TOL = Decimal("0.01")


def _zero(v: Decimal | None) -> Decimal:
    return v if v is not None else Decimal(0)


def validate_document(d: Document) -> list[Issue]:
    issues: list[Issue] = []
    for f in REQUIRED_FIELDS:
        v = getattr(d, f)
        if v is None or v == "":
            issues.append(Issue(code="missing_field", message=f"{f} is missing", fields=[f]))

    for i, it in enumerate(d.line_items):
        if abs(it.quantity * it.unit_price - it.amount) > TOL:
            issues.append(
                Issue(
                    code="line_amount",
                    message=(
                        f"line {i + 1} '{it.description}': quantity {it.quantity} x unit price "
                        f"{it.unit_price} = {it.quantity * it.unit_price}, "
                        f"but amount is {it.amount}"
                    ),
                    fields=[
                        f"line_items.{i}.quantity",
                        f"line_items.{i}.unit_price",
                        f"line_items.{i}.amount",
                    ],
                )
            )

    if d.line_items and d.subtotal is not None:
        s = sum((it.amount for it in d.line_items), Decimal(0))
        if abs(s - d.subtotal) > TOL:
            issues.append(
                Issue(
                    code="subtotal_sum",
                    message=f"line item amounts sum to {s}, but subtotal is {d.subtotal}",
                    fields=["subtotal"],
                )
            )
    elif not d.line_items:
        issues.append(Issue(code="no_line_items", message="no line items extracted", fields=[]))

    if d.subtotal is not None and d.tax is not None and d.total is not None:
        expect = d.subtotal + d.tax + _zero(d.shipping) - _zero(d.discount)
        if abs(expect - d.total) > TOL:
            parts = f"{d.subtotal} + {d.tax}"
            if d.shipping:
                parts += f" + shipping {d.shipping}"
            if d.discount:
                parts += f" - discount {d.discount}"
            issues.append(
                Issue(
                    code="total_sum",
                    message=f"subtotal + tax (+ shipping - discount) = {parts} = {expect}, "
                    f"but total is {d.total}",
                    fields=["subtotal", "tax", "total"],
                )
            )
    if d.total is not None and d.total <= 0:
        issues.append(Issue(code="total_positive", message="total must be > 0", fields=["total"]))

    if d.issue_date and d.due_date and d.due_date < d.issue_date:
        issues.append(
            Issue(
                code="due_before_issue",
                message=f"due date {d.due_date} is before issue date {d.issue_date}",
                fields=["due_date", "issue_date"],
            )
        )
    if d.currency and d.currency.upper() not in ISO_4217:
        issues.append(
            Issue(
                code="bad_currency",
                message=f"'{d.currency}' is not an ISO 4217 currency code",
                fields=["currency"],
            )
        )
    return issues
