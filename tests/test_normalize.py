from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from docextract.pipeline.normalize import dates_in, parse_date, parse_iso, parse_money


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("$1,234.56", "1234.56"),
        ("1.234,56 €", "1234.56"),
        ("1 234,50", "1234.50"),
        ("UZS 1,250,000", "1250000"),
        ("¥12,500", "12500"),
        ("(10.00)", "-10.00"),
        ("-5", "-5"),
        ("10,5", "10.5"),
        ("1.234.567", "1234567"),
        ("131.07", "131.07"),
    ],
)
def test_parse_money(raw: str, want: str) -> None:
    assert parse_money(raw) == Decimal(want)


def test_parse_money_garbage() -> None:
    assert parse_money("n/a") is None
    assert parse_money("") is None
    assert parse_money(None) is None


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("2026-03-04", date(2026, 3, 4)),
        ("04/03/2026", date(2026, 3, 4)),
        ("25/12/2025", date(2025, 12, 25)),
        ("4 March 2026", date(2026, 3, 4)),
        ("Mar 4, 2026", date(2026, 3, 4)),
        ("Jun 8,2026", date(2026, 6, 8)),
    ],
)
def test_parse_date(raw: str, want: date) -> None:
    assert parse_date(raw) == want


def test_ambiguous_dates_have_two_readings() -> None:
    (cands,) = dates_in("Date: 04/03/2026")
    assert set(cands) == {date(2026, 3, 4), date(2026, 4, 3)}
    assert dates_in("Date:Aug24,2025") == [[date(2025, 8, 24)]]


def test_parse_iso() -> None:
    assert parse_iso("2026-01-31") == date(2026, 1, 31)
    assert parse_iso("nope") is None
