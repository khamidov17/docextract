"""Pipeline nodes. Each node appends a trace event {node, ms, tokens, cost_usd}."""

from __future__ import annotations

import re
import time
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from docextract.config import Settings
from docextract.llm import Usage, get_chat_model, structured
from docextract.schema import HEADER_FIELDS, REQUIRED_FIELDS, Issue, LLMExtraction, TraceEvent

from .build import build_document
from .confidence import compute_confidence
from .fewshot import FewShotExample, FewShotStore
from .prompts import CLASSIFY_SYSTEM, EXTRACT_SYSTEM, extract_user, repair_user
from .state import PipelineState
from .text import load_document
from .validate import validate_document


class ClassifyOut(BaseModel):
    doc_type: str = "invoice"


def _trace(node: str, t0: float, usage: Usage | None = None, **info: Any) -> list[TraceEvent]:
    return [
        TraceEvent(
            node=node,
            ms=round((time.perf_counter() - t0) * 1000, 1),
            tokens=usage.tokens if usage else 0,
            cost_usd=round(usage.cost_usd, 6) if usage else 0.0,
            info=info,
        )
    ]


def heuristic_doc_type(text: str) -> str | None:
    t = text.lower()
    if re.search(r"quotation|\bquote\b|proforma|delivery note|purchase order", t):
        return "other"
    inv = len(re.findall(r"invoice|rechnung|facture|factura", t))
    rec = len(re.findall(r"receipt|beleg\b|quittung|recu\b", t))
    if inv > rec and inv > 0:
        return "invoice"
    if rec > inv:
        return "receipt"
    return None


class Nodes:
    def __init__(
        self,
        settings: Settings,
        model: BaseChatModel | None = None,
        few_shot_store: FewShotStore | None = None,
    ):
        self.s = settings
        self._model = model
        self.store = few_shot_store

    @property
    def model(self) -> BaseChatModel:
        if self._model is None:
            self._model = get_chat_model(self.s)
        return self._model

    def _doc_id(self, state: PipelineState) -> str:
        from pathlib import Path

        return Path(state["path"]).stem

    def load(self, state: PipelineState) -> dict[str, Any]:
        t0 = time.perf_counter()
        d = load_document(state["path"])
        return {
            **d,
            "trace": _trace(
                "load",
                t0,
                kind=d["kind"],
                pages=d["n_pages"],
                words=len(d["words"]),
                ocr_ms=round(d["ocr_ms"], 1),
            ),
        }

    def classify(self, state: PipelineState) -> dict[str, Any]:
        t0 = time.perf_counter()
        guess = heuristic_doc_type(state["text"][:1500])
        if guess:
            return {"doc_type": guess, "trace": _trace("classify", t0, method="rules")}
        out, usage = structured(
            self.model,
            ClassifyOut,
            [
                SystemMessage(content=CLASSIFY_SYSTEM),
                HumanMessage(content=state["text"][:2500]),
            ],
            node="classify",
            doc=self._doc_id(state),
        )
        dt = out.doc_type if out.doc_type in ("invoice", "receipt", "other") else "other"
        return {"doc_type": dt, "trace": _trace("classify", t0, usage, method="llm")}

    def _examples(self, state: PipelineState) -> list[FewShotExample]:
        if self.store is None or self.s.max_few_shot <= 0:
            return []
        return self.store.examples_for(state["text"], self.s.max_few_shot)

    def extract(self, state: PipelineState) -> dict[str, Any]:
        t0 = time.perf_counter()
        ex = self._examples(state)
        raw, usage = structured(
            self.model,
            LLMExtraction,
            [
                SystemMessage(content=EXTRACT_SYSTEM),
                HumanMessage(content=extract_user(state["text"], ex)),
            ],
            node="extract",
            doc=self._doc_id(state),
        )
        doc = build_document(raw, state.get("doc_type", "invoice"))
        issues = validate_document(doc)
        return {
            "raw": raw,
            "first_raw": raw,
            "document": doc,
            "issues": issues,
            "first_issues": issues,
            "repaired": False,
            "trace": _trace("extract", t0, usage, few_shot=len(ex)),
        }

    def validate(self, state: PipelineState) -> dict[str, Any]:
        t0 = time.perf_counter()
        issues = validate_document(state["document"])
        return {"issues": issues, "trace": _trace("validate", t0, issues=len(issues))}

    def should_repair(self, state: PipelineState) -> str:
        return "repair" if (state["issues"] and self.s.enable_repair) else "confidence"

    def repair(self, state: PipelineState) -> dict[str, Any]:
        t0 = time.perf_counter()
        problems = [i.message for i in state["issues"]]
        raw, usage = structured(
            self.model,
            LLMExtraction,
            [
                SystemMessage(content=EXTRACT_SYSTEM),
                HumanMessage(
                    content=repair_user(state["text"], state["raw"], problems),
                ),
            ],
            node="repair",
            doc=self._doc_id(state),
        )
        doc = build_document(raw, state.get("doc_type", "invoice"))
        issues = validate_document(doc)
        better = len(issues) < len(state["issues"])
        out: dict[str, Any] = {
            "repaired": True,
            "trace": _trace("repair", t0, usage, kept="repair" if better else "first",
                            issues_before=len(state["issues"]), issues_after=len(issues)),
        }  # fmt: skip
        if better:
            out.update({"raw": raw, "document": doc, "issues": issues})
        return out

    def confidence(self, state: PipelineState) -> dict[str, Any]:
        t0 = time.perf_counter()
        first_doc = None
        if state.get("repaired"):
            first_doc = build_document(state["first_raw"], state.get("doc_type", "invoice"))
        conf, boxes, sources = compute_confidence(
            state["document"], state["raw"], state["words"], state["issues"], first_doc
        )
        return {
            "confidence": conf,
            "boxes": boxes,
            "sources": sources,
            "trace": _trace("confidence", t0),
        }

    def route(self, state: PipelineState) -> dict[str, Any]:
        t0 = time.perf_counter()
        status = route_status(
            state["document"].doc_type,
            state["confidence"],
            state["issues"],
            self.s.auto_approve_threshold,
        )
        return {
            "status": status,
            "document": state["document"].model_copy(update={"doc_type": state["doc_type"]}),
            "trace": _trace("route", t0, status=status),
        }


def route_status(
    doc_type: str, conf: dict[str, float], issues: list[Issue], threshold: float
) -> str:
    """auto_approved when every required field (and every field that was filled or whose absence
    looks doubtful) is >= threshold and there are no validation issues."""
    if issues or doc_type == "other":
        return "needs_review"
    for f in HEADER_FIELDS:
        if f == "doc_type":
            continue
        c = conf.get(f)
        if c is None:
            if f in REQUIRED_FIELDS:
                return "needs_review"
            continue
        if c < threshold:
            return "needs_review"
    return "auto_approved"
