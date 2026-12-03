"""Pipeline nodes (skeleton: replaced by the full implementation)."""

from __future__ import annotations

from docextract.schema import Document

from .state import PipelineState


def load_node(state: PipelineState) -> dict:
    return {"n_pages": 1, "is_scanned": False, "words": [], "text": ""}


def classify_node(state: PipelineState) -> dict:
    return {"doc_type": "invoice"}


def extract_node(state: PipelineState) -> dict:
    return {"document": Document()}


def validate_node(state: PipelineState) -> dict:
    return {"issues": []}


def confidence_node(state: PipelineState) -> dict:
    return {"confidence": {}, "boxes": {}, "sources": {}}


def route_node(state: PipelineState) -> dict:
    return {"status": "needs_review"}
