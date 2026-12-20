"""T5–T6: tracking events and delivery metrics."""
from __future__ import annotations

import json
import pathlib

import pandas as pd

from .parsing import parse_datetime

EVENT_COLUMNS = ["event_id", "shipment_id", "type", "ts"]
METRIC_COLUMNS = ["shipment_id", "delivered_at", "transit_hours", "on_time"]


def read_events(folder):
    files = sorted(pathlib.Path(folder).glob("*.jsonl"))
    stats = {"files": len(files), "lines": 0, "bad_lines": 0, "duplicates": 0, "events": 0}
    seen = set()
    rows = []

    for f in files:
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                # (a) bo'sh qator -> hisoblanmaydi
                if not line.strip():
                    continue

                # (b)
                stats["lines"] += 1

                # (c)
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    stats["bad_lines"] += 1
                    continue

                # (d)
                if not isinstance(obj, dict) or any(obj.get(k) in (None, "") for k in EVENT_COLUMNS):
                    stats["bad_lines"] += 1
                    continue

                # (e)
                try:
                    ts = parse_datetime(obj["ts"])
                except (ValueError, TypeError):
                    stats["bad_lines"] += 1
                    continue
                if ts is None:
                    stats["bad_lines"] += 1
                    continue

                # (f)
                if obj["event_id"] in seen:
                    stats["duplicates"] += 1
                    continue

                # (g)
                seen.add(obj["event_id"])
                rows.append({
                    "event_id": obj["event_id"],
                    "shipment_id": obj["shipment_id"],
                    "type": obj["type"],
                    "ts": ts,
                })

    # (h)
    events = pd.DataFrame(rows, columns=EVENT_COLUMNS)
    # (i)
    events = events.sort_values(["ts", "event_id"]).reset_index(drop=True)
    # (j)
    stats["events"] = len(events)
    # (k)
    return events, stats


def _none_if_na(value):
    return None if value is None or pd.isna(value) else value


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """T6. One row per clean shipment: shipment_id, delivered_at, transit_hours, on_time."""
    # Only 'delivered' events matter. Join them to the shipments to compare each ts with created_at.
    delivered = events.loc[events["type"] == "delivered", ["shipment_id", "ts"]]
    ship = clean[["shipment_id", "created_at", "promised_date", "status"]].copy()
    ship["created_at"] = pd.to_datetime(ship["created_at"])
    pairs = ship.merge(delivered, on="shipment_id", how="inner")
    pairs["ts"] = pd.to_datetime(pairs["ts"])
    # Events before creation come from broken device clocks: ignore them. Cancelled is never delivered.
    pairs = pairs[(pairs["ts"] >= pairs["created_at"]) & (pairs["status"] != "cancelled")]
    first = pairs.groupby("shipment_id")["ts"].min()   # the earliest valid delivered event

    rows = []
    for rec in ship.to_dict("records"):
        sid = rec["shipment_id"]
        delivered_at = first.get(sid)
        delivered_at = None if delivered_at is None or pd.isna(delivered_at) else delivered_at.to_pydatetime()
        created = rec["created_at"].to_pydatetime()
        promised = _none_if_na(rec["promised_date"])
        if hasattr(promised, "date") and callable(promised.date):     # a Timestamp/datetime -> date
            promised = promised.date()

        transit = None
        on_time = None
        if delivered_at is not None:
            transit = round((delivered_at - created).total_seconds() / 3600, 2)
            if promised is not None:
                on_time = delivered_at.date() <= promised
        rows.append({"shipment_id": sid, "delivered_at": delivered_at,
                     "transit_hours": transit, "on_time": on_time})

    out = pd.DataFrame(rows, columns=METRIC_COLUMNS)
    out = out.sort_values("shipment_id", kind="mergesort").reset_index(drop=True)
    # object columns so that a missing value is a real None, as TASKS.md asks
    for col in ("delivered_at", "transit_hours", "on_time"):
        out[col] = out[col].astype(object).where(out[col].notna(), None)
    return out