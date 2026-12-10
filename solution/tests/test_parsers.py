"""Unit tests for parsers and normalization rules."""
from __future__ import annotations

from datetime import timedelta, timezone

from solution.parsers import (
    normalize_header,
    parse_date,
    parse_decimal,
    parse_enum,
    parse_phone,
    parse_timestamp_ist,
)


def test_normalize_header():
    assert normalize_header("  Mobile_No  ") == "mobile no"
    assert normalize_header("Customer___Name") == "customer name"
    assert normalize_header("POLICY   NO") == "policy no"


def test_parse_phone_valid_formats():
    expected = "+919876543210"
    assert parse_phone("9876543210") == expected
    assert parse_phone("+91 98765 43210") == expected
    assert parse_phone("09876543210") == expected
    assert parse_phone("91-98765-43210") == expected
    assert parse_phone("(+91) 9876543210") == expected
    assert parse_phone("+919876543210") == expected
    assert parse_phone("6000000000") == "+916000000000"


def test_parse_phone_invalid():
    assert parse_phone("5876543210") is None  # bad starting digit
    assert parse_phone("987654321") is None   # 9 digits
    assert parse_phone("022-2345-6789") is None  # landline
    assert parse_phone("+1 415 555 0134") is None
    assert parse_phone("N/A") is None
    assert parse_phone("") is None


def test_parse_date_formats_and_invalid():
    assert parse_date("2026-12-01") == "2026-12-01"
    assert parse_date("01/12/2026") == "2026-12-01"  # day-first
    assert parse_date("01-12-2026") == "2026-12-01"
    assert parse_date("01-Dec-2026") == "2026-12-01"
    assert parse_date("01-dec-2026") == "2026-12-01"
    assert parse_date("31-Feb-2026") is None
    assert parse_date("31/02/2026") is None
    assert parse_date("2026-13-01") is None
    assert parse_date("soon") is None


def test_parse_decimal_currency():
    assert parse_decimal("12500") == "12500.00"
    assert parse_decimal("12500.5") == "12500.50"
    assert parse_decimal("₹12,500") == "12500.00"
    assert parse_decimal("Rs. 12,500.345") == "12500.35"
    assert parse_decimal("rs 4000") == "4000.00"
    assert parse_decimal("INR 1,234.1") == "1234.10"
    assert parse_decimal("0") == "0.00"
    assert parse_decimal("-0") == "0.00"
    assert parse_decimal("-10") is None
    assert parse_decimal("N/A") is None


def test_parse_enum():
    vals = ("en", "hi", "ta")
    assert parse_enum("  HI ", vals) == "hi"
    assert parse_enum("English", vals) is None


def test_parse_timestamp_ist():
    ist = timezone(timedelta(hours=5, minutes=30))
    dt_utc = parse_timestamp_ist("2026-10-05T13:20:21Z")
    assert dt_utc is not None
    assert dt_utc.utcoffset() == timedelta(hours=5, minutes=30)
    assert dt_utc.hour == 18 and dt_utc.minute == 50

    dt_naive = parse_timestamp_ist("2026-10-03 10:01:00")
    assert dt_naive is not None
    assert dt_naive.tzinfo == ist
    assert dt_naive.hour == 10 and dt_naive.minute == 1

