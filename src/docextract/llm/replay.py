"""Record/replay of structured LLM outputs, keyed by (document, node, call index).

Lets CI re-run the whole evaluation with no API key: the recorded model outputs are fed back
through the real pipeline code (OCR, validation, confidence, routing).
"""

from __future__ import annotations

import contextvars
import gzip
import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Recorder:
    mode: str  # "record" | "replay"
    store: dict[str, dict[str, Any]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def key(self, doc: str, node: str) -> str:
        base = f"{doc}|{node}"
        n = self.counters[base]
        self.counters[base] += 1
        return f"{base}#{n}"

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(self.store, f, sort_keys=True, separators=(",", ":"))

    @classmethod
    def load(cls, path: str | Path, mode: str = "replay") -> Recorder:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return cls(mode=mode, store=json.load(f))


RECORDER: contextvars.ContextVar[Recorder | None] = contextvars.ContextVar("recorder", default=None)
DOC_ID: contextvars.ContextVar[str] = contextvars.ContextVar("doc_id", default="")
