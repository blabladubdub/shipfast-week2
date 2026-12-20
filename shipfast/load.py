"""T9: idempotent load into PostgreSQL."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import psycopg

DDL = """
CREATE SCHEMA IF NOT EXISTS shipfast;
CREATE TABLE IF NOT EXISTS shipfast.shipments (
    shipment_id    text PRIMARY KEY,
    customer_phone text,
    carrier_code   text NOT NULL,
    origin_city    text NOT NULL,
    dest_city      text NOT NULL,
    created_at     timestamp NOT NULL,
    promised_date  date,
    weight_kg      numeric(10,3) NOT NULL,
    cost           numeric(14,2) NOT NULL,
    currency       char(3) NOT NULL,
    status         text NOT NULL,
    updated_at     timestamp NOT NULL
);
"""

COLUMNS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
           "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]

# Insert a new id; for an existing id, update ONLY if the incoming row is newer. With the same data
# the WHERE is false, so a re-run changes nothing. The PRIMARY KEY makes duplicates impossible.
UPSERT = f"""
INSERT INTO shipfast.shipments ({", ".join(COLUMNS)})
VALUES ({", ".join(["%s"] * len(COLUMNS))})
ON CONFLICT (shipment_id) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS if c != "shipment_id")}
WHERE shipfast.shipments.updated_at < EXCLUDED.updated_at
"""


def _to_db(value):
    """pandas values -> plain Python values psycopg understands (NaN/NaT -> NULL)."""
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.to_pydatetime()
    if isinstance(value, float) and pd.isna(value):
        return None
    if value is pd.NaT:
        return None
    return value


def _row(rec: dict) -> tuple:
    values = [_to_db(rec[c]) for c in COLUMNS]
    i = COLUMNS.index("promised_date")
    if isinstance(values[i], dt.datetime):          # a datetime in the date column -> keep the date part
        values[i] = values[i].date()
    return tuple(values)


def load_shipments(clean, dsn: str) -> None:
    """T9. Create the table if needed and upsert `clean` (re-running must not duplicate; older data never wins)."""
    rows = [_row(rec) for rec in clean[COLUMNS].to_dict("records")]
    with psycopg.connect(dsn) as conn:              # commits on success, rolls back on an exception
        with conn.cursor() as cur:
            cur.execute(DDL)
            if rows:
                cur.executemany(UPSERT, rows)
