"""T10: the pipeline.

    python -m shipfast.main --data data --out out --api-url http://localhost:8000 --api-key dev-key [--dsn ...]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys

import pandas as pd

from .api import ApiClient
from .cleaning import clean_shipments, load_reference, read_shipments
from .events import delivery_metrics, read_events
from .report import carrier_report


def _is_missing(value) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _fmt_datetime(v):
    return "" if _is_missing(v) else pd.Timestamp(v).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_date(v):
    if _is_missing(v):
        return ""
    if isinstance(v, dt.datetime):
        v = v.date()
    return v.isoformat()


def _fmt_number(decimals):
    return lambda v: "" if _is_missing(v) else f"{float(v):.{decimals}f}"


def _fmt_cost(v):
    return "" if _is_missing(v) else f"{v:.2f}"          # Decimal keeps its exact value with :.2f


def _fmt_bool(v):
    return "" if _is_missing(v) else ("true" if v else "false")


def _fmt_text(v):
    return "" if _is_missing(v) else str(v)


def _write_csv(df: pd.DataFrame, formats: dict, path: pathlib.Path) -> None:
    """Format every column as text first, so the CSV has exactly the format TASKS.md asks for."""
    out = pd.DataFrame({col: df[col].map(formats.get(col, _fmt_text)) for col in df.columns}, columns=df.columns)
    out.to_csv(path, index=False, encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--api-url", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--dsn", help="optional: also load the clean shipments into PostgreSQL")
    a = ap.parse_args(argv)

    data = pathlib.Path(a.data)
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    # 1. reference data + shipments -> clean (T4)
    carriers, cities = load_reference(data)
    raw = read_shipments(data / "shipments.csv")
    clean, rejects = clean_shipments(raw, carriers, cities)

    # 2. events (T5) -> delivery metrics (T6)
    events, event_stats = read_events(data / "events")
    metrics = delivery_metrics(clean, events)

    # 3. carrier report with exchange rates from the API (T7, T8)
    client = ApiClient(a.api_url, a.api_key)
    report = carrier_report(clean, metrics, carriers, client.get_rate)

    # 4. all customers (T7)
    customers = client.get_all_customers()

    # 5. optional load into PostgreSQL (T9). Imported here so psycopg is only needed with --dsn.
    if a.dsn:
        from .load import load_shipments
        load_shipments(clean, a.dsn)

    # Output files
    _write_csv(clean, {"created_at": _fmt_datetime, "updated_at": _fmt_datetime, "promised_date": _fmt_date,
                       "weight_kg": _fmt_number(3), "cost": _fmt_cost}, out / "clean_shipments.csv")
    _write_csv(rejects, {}, out / "rejects.csv")
    _write_csv(metrics, {"delivered_at": _fmt_datetime, "transit_hours": _fmt_number(2), "on_time": _fmt_bool},
               out / "delivery_metrics.csv")
    _write_csv(report, {"on_time_rate": _fmt_number(4), "avg_transit_hours": _fmt_number(2),
                        "revenue_usd": _fmt_number(2)}, out / "carrier_report.csv")

    summary = {
        "rows_read": len(raw),
        "clean": len(clean),
        "rejected": len(rejects),
        "rejects_by_reason": {k: int(v) for k, v in rejects["reason"].value_counts().sort_index().items()},
        "events": {k: int(v) for k, v in event_stats.items()},
        "customers": len(customers),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
