"""Disk cache for chat model calls (LLM_CACHE=1) so reruns are free and deterministic."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from langchain_core.caches import BaseCache
from langchain_core.load import dumps, loads
from langchain_core.outputs import Generation


class DiskCache(BaseCache):
    def __init__(self, directory: str | Path = ".cache/llm") -> None:
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, prompt: str, llm_string: str) -> Path:
        h = hashlib.sha256(f"{llm_string}\x00{prompt}".encode()).hexdigest()
        return self.dir / f"{h}.json"

    def lookup(self, prompt: str, llm_string: str) -> Sequence[Generation] | None:
        p = self._path(prompt, llm_string)
        if not p.exists():
            return None
        try:
            return [loads(json.dumps(g)) for g in json.loads(p.read_text())]
        except Exception:
            return None

    def update(self, prompt: str, llm_string: str, return_val: Sequence[Generation]) -> None:
        p = self._path(prompt, llm_string)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps([json.loads(dumps(g)) for g in return_val]))
        tmp.replace(p)

    def clear(self, **kwargs: Any) -> None:
        for f in self.dir.glob("*.json"):
            f.unlink()
