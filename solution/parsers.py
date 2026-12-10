"""Pure parsing and normalization functions for leads and events."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

IST = timezone(timedelta(hours=5, minutes=30))

_HEADER_SEP_RE = re.compile(r"[_\s]+")
_NON_DIGIT_RE = re.compile(r"\D")
_CURRENCY_PREFIX_RE = re.compile(r"^(?:₹|rs\.?|inr)\s*", re.IGNORECASE)

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y")
_DD_MON_YYYY_RE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$")
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def normalize_header(header: str) -> str:
    """Lower-case, trim, and collapse runs of '_' or whitespace to a single space."""
    return _HEADER_SEP_RE.sub(" ", header.strip().lower()).strip()


def parse_phone(raw: str) -> str | None:
    """Normalize an Indian mobile number to +91XXXXXXXXXX, or return None if invalid."""
    digits = _NON_DIGIT_RE.sub("", raw)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in ("6", "7", "8", "9"):
        return f"+91{digits}"
    return None


def parse_date(raw: str) -> str | None:
    """Parse YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY, or DD-Mon-YYYY (day-first) to YYYY-MM-DD."""
    s = raw.strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    m = _DD_MON_YYYY_RE.match(s)
    if m:
        day, mon_str, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        month = _MONTHS.get(mon_str)
        if month is not None:
            try:
                return datetime(year, month, day).strftime("%Y-%m-%d")
            except ValueError:
                return None
    return None


def parse_decimal(raw: str) -> str | None:
    """Parse non-negative currency/decimal values, stripping prefix and commas, rounded to 2dp."""
    s = raw.strip()
    if not s:
        return None
    s = _CURRENCY_PREFIX_RE.sub("", s).strip()
    s = s.replace(",", "")
    if not s:
        return None
    try:
        val = Decimal(s)
    except InvalidOperation:
        return None
    if not val.is_finite() or val < 0:
        return None
    if val == 0:
        return "0.00"
    rounded = val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{rounded:.2f}"


def parse_enum(raw: str, allowed_values: tuple[str, ...]) -> str | None:
    """Case-insensitive enum match, returning lower-cased value or None."""
    s = raw.strip().lower()
    if s in allowed_values:
        return s
    return None


def parse_timestamp_ist(raw: str) -> datetime | None:
    """Parse UTC (...Z), offset (...+05:30), or naive (assumed IST) timestamp into IST datetime."""
    s = raw.strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            dt = datetime.fromisoformat(s[:-1]).replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=IST)
        return dt.astimezone(IST)
    except ValueError:
        return None

