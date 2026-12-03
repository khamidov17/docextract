"""Few-shot examples learned from human corrections."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel
from rapidfuzz import fuzz


class FewShotExample(BaseModel):
    vendor_name: str
    doc_id: str | None = None
    text: str  # layout text of the corrected document (may be truncated)
    fields: dict[str, str | None]  # corrected header values, as they should be extracted


class FewShotStore(Protocol):
    def examples_for(self, text: str, limit: int = 3) -> list[FewShotExample]:
        """Examples for the vendor this document text appears to come from."""
        ...


class InMemoryFewShotStore:
    def __init__(self) -> None:
        self._items: list[FewShotExample] = []

    def add(self, ex: FewShotExample) -> None:
        self._items.append(ex)

    def examples_for(self, text: str, limit: int = 3) -> list[FewShotExample]:
        head = " ".join(text[:800].casefold().split())
        hits: list[FewShotExample] = []
        for ex in reversed(self._items):  # newest first
            name = " ".join(ex.vendor_name.casefold().split())
            if name and (name in head or fuzz.partial_ratio(name, head) >= 92):
                hits.append(ex)
            if len(hits) >= limit:
                break
        return hits
