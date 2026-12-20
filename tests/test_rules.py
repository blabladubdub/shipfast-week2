"""Tests written from the rules in DATASET.md / TASKS.md for T1–T3, T5 and T8.  Run:  pytest -q"""
import datetime as dt
import json
from decimal import Decimal

import pandas as pd
import pytest

from shipfast.parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight

# ---------------- T1 parse_amount ----------------
@pytest.mark.parametrize("raw, expected", [
    ("125 000", "125000.00"), ("1,250.50", "1250.50"), ("1.250,50", "1250.50"), ("$12.50", "12.50"),
    ("98 000 so'm", "98000.00"), ("12,50", "12.50"), ("12,5", "12.50"), ("125,000", "125000.00"),
    ("1.250.000", "1250000.00"), ("1\u00a0250\u202f000", "1250000.00"), ("-12.50", "-12.50"),
    ("500 UZS", "500.00"), ("7 kzt", "7.00"), ("1,234,567.89", "1234567.89"), ("12.345", "12345.00"),
])
def test_amount_ok(raw, expected):
    assert parse_amount(raw) == Decimal(expected)
    assert parse_amount(raw).as_tuple().exponent == -2          # exactly 2 decimals


@pytest.mark.parametrize("raw", [None, "", "   ", "-", "n/a", "NA", "null", "None"])
def test_amount_empty(raw):
    assert parse_amount(raw) is None


@pytest.mark.parametrize("raw", ["1,250.505", "1,2345", "12,34,567", "1.25.000", "abc", "12.5.0,1", "1,0000"])
def test_amount_invalid(raw):
    with pytest.raises(ValueError):
        parse_amount(raw)


def test_amount_non_strings():
    assert parse_amount(125) == Decimal("125.00")
    assert parse_amount(Decimal("12.5")) == Decimal("12.50")


# ---------------- T2 parse_datetime / parse_date ----------------
@pytest.mark.parametrize("raw, expected", [
    ("2026-11-03 14:22:05", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("2026-11-03T14:22", dt.datetime(2026, 11, 3, 14, 22)),
    ("03.11.2026 14:22", dt.datetime(2026, 11, 3, 14, 22)),
    ("11/03/2026 14:22:05", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("2026-11-03T09:22:05Z", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("2026-11-03T12:22:05+03:00", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("2026-11-03T14:22:05+05:00", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("1795879181", dt.datetime(2026, 11, 28, 20, 19, 41)),      # epoch seconds, UTC -> +5
    ("  03.11.2026 14:22  ", dt.datetime(2026, 11, 3, 14, 22)),
])
def test_datetime_ok(raw, expected):
    got = parse_datetime(raw)
    assert got == expected and got.tzinfo is None


@pytest.mark.parametrize("raw", ["31.11.2026 10:00", "2026-11-03", "yesterday", "13/40/2026 10:00", "12345"])
def test_datetime_invalid(raw):
    with pytest.raises(ValueError):
        parse_datetime(raw)


def test_datetime_empty():
    assert parse_datetime(None) is None and parse_datetime("  ") is None


def test_date():
    assert parse_date("2026-11-05") == dt.date(2026, 11, 5)
    assert parse_date("05.11.2026") == dt.date(2026, 11, 5)
    assert parse_date("11/05/2026") == dt.date(2026, 11, 5)
    assert parse_date("") is None
    for bad in ("soon", "2026-02-30", "5.11.2026 10:00"):
        with pytest.raises(ValueError):
            parse_date(bad)


# ---------------- T3 weight / phone ----------------
@pytest.mark.parametrize("raw, expected", [
    ("1.5", 1.5), ("1,5", 1.5), ("2.25 kg", 2.25), ("1500g", 1.5), ("0.7KG", 0.7), ("1234 g", 1.234),
    ("3", 3.0), ("1.23456", 1.235),
])
def test_weight(raw, expected):
    assert parse_weight(raw) == expected


def test_weight_empty_and_invalid():
    assert parse_weight("") is None
    with pytest.raises(ValueError):
        parse_weight("heavy")


@pytest.mark.parametrize("raw, expected", [
    ("+998 90 123 45 67", "+998901234567"), ("90-123-45-67", "+998901234567"),
    ("8 90 123-45-67", "+998901234567"), ("998904086339", "+998904086339"), ("(93) 883 1834", "+998938831834"),
    ("n/a", None), ("12345", None), ("+7 701 123 45 67", None),
])
def test_phone(raw, expected):
    assert normalize_phone(raw) == expected


# ---------------- T5 read_events ----------------
def test_read_events(tmp_path):
    from shipfast.events import read_events
    ok = lambda i, ts, s="SF-1", t="delivered": json.dumps({"event_id": i, "shipment_id": s, "type": t, "ts": ts})
    (tmp_path / "2026-11-02.jsonl").write_text("\n".join([
        ok("E2", "2026-11-02T10:00:00+05:00"),
        ok("E1", "2026-11-02T10:00:00+03:00"),         # duplicate of the E1 in the earlier file
    ]) + "\n")
    (tmp_path / "2026-11-01.jsonl").write_text("\n".join([
        ok("E1", "2026-11-01T05:00:00Z"),
        "",                                             # blank: not counted
        '{"event_id": "E3", "shipment_id": "SF-1", "ty',  # truncated
        "[1, 2]",                                       # not an object
        json.dumps({"event_id": "E4", "shipment_id": "", "type": "x", "ts": "2026-11-01T05:00:00Z"}),
        ok("E5", "not a time"),
    ]) + "\n")
    (tmp_path / "notes.txt").write_text("ignored")
    events, stats = read_events(tmp_path)
    assert stats == {"files": 2, "lines": 7, "bad_lines": 4, "duplicates": 1, "events": 2}
    assert list(events.columns) == ["event_id", "shipment_id", "type", "ts"]
    assert list(events["event_id"]) == ["E1", "E2"]
    assert events["ts"].tolist() == [dt.datetime(2026, 11, 1, 10), dt.datetime(2026, 11, 2, 10)]


# ---------------- T8 carrier_report ----------------
def test_carrier_report():
    from shipfast.report import carrier_report
    carriers = [{"code": "BBB", "name": "Bee"}, {"code": "AAA", "name": "Ay"}, {"code": "ZZZ", "name": "Zed"}]
    clean = pd.DataFrame({
        "shipment_id": ["S1", "S2", "S3", "S4"],
        "carrier_code": ["AAA", "AAA", "AAA", "BBB"],
        "created_at": [dt.datetime(2026, 11, 3, 9)] * 4,
        "cost": [Decimal("120.00"), Decimal("10.00"), Decimal("999.00"), Decimal("50.00")],
        "currency": ["UZS", "USD", "UZS", "USD"],
        "status": ["delivered", "in_transit", "cancelled", "created"],
    })
    metrics = pd.DataFrame({
        "shipment_id": ["S1", "S2", "S3", "S4"],
        "delivered_at": [dt.datetime(2026, 11, 4, 9), dt.datetime(2026, 11, 5, 9), None, None],
        "transit_hours": [24.0, 48.0, None, None],
        "on_time": [True, False, None, None],
    })
    rate = lambda day, cur: {"UZS": 12.0, "USD": 1.0}[cur]
    r = carrier_report(clean, metrics, carriers, rate)
    assert list(r["carrier_code"]) == ["AAA", "BBB", "ZZZ"]
    a, b, z = (r.iloc[i] for i in range(3))
    assert (a.shipments, a.delivered, a.on_time_rate, a.avg_transit_hours, a.revenue_usd) == (2, 2, 0.5, 36.0, 20.0)
    assert (b.shipments, b.delivered, b.revenue_usd) == (1, 0, 50.0)
    assert pd.isna(b.on_time_rate) and pd.isna(b.avg_transit_hours)
    assert (z.shipments, z.delivered, z.revenue_usd) == (0, 0, 0.0) and pd.isna(z.on_time_rate)
