"""Parsing and normalisation helpers shared by the pipeline and the evals."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

_NUM_CHARS = re.compile(r"[^0-9.,()\-]")


def parse_money(s: str | None) -> Decimal | None:
    """Parse '$1,234.56', '1.234,56 EUR', '12 500', '(10.00)', '-5' into a Decimal."""
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")") or t.lstrip("^+ ").startswith("-")
    t = _NUM_CHARS.sub("", t.replace(" ", " ").replace(" ", "").replace("−", "-"))
    t = t.replace("(", "").replace(")", "").replace("-", "")
    if not t or not re.search(r"\d", t):
        return None
    has_dot, has_comma = "." in t, "," in t
    if has_dot and has_comma:
        dec = "." if t.rfind(".") > t.rfind(",") else ","
        thou = "," if dec == "." else "."
        t = t.replace(thou, "").replace(dec, ".")
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        parts = t.split(sep)
        if len(parts) > 2:
            t = t.replace(sep, "")  # 1.234.567 -> thousands
        elif len(parts[1]) == 3 and 1 <= len(parts[0]) <= 3 and parts[0] != "0":
            t = parts[0] + parts[1]  # 1,234 / 1.234 -> thousands
        else:
            t = parts[0] + "." + parts[1]
    try:
        v = Decimal(t)
    except InvalidOperation:
        return None
    return -v if neg else v


_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}  # fmt: skip


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def date_candidates(s: str) -> list[date]:
    """All plausible readings of a date string (several when day/month order is ambiguous)."""
    t = s.strip().strip(".,").lower()
    out: list[date] = []
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t)
    if m:
        d = _mk(int(m[1]), int(m[2]), int(m[3]))
        return [d] if d else []
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", t)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        for day, mon in ((a, b), (b, a)):
            d = _mk(y, mon, day)
            if d and d not in out:
                out.append(d)
        return out
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s*([a-z]+)\.?,?\s*(\d{4})", t)
    if m and m[2] in _MONTHS:
        d = _mk(int(m[3]), _MONTHS[m[2]], int(m[1]))
        return [d] if d else []
    m = re.fullmatch(r"([a-z]+)\.?\s*(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})", t)
    if m and m[1] in _MONTHS:
        d = _mk(int(m[3]), _MONTHS[m[1]], int(m[2]))
        return [d] if d else []
    return out


def parse_date(s: str | None) -> date | None:
    """First reading of a date string; day-first for ambiguous numeric dates."""
    if not s:
        return None
    c = date_candidates(str(s))
    return c[0] if c else None


def parse_iso(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(str(s).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return parse_date(s)


def norm_str(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").casefold()).strip()


def alnum(s: str | None) -> str:
    return re.sub(r"[^0-9a-z]", "", (s or "").casefold())


_CODES = (
    "AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN "
    "BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD CAD CDF CHF "
    "CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB "
    "EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG "
    "HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF "
    "KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA "
    "MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO "
    "NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD "
    "RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN "
    "SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD "
    "UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW"
)
ISO_4217 = set(_CODES.split())


_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE_RES = [
    re.compile(r"(?<!\d)\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)"),
    re.compile(r"(?<!\d)\d{1,2}[-/.]\d{1,2}[-/.]\d{4}(?!\d)"),
    re.compile(rf"(?<!\d)\d{{1,2}}(?:st|nd|rd|th)?\s*(?:{_MON})\.?,?\s*\d{{4}}(?!\d)", re.I),
    re.compile(rf"(?:{_MON})\.?\s*\d{{1,2}}(?:st|nd|rd|th)?,?\s*\d{{4}}(?!\d)", re.I),
]


def dates_in(text: str) -> list[list[date]]:
    """Every date written inside `text` (labels or glued words allowed), each as the list of its
    readings (more than one when day/month order is ambiguous)."""
    out: list[list[date]] = []
    for rx in _DATE_RES:
        for m in rx.finditer(text):
            c = date_candidates(m.group(0))
            if c:
                out.append(c)
    return out
