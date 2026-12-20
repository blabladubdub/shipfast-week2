"""T8: carrier report."""
from __future__ import annotations

import pandas as pd

REPORT_COLUMNS = ["carrier_code", "carrier_name", "shipments", "delivered", "on_time_rate",
                  "avg_transit_hours", "revenue_usd"]


def carrier_report(clean: pd.DataFrame, metrics: pd.DataFrame, carriers: list[dict], get_rate) -> pd.DataFrame:
    """T8. One row per carrier in carriers.json, sorted by carrier_code. get_rate(date, currency) -> float."""
    df = clean.merge(metrics, on="shipment_id", how="left")
    df = df[df["status"] != "cancelled"]
    rows = []
    for c in sorted(carriers, key=lambda c: c["code"]):
        code = c["code"]
        g = df[df["carrier_code"] == code]
        delivered = g[g["delivered_at"].notna()]
        ot = g["on_time"].dropna()
        on_time_rate = round(sum(ot) / len(ot), 4) if len(ot) > 0 else None
        th = delivered["transit_hours"].dropna()
        avg = round(float(th.mean()), 2) if len(th) > 0 else None
        revenue = 0.0
        for r in g.itertuples():
            revenue += float(r.cost) / get_rate(r.created_at.date(), r.currency)
        rows.append({
            "carrier_code": code,
            "carrier_name": c["name"],
            "shipments": len(g),
            "delivered": len(delivered),
            "on_time_rate": on_time_rate,
            "avg_transit_hours": avg,
            "revenue_usd": round(revenue, 2),
        })
    return pd.DataFrame(rows, columns=REPORT_COLUMNS)