"""Unit tests for the browser-free parts of the bot.

Run with:  .venv/bin/python -m pytest tests/ -q
(or without pytest: python tests/test_core.py)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import date, datetime

from src.config import _add_months, normalize_consulate, parse_date_bound
from src.scheduler import next_check_time, upcoming_checks
from src.ustraveldocs import parse_any_date


def check(cond: bool, label: str) -> None:
    assert cond, label
    print(f"  ok — {label}")


def test_next_check_time():
    mins = [26, 30]
    # Just before :26
    assert next_check_time(datetime(2026, 12, 6, 10, 25, 59), mins) == datetime(2026, 12, 6, 10, 26)
    print("  ok — before :26")
    # Between :26 and :30
    assert next_check_time(datetime(2026, 12, 6, 10, 27, 0), mins) == datetime(2026, 12, 6, 10, 30)
    print("  ok — between :26 and :30")
    # Exactly on :30 -> exactly that moment (second==0)
    assert next_check_time(datetime(2026, 12, 6, 10, 30, 0), mins) == datetime(2026, 12, 6, 10, 30)
    print("  ok — exactly on :30")
    # After :30 -> next hour's :26
    assert next_check_time(datetime(2026, 12, 6, 10, 30, 1), mins) == datetime(2026, 12, 6, 11, 26)
    print("  ok — after :30 rolls to next hour")
    # Top of the hour
    assert next_check_time(datetime(2026, 12, 6, 10, 0, 0), mins) == datetime(2026, 12, 6, 10, 26)
    print("  ok — top of hour")
    # Hour rollover at midnight
    assert next_check_time(datetime(2026, 12, 6, 23, 59, 0), mins) == datetime(2026, 12, 7, 0, 26)
    print("  ok — midnight rollover")


def test_upcoming_checks():
    checks = upcoming_checks(datetime(2026, 12, 6, 10, 31, 0), [26, 30], count=4)
    assert checks == [
        datetime(2026, 12, 6, 11, 26),
        datetime(2026, 12, 6, 11, 30),
        datetime(2026, 12, 6, 12, 26),
        datetime(2026, 12, 6, 12, 30),
    ]
    print("  ok — upcoming_checks sequence")


def test_consulate_normalization():
    assert normalize_consulate("delhi") == "New Delhi"
    assert normalize_consulate("Bombay") == "Mumbai"
    assert normalize_consulate("Madras") == "Chennai"
    assert normalize_consulate("Calcutta") == "Kolkata"
    try:
        normalize_consulate("Pune")
        assert False, "Pune should not be a valid consulate"
    except ValueError:
        pass
    print("  ok — consulate aliases and validation")


def test_date_bounds():
    assert parse_date_bound("any", name="earliest") is None
    assert parse_date_bound("2026-02-01", name="earliest") == date(2026, 2, 1)
    try:
        parse_date_bound("01-02-2026", name="earliest")
        assert False, "bad format should raise"
    except ValueError:
        pass
    print("  ok — date range parsing")


def test_relative_date_bounds():
    today = date(2026, 12, 6)
    assert parse_date_bound("+90d", name="latest", today=today) == date(2027, 3, 6)
    assert parse_date_bound("+6m", name="latest", today=today) == date(2027, 6, 6)
    assert parse_date_bound("+1y", name="latest", today=today) == date(2027, 12, 6)
    # Month-end clamping
    assert _add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert _add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)  # leap year
    assert _add_months(date(2026, 12, 15), 2) == date(2027, 2, 15)
    try:
        parse_date_bound("+6x", name="latest", today=today)
        assert False, "bad unit should raise"
    except ValueError:
        pass
    print("  ok — relative date bounds (+90d/+6m/+1y, month clamping)")


def test_parse_any_date():
    assert parse_any_date("Appointment on 15-Mar-2026 at New Delhi") == date(2026, 3, 15)
    assert parse_any_date("consular: March 15, 2026") == date(2026, 3, 15)
    assert parse_any_date("2026-03-15") == date(2026, 3, 15)
    assert parse_any_date("no date here") is None
    print("  ok — free-text date extraction")


if __name__ == "__main__":
    test_next_check_time()
    test_upcoming_checks()
    test_consulate_normalization()
    test_date_bounds()
    test_relative_date_bounds()
    test_parse_any_date()
    print("\nAll tests passed.")
