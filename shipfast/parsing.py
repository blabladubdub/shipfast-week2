"""T1–T3: parsing helpers. Rules: TASKS.md and DATASET.md."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
import re

TASHKENT = dt.timezone(dt.timedelta(hours=5))

_ISO_RE = r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?"


def _group(text, sep):
    groups = text.split(sep)
    if not 1 <= len(groups[0]) <= 3:
        raise ValueError(f"invalid thousands grouping: {text!r}")
    if any(len(g) != 3 for g in groups[1:]):
        raise ValueError(f"invalid thousands grouping: {text!r}")
    return "".join(groups)


def parse_amount(value) -> Decimal | None:
    """T1. A money string (or int/Decimal) -> Decimal with exactly 2 decimals, None if empty, ValueError if invalid."""
    if value is None:
        return None
    if isinstance(value, (int, Decimal)):
        d = Decimal(value)
        if d != d.quantize(Decimal("0.01")):
            raise ValueError(f"invalid amount: {value!r}")
        return d.quantize(Decimal("0.01"))
    if not isinstance(value, str):
        value = str(value)
    if value.strip().lower() in {"", "-", "n/a", "na", "null", "none"}:
        return None

    s = re.sub(r"\s", "", value).replace("$", "")
    s = re.sub(r"so'm|som|uzs|usd|kzt", "", s, flags=re.IGNORECASE)

    neg = s.startswith("-")
    if neg:
        s = s[1:]
    if not re.fullmatch(r"\d[\d.,]*\d|\d", s):
        raise ValueError(f"invalid amount: {value!r}")

    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        thou = "," if dec == "." else "."
        if s.count(dec) != 1:
            raise ValueError(f"invalid amount: {value!r}")
        int_part, frac = s.split(dec)
        if len(frac) not in (1, 2):
            raise ValueError(f"invalid amount: {value!r}")
        int_part = _group(int_part, thou)
    elif "." in s or "," in s:
        sep = "." if "." in s else ","
        parts = s.split(sep)
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            int_part, frac = parts
        elif len(parts) > 2 or len(parts[1]) == 3:
            int_part = _group(s, sep)
            frac = ""
        else:
            raise ValueError(f"invalid amount: {value!r}")
    else:
        int_part = s
        frac = ""

    d = Decimal(int_part + "." + (frac or "0")).quantize(Decimal("0.01"))
    return -d if neg else d


def parse_datetime(value) -> dt.datetime | None:
    """T2. Any supported timestamp -> NAIVE datetime in Tashkent local time (UTC+5). None if empty."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            return value.astimezone(TASHKENT).replace(tzinfo=None)
        return value
    if isinstance(value, bool):
        raise ValueError(f"unsupported timestamp: {value!r}")
    if isinstance(value, float) and value.is_integer():
        value = int(value)

    s = str(value).strip()
    if not s:
        return None

    # epoch seconds: 9-11 digits only
    if re.fullmatch(r"\d{9,11}", s):
        return dt.datetime.fromtimestamp(int(s), TASHKENT).replace(tzinfo=None)

    # ISO 8601 with time (with or without timezone)
    if re.fullmatch(_ISO_RE, s):
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is not None:
            d = d.astimezone(TASHKENT).replace(tzinfo=None)
        return d

    # DD.MM.YYYY [HH:MM[:SS]]
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            pass

    # MM/DD/YYYY [HH:MM[:SS]]
    for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            pass

    raise ValueError(f"unsupported timestamp: {value!r}")


def parse_date(value) -> dt.date | None:
    """T2. YYYY-MM-DD, DD.MM.YYYY or MM/DD/YYYY -> date. None if empty."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    s = str(value).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"unsupported date: {value!r}")


def parse_weight(value) -> float | None:
    """T3. '1.5', '1,5', '2.25 kg', '1500g' -> kilograms rounded to 3 decimals. None if empty."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    m = re.fullmatch(r"(-?\d+(?:[.,]\d+)?)\s*(kg|g)?", s, re.IGNORECASE)
    if not m:
        raise ValueError("invalid weight")
    num = float(m.group(1).replace(",", "."))
    if m.group(2) and m.group(2).lower() == "g":
        num = num / 1000
    return round(num, 3)


def normalize_phone(value) -> str | None:
    """T3. Any Uzbek phone spelling -> '+998XXXXXXXXX', or None if it isn't a valid Uzbek number."""
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    if len(digits) == 12 and digits.startswith("998"):
        return "+" + digits
    if len(digits) == 9:
        return "+998" + digits
    if len(digits) == 10 and digits.startswith("8"):
        return "+998" + digits[1:]
    return None