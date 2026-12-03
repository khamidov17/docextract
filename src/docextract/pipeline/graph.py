"""LangGraph wiring and the public entry points: build_graph() and process_file()."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from langgraph.graph import END, START, StateGraph

from docextract.config import Settings, get_settings
from docextract.schema import ExtractionResult

from . import nodes
from .fewshot import FewShotStore
from .state import PipelineState


def build_graph(
    settings: Settings | None = None,
    model: Any = None,
    few_shot_store: FewShotStore | None = None,
) -> Any:
    """Compile the extraction graph: load -> classify -> extract -> validate -> [repair] ->
    confidence -> route."""
    s = settings or get_settings()
    g: StateGraph = StateGraph(PipelineState)
    g.add_node("load", nodes.load_node)
    g.add_node("classify", nodes.classify_node)
    g.add_node("extract", nodes.extract_node)
    g.add_node("validate", nodes.validate_node)
    g.add_node("confidence", nodes.confidence_node)
    g.add_node("route", nodes.route_node)
    g.add_edge(START, "load")
    g.add_edge("load", "classify")
    g.add_edge("classify", "extract")
    g.add_edge("extract", "validate")
    g.add_edge("validate", "confidence")
    g.add_edge("confidence", "route")
    g.add_edge("route", END)
    _ = (s, model, few_shot_store)
    return g.compile()


def process_file(
    path: str | Path,
    settings: Settings | None = None,
    few_shot_store: FewShotStore | None = None,
    model: Any = None,
) -> ExtractionResult:
    """Run the whole pipeline on one file (pdf/png/jpg) and return the extraction result."""
    s = settings or get_settings()
    t0 = time.perf_counter()
    graph = build_graph(s, model, few_shot_store)
    out = graph.invoke({"path": str(path), "trace": []})
    from .result import to_result

    res = to_result(out)
    res.ms = (time.perf_counter() - t0) * 1000
    return res
