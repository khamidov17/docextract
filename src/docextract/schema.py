"""Document schema and extraction result types."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

DocType = Literal["invoice", "receipt", "other"]
Status = Literal["auto_approved", "needs_review"]

HEADER_FIELDS = [
    "doc_type",
    "vendor_name",
    "vendor_tax_id",
    "invoice_number",
    "issue_date",
    "due_date",
    "currency",
    "bill_to_name",
    "subtotal",
    "tax",
    "total",
]
REQUIRED_FIELDS = ["vendor_name", "issue_date", "currency", "subtotal", "tax", "total"]
MONEY_FIELDS = ["subtotal", "tax", "total"]
DATE_FIELDS = ["issue_date", "due_date"]


class LineItem(BaseModel):
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


class Document(BaseModel):
    doc_type: DocType = "invoice"
    vendor_name: str = ""
    vendor_tax_id: str | None = None
    invoice_number: str | None = None
    issue_date: date | None = None
    due_date: date | None = None
    currency: str = ""
    bill_to_name: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    shipping: Decimal | None = None
    discount: Decimal | None = None
    line_items: list[LineItem] = Field(default_factory=list)


class ExtractedField(BaseModel):
    """One extracted field as the LLM returns it: value plus the text it was read from."""

    value: str | None = None
    source: str | None = None


class LLMLineItem(BaseModel):
    description: str = ""
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None
    source: str | None = None


class LLMExtraction(BaseModel):
    """Raw (string) extraction produced by the LLM; normalised into Document by code."""

    vendor_name: ExtractedField = Field(default_factory=ExtractedField)
    vendor_tax_id: ExtractedField = Field(default_factory=ExtractedField)
    invoice_number: ExtractedField = Field(default_factory=ExtractedField)
    issue_date: ExtractedField = Field(default_factory=ExtractedField)
    due_date: ExtractedField = Field(default_factory=ExtractedField)
    currency: ExtractedField = Field(default_factory=ExtractedField)
    bill_to_name: ExtractedField = Field(default_factory=ExtractedField)
    subtotal: ExtractedField = Field(default_factory=ExtractedField)
    tax: ExtractedField = Field(default_factory=ExtractedField)
    total: ExtractedField = Field(default_factory=ExtractedField)
    shipping: ExtractedField = Field(default_factory=ExtractedField)
    discount: ExtractedField = Field(default_factory=ExtractedField)
    line_items: list[LLMLineItem] = Field(default_factory=list)


class Issue(BaseModel):
    code: str
    message: str
    fields: list[str] = Field(default_factory=list)


class Box(BaseModel):
    page: int
    x0: float
    y0: float
    x1: float
    y1: float  # normalised 0..1 of page width/height


class TraceEvent(BaseModel):
    node: str
    ms: float = 0.0
    tokens: int = 0
    cost_usd: float = 0.0
    info: dict[str, Any] = Field(default_factory=dict)


class ExtractionResult(BaseModel):
    document: Document
    doc_type: DocType = "invoice"
    status: Status = "needs_review"
    confidence: dict[str, float] = Field(
        default_factory=dict
    )  # "vendor_name", "line_items.0.amount"
    boxes: dict[str, list[Box]] = Field(default_factory=dict)
    sources: dict[str, str] = Field(default_factory=dict)
    issues: list[Issue] = Field(default_factory=list)
    trace: list[TraceEvent] = Field(default_factory=list)
    text: str = ""
    n_pages: int = 1
    is_scanned: bool = False
    tokens: int = 0
    cost_usd: float = 0.0
    ms: float = 0.0
    ocr_ms: float = 0.0
