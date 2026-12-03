"""Pure-code per-field confidence (0..1) and word boxes for highlighting.

Signals: the value is found in the document text (verbatim or fuzzy), the model's source snippet
is real and contains the value, OCR confidence of the matched words, validation issues that
touch the field, and agreement between the first extraction and the repair pass.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from rapidfuzz import fuzz

from docextract.schema import (
    HEADER_FIELDS,
    REQUIRED_FIELDS,
    Box,
    Document,
    Issue,
    LLMExtraction,
)

from .normalize import alnum, dates_in, norm_str, parse_money
from .state import Word

CAP_ISSUE = 0.5
CAP_DISAGREE = 0.6
CAP_AMBIGUOUS_DATE = 0.75  # numeric date read against the usual order for the currency
CAP_AMBIGUOUS_SOFT = 0.9  # ambiguous but read the usual way
CAP_GLUED = 0.8  # OCR glued words together (e.g. 'MarcheVerdeSARL')

HINTS = {
    "total": ["total", "amount due", "gesamt", "summe", "brutto", "balance", "importe", "betrag"],
    "subtotal": ["subtotal", "sub-total", "sub total", "net", "zwischensumme", "neto"],
    "tax": ["tax", "vat", "gst", "mwst", "tva", "iva", "qqs", "ust", "consumption"],
    "due_date": ["due", "payable", "zahlbar", "echeance", "vencimiento", "pay"],
    "issue_date": ["date", "issued", "datum", "fecha", "issue"],
}
ABSENT_KEYWORDS = {
    "vendor_tax_id": ["tax id", "vat no", "ein", "tin", "inn", "nif", "uid", "t-number",
                      "gst/hst", "n\u00b0 tva", "ust-idnr", "t number", "tax no", "reg no"],
    "invoice_number": ["invoice #", "invoice no", "inv.", "ref", "document no", "bill no",
                       "receipt #", "receipt no", "rechnungs", "facture", "factura", "beleg",
                       "invoice number"],
    "bill_to_name": ["bill to", "billed to", "for:", "customer", "to:", "sold to", "client"],
}  # fmt: skip
CURRENCY_SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥"}


_NUM_WORD = re.compile(r"[\(\-]?\d[\d.,]*\)?")
_MULT = re.compile(r"(\d[\d.,]*)[x\u00d7@](\d[\d.,]*)")


def word_numbers(text: str) -> list[Decimal]:
    """Numbers a word can stand for: '$1,234.50' -> [1234.50]; '4x22.15' -> [4, 22.15]."""
    m = _MULT.fullmatch(text)
    if m:
        out = [parse_money(m[1]), parse_money(m[2])]
        return [v for v in out if v is not None]
    t = re.sub(r"[$\u20ac\u00a3\u00a5]|[A-Za-z]{3}$|^[A-Za-z]{3}", "", text.strip())
    if _NUM_WORD.fullmatch(t):
        v = parse_money(t)
        return [v] if v is not None else []
    return []


@dataclass
class Match:
    loc: float = 0.0
    idxs: tuple[int, ...] = ()
    ambiguous: bool = False
    readings: tuple[date, ...] = ()


class Doc:
    """Indexed view over the words of a document."""

    def __init__(self, words: list[Word]):
        self.words = words
        self.wn = [alnum(w["text"]) for w in words]
        self.money = [word_numbers(w["text"]) for w in words]
        lines: dict[int, list[int]] = {}
        for i, w in enumerate(words):
            lines.setdefault(w["line"], []).append(i)
        self.lines = lines
        self.line_text = {
            ln: " ".join(words[i]["text"].lower() for i in idx) for ln, idx in lines.items()
        }

    def line_of(self, idx: int) -> int:
        return self.words[idx]["line"]

    # ---- strings ---------------------------------------------------------------------------
    def find_str(
        self, target: str, near: int | None = None, lines: set[int] | None = None
    ) -> Match:
        tgt = alnum(target)
        if not tgt:
            return Match()
        best: tuple[float, int, int] = (0.0, 0, 0)  # (score, -span length, -line distance)
        best_span = (0, -1)
        n = len(self.wn)
        for i in range(n):
            if lines is not None and self.line_of(i) not in lines:
                continue
            acc = ""
            d = abs(self.line_of(i) - near) if near is not None else 0
            for j in range(i, min(n, i + 14)):
                acc += self.wn[j]
                contains = len(tgt) >= 3 and tgt in acc and len(acc) <= 2 * len(tgt) + 14
                if not contains:
                    if len(acc) < 0.6 * len(tgt):
                        continue
                    if len(acc) > 1.4 * len(tgt) + 2:
                        break
                sc = 1.0 if contains else fuzz.ratio(acc, tgt) / 100
                key = (round(sc, 4), -(j - i), -d)
                if key > best:
                    best, best_span = key, (i, j)
                if contains:
                    break
        best_sc = best[0]
        if best_span[1] < 0 or best_sc < 0.7:
            return Match()
        loc = min(1.0, best_sc / 0.93) ** 2
        return Match(loc, tuple(range(best_span[0], best_span[1] + 1)))

    def snippet_ok(self, source: str | None, value_check: bool, near: int | None = None) -> bool:
        if not source or not value_check:
            return False
        return self.find_str(source, near).loc >= 0.8

    # ---- numbers -----------------------------------------------------------------------------
    def find_num(self, value: Decimal, near: int | None = None, field: str | None = None) -> Match:
        cands = [i for i, ms in enumerate(self.money) if any(abs(m) == abs(value) for m in ms)]
        if not cands:
            return Match()
        if field in HINTS:
            hinted = [i for i in cands if self._hinted(field, self.line_of(i))]
            if hinted:
                cands = hinted
        if near is not None:
            cands.sort(key=lambda i: (abs(self.line_of(i) - near), i))
            pick = cands[0]
        elif field == "total":
            pick = cands[-1]
        else:
            pick = cands[0]
        return Match(1.0, (pick,))

    def best_item_line(self, desc: str, vals: dict[str, Decimal], used: set[int]) -> int | None:
        """The text line of a line-item row: most of its numbers present, then description."""
        d = alnum(desc)
        best: tuple[float, int] | None = None
        for ln, idx in self.lines.items():
            nums = [m for k in idx for m in self.money[k]]
            hits = sum(1 for v in vals.values() if any(abs(m) == abs(v) for m in nums))
            if not any(abs(m) == abs(vals["amount"]) for m in nums):
                continue
            nxt = self.lines.get(ln + 1, [])
            text = "".join(self.wn[k] for k in idx + nxt[:6])
            sim = fuzz.partial_ratio(d, text) / 100 if d else 0.0
            score = hits + sim - (0.5 if ln in used else 0.0)
            if best is None or score > best[0]:
                best = (score, ln)
        return best[1] if best else None

    def _hinted(self, field: str, line: int) -> bool:
        t = self.line_text.get(line, "")
        if field == "total":
            return any(h in t for h in HINTS["total"]) and not re.search(r"sub|net", t)
        if field == "issue_date":
            return any(h in t for h in HINTS["issue_date"]) and "due" not in t
        return any(h in t for h in HINTS[field])

    # ---- dates -------------------------------------------------------------------------------
    def find_date(self, value: date, near: int | None = None, field: str | None = None) -> Match:
        hits: list[tuple[int, tuple[int, ...], tuple[date, ...]]] = []
        n = len(self.words)
        for i in range(n):
            line = self.line_of(i)
            for length in (1, 2, 3):
                j = i + length - 1
                if j >= n or self.line_of(j) != line:
                    break
                txt = " ".join(self.words[k]["text"] for k in range(i, j + 1))
                found = [c for c in dates_in(txt) if value in c]
                if found:
                    hits.append((i, tuple(range(i, j + 1)), tuple(found[0])))
                    break
        if not hits:
            return Match()
        if field in HINTS:
            hinted = [h for h in hits if self._hinted(field, self.line_of(h[0]))]
            if hinted:
                hits = hinted
        if near is not None:
            hits.sort(key=lambda h: (abs(self.line_of(h[0]) - near), h[0]))
        _, idxs, readings = hits[0]
        return Match(1.0, idxs, len(readings) > 1, readings)

    def find_currency(self, cur: str) -> Match:
        for i, w in enumerate(self.words):
            if re.sub(r"[^A-Za-z]", "", w["text"]).upper() == cur:
                return Match(1.0, (i,))
        sym = CURRENCY_SYMBOLS.get(cur)
        if sym:
            for i, w in enumerate(self.words):
                if sym in w["text"]:
                    return Match(0.95 if cur == "USD" else 1.0, (i,))
        return Match(0.0)

    def ocr_of(self, idxs: tuple[int, ...]) -> float:
        if not idxs:
            return 0.0
        return sum(self.words[i]["conf"] for i in idxs) / len(idxs)

    def boxes(self, idxs: tuple[int, ...]) -> list[Box]:
        by_page: dict[int, list[tuple[float, float, float, float]]] = {}
        for i in idxs:
            w = self.words[i]
            by_page.setdefault(w["page"], []).append(w["bbox"])
        return [
            Box(
                page=p,
                x0=min(b[0] for b in bs),
                y0=min(b[1] for b in bs),
                x1=max(b[2] for b in bs),
                y1=max(b[3] for b in bs),
            )
            for p, bs in sorted(by_page.items())
        ]


def _ocr_scaled(ocr: float) -> float:
    return max(0.0, min(1.0, (ocr - 0.80) / 0.17))


def _score(loc: float, snip_ok: bool, ocr: float) -> float:
    return loc * (0.55 + 0.10 * (1 if snip_ok else 0) + 0.35 * _ocr_scaled(ocr))


def _glued(s: str) -> bool:
    """A long name with no spaces and several lower->UPPER transitions: OCR ate the spaces."""
    return " " not in s.strip() and len(re.findall(r"[a-z][A-Z]", s)) >= 2


def _norm_value(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return str(v.normalize())
    return norm_str(str(v))


def _resolve_date_pair(
    doc: Document, ambiguous: dict[str, tuple[date, ...]], conf: dict[str, float]
) -> None:
    """If issue and due date are both ambiguous, the pair whose gap is plausible settles it."""
    if not (doc.issue_date and doc.due_date) or set(ambiguous) != {"issue_date", "due_date"}:
        return
    gap = (doc.due_date - doc.issue_date).days
    alts = [(a, b) for a in ambiguous["issue_date"] for b in ambiguous["due_date"]]
    other = [(b - a).days for a, b in alts if (a, b) != (doc.issue_date, doc.due_date)]
    plausible = 0 <= gap <= 120
    if plausible and not any(0 <= g <= 120 for g in other):
        for f in ("issue_date", "due_date"):
            conf[f] = max(conf[f], min(0.97, conf[f] / CAP_AMBIGUOUS_SOFT * 0.97))


def compute_confidence(
    doc: Document,
    raw: LLMExtraction,
    words: list[Word],
    issues: list[Issue],
    first_doc: Document | None = None,
) -> tuple[dict[str, float], dict[str, list[Box]], dict[str, str]]:
    dv = Doc(words)
    full_text = " ".join(w["text"].lower() for w in words)
    full_text_raw = " ".join(w["text"] for w in words)
    issue_fields = {f for iss in issues for f in iss.fields}
    conf: dict[str, float] = {}
    boxes: dict[str, list[Box]] = {}
    sources: dict[str, str] = {}
    ambiguous: dict[str, tuple[date, ...]] = {}

    for f in HEADER_FIELDS:
        if f == "doc_type":
            continue
        value = getattr(doc, f)
        field_raw = getattr(raw, f)
        src = field_raw.source
        if value is None or value == "":
            if f in REQUIRED_FIELDS:
                conf[f] = 0.0
            elif f == "due_date":
                n_dates = len({d for c in dates_in(full_text_raw) for d in c})
                conf[f] = 0.4 if n_dates > 2 else 0.92
            else:
                kws = ABSENT_KEYWORDS.get(f, [])
                found = any(
                    re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", full_text) for k in kws
                )
                conf[f] = 0.4 if found else 0.92
            continue
        if src:
            sources[f] = src
        near: int | None = None
        src_match = dv.find_str(src) if src else Match()
        if src_match.idxs and src_match.loc >= 0.8:
            near = dv.line_of(src_match.idxs[0])
        m: Match
        has_value: bool
        if f in ("subtotal", "tax", "total"):
            assert isinstance(value, Decimal)
            m = dv.find_num(value, near, f)
            has_value = bool(src) and any(
                (p := parse_money(t)) is not None and abs(p) == abs(value) for t in src.split()
            )
        elif f in ("issue_date", "due_date"):
            assert isinstance(value, date)
            m = dv.find_date(value, near, f)
            has_value = bool(src) and any(value in c for c in dates_in(src))
        elif f == "currency":
            m = dv.find_currency(str(value))
            has_value = bool(src)
        else:
            m = dv.find_str(str(value), near)
            has_value = bool(src) and fuzz.partial_ratio(alnum(str(value)), alnum(src)) >= 85
        snip_ok = src_match.loc >= 0.8 and has_value
        c = _score(m.loc, snip_ok, dv.ocr_of(m.idxs) if m.idxs else 0.0)
        if m.idxs:
            boxes[f] = dv.boxes(m.idxs)
        if f in issue_fields:
            c = min(c, CAP_ISSUE)
        if m.ambiguous:
            dayfirst = bool(m.readings) and m.readings[0] == value
            usual = dayfirst == (doc.currency != "USD")
            c = min(c, CAP_AMBIGUOUS_SOFT if usual else CAP_AMBIGUOUS_DATE)
            ambiguous[f] = m.readings
        if f == "vendor_name" and _glued(str(value)):
            c = min(c, CAP_GLUED)
        if first_doc is not None and _norm_value(getattr(first_doc, f)) != _norm_value(value):
            c = min(c, CAP_DISAGREE)
        conf[f] = round(c, 4)

    _resolve_date_pair(doc, ambiguous, conf)

    first_items = first_doc.line_items if first_doc else None
    used: set[int] = set()
    for i, it in enumerate(doc.line_items):
        raw_it = raw.line_items[i] if i < len(raw.line_items) else None
        if raw_it and raw_it.source:
            sources[f"line_items.{i}"] = raw_it.source
        vals = {"quantity": it.quantity, "unit_price": it.unit_price, "amount": it.amount}
        line = dv.best_item_line(it.description, vals, used)
        parts: dict[str, Match] = {}
        if line is not None:
            used.add(line)
            span = {line, line + 1} if (line + 1) in dv.lines else {line}
            parts["description"] = dv.find_str(it.description, line, span)
            for fname, val in vals.items():
                m = dv.find_num(val, line)
                if m.idxs and abs(dv.line_of(m.idxs[0]) - line) > 1:
                    m = Match(0.5, m.idxs)
                parts[fname] = m
        else:
            parts["description"] = dv.find_str(it.description)
            for fname, val in vals.items():
                m = dv.find_num(val)
                parts[fname] = Match(0.5, m.idxs) if m.idxs else Match()
        for fname, m in parts.items():
            key = f"line_items.{i}.{fname}"
            c = _score(m.loc, True, dv.ocr_of(m.idxs) if m.idxs else 0.0)
            if key in issue_fields:
                c = min(c, CAP_ISSUE)
            if first_items is not None and (
                i >= len(first_items)
                or _norm_value(getattr(first_items[i], fname)) != _norm_value(getattr(it, fname))
            ):
                c = min(c, CAP_DISAGREE)
            conf[key] = round(c, 4)
            if m.idxs:
                boxes[key] = dv.boxes(m.idxs)
    return conf, boxes, sources
