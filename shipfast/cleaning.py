"""T4: shipment cleaning."""
from __future__ import annotations

import json
import pathlib

import pandas as pd

from .parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight  # noqa: F401

CLEAN_COLUMNS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
                 "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]
REJECT_COLUMNS = ["row", "shipment_id", "reason"]
VALID_STATUSES = {"created", "in_transit", "delivered", "cancelled", "lost"}


def load_reference(data_dir) -> tuple[list[dict], dict]:
    """Given: returns (carriers, cities) from carriers.json and cities.json."""
    d = pathlib.Path(data_dir)
    carriers = json.loads((d / "carriers.json").read_text(encoding="utf-8"))["carriers"]
    cities = json.loads((d / "cities.json").read_text(encoding="utf-8"))
    return carriers, cities


def read_shipments(path) -> pd.DataFrame:
    """Given: every column as a string, empty cells as "" (not NaN)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")


def _city_lookup(cities: dict) -> dict:
    """{casefolded name or alias: canonical name}, so a city is matched with one dict lookup."""
    lookup = {}
    for canonical, aliases in cities.items():
        lookup[canonical.strip().casefold()] = canonical
        for alias in aliases:
            lookup[alias.strip().casefold()] = canonical
    return lookup


def normalize_status(value: str) -> str:
    """DATASET.md §1: trim, lower-case, '-' and ' ' -> '_', 'canceled' -> 'cancelled'."""
    s = value.strip().lower().replace("-", "_").replace(" ", "_")
    return "cancelled" if s == "canceled" else s


def _try(parser, value):
    """Run a parser; return (ok, result). ok is False if the parser raised ValueError."""
    try:
        return True, parser(value)
    except ValueError:
        return False, None


def _validate(rec: dict, carrier_codes: set, city_lookup: dict):
    """Check one row in the order of TASKS.md. Returns (reason, None) or (None, clean_record)."""
    # 1. BAD_DATE: created_at must be present and valid; promised_date may be empty but not invalid.
    ok, created = _try(parse_datetime, rec["created_at"])
    if not ok or created is None:
        return "BAD_DATE", None
    ok, promised = _try(parse_date, rec["promised_date"])
    if not ok:
        return "BAD_DATE", None

    # 2. BAD_WEIGHT: empty, unparseable or <= 0.
    ok, weight = _try(parse_weight, rec["weight_kg"])
    if not ok or weight is None or weight <= 0:
        return "BAD_WEIGHT", None

    # 3. BAD_COST: empty, unparseable or <= 0.
    ok, cost = _try(parse_amount, rec["cost"])
    if not ok or cost is None or cost <= 0:
        return "BAD_COST", None

    # 4. UNKNOWN_CARRIER
    carrier = rec["carrier_code"].strip().upper()
    if carrier not in carrier_codes:
        return "UNKNOWN_CARRIER", None

    # 5. UNKNOWN_CITY: origin or destination.
    origin = city_lookup.get(rec["origin_city"].strip().casefold())
    dest = city_lookup.get(rec["dest_city"].strip().casefold())
    if origin is None or dest is None:
        return "UNKNOWN_CITY", None

    # 6. BAD_STATUS
    status = normalize_status(rec["status"])
    if status not in VALID_STATUSES:
        return "BAD_STATUS", None

    return None, {
        "shipment_id": rec["shipment_id"].strip(),
        "customer_phone": normalize_phone(rec["customer_phone"]),
        "carrier_code": carrier,
        "origin_city": origin,
        "dest_city": dest,
        "created_at": created,
        "promised_date": promised,
        "weight_kg": weight,
        "cost": cost,
        "currency": rec["currency"].strip().upper(),
        "status": status,
        "updated_at": rec["_updated"],
    }


def clean_shipments(raw: pd.DataFrame, carriers: list[dict], cities: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """T4. Returns (clean, rejects). See TASKS.md for the exact rules, columns and order."""
    carrier_codes = {c["code"].strip().upper() for c in carriers}
    city_lookup = _city_lookup(cities)

    df = raw.copy()
    df["_row"] = range(1, len(df) + 1)                     # row n = n-th data row, counting from 1
    df["_sid"] = df["shipment_id"].str.strip()

    rejects = []

    # Step 1: rows without an id are rejected and take no further part.
    missing = df["_sid"] == ""
    for row in df.loc[missing, "_row"]:
        rejects.append({"row": int(row), "shipment_id": "", "reason": "MISSING_ID"})
    df = df.loc[~missing].copy()

    # Step 2: keep the latest version. Sorting by (id, updated_at, row) puts the winner last in each group:
    # the greatest updated_at, and on a tie the later row in the file. Older versions are dropped silently.
    df["_updated"] = df["updated_at"].map(parse_datetime)
    df = df.sort_values(["_sid", "_updated", "_row"], kind="mergesort")
    latest = df.drop_duplicates(subset="_sid", keep="last")

    # Step 3: validate the kept row only (an older valid version can't save an invalid latest one).
    clean_rows = []
    for rec in latest.to_dict("records"):
        reason, clean = _validate(rec, carrier_codes, city_lookup)
        if reason:
            rejects.append({"row": int(rec["_row"]), "shipment_id": rec["_sid"], "reason": reason})
        else:
            clean_rows.append(clean)

    clean = pd.DataFrame(clean_rows, columns=CLEAN_COLUMNS)
    clean = clean.sort_values("shipment_id", kind="mergesort").reset_index(drop=True)
    # Keep None (not NaN/NaT) in the optional columns, as TASKS.md asks.
    for col in ("customer_phone", "promised_date"):
        clean[col] = clean[col].astype(object).where(clean[col].notna(), None)

    rejects_df = pd.DataFrame(rejects, columns=REJECT_COLUMNS)
    rejects_df["row"] = rejects_df["row"].astype(int)
    rejects_df = rejects_df.sort_values("row", kind="mergesort").reset_index(drop=True)
    return clean, rejects_df
