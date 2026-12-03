from __future__ import annotations

from typing import Any

from docextract.schema import Document, ExtractionResult


def to_result(out: dict[str, Any]) -> ExtractionResult:
    trace = out.get("trace", [])
    return ExtractionResult(
        document=out.get("document") or Document(),
        doc_type=out.get("doc_type", "invoice"),
        status=out.get("status", "needs_review"),
        confidence=out.get("confidence", {}),
        boxes=out.get("boxes", {}),
        sources=out.get("sources", {}),
        issues=out.get("issues", []),
        trace=trace,
        text=out.get("text", ""),
        n_pages=out.get("n_pages", 1),
        is_scanned=out.get("is_scanned", False),
        tokens=sum(t.tokens for t in trace),
        cost_usd=sum(t.cost_usd for t in trace),
        ocr_ms=out.get("ocr_ms", 0.0),
    )
