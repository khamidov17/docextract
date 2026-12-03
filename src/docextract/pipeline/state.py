from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from docextract.schema import (
    Document,
    ExtractedField,
    Issue,
    LLMExtraction,
    TraceEvent,
)


class Word(TypedDict):
    text: str
    page: int
    bbox: tuple[float, float, float, float]  # normalised 0..1
    conf: float
    line: int


class PipelineState(TypedDict, total=False):
    path: str
    kind: str  # pdf_text | pdf_scan | image
    n_pages: int
    is_scanned: bool
    words: list[Word]
    text: str
    ocr_ms: float
    doc_type: str
    raw: LLMExtraction  # LLM output that was kept (first or repaired)
    first_raw: LLMExtraction
    repaired: bool
    document: Document
    issues: list[Issue]
    first_issues: list[Issue]
    confidence: dict[str, float]
    boxes: dict[str, list[Any]]
    sources: dict[str, str]
    status: str
    trace: Annotated[list[TraceEvent], operator.add]


__all__ = ["ExtractedField", "PipelineState", "Word"]
