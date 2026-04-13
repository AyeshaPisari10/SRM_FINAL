"""
Derive line-level metrics used by aggregates and documented in config.
"""

from __future__ import annotations

import pandas as pd


def add_line_metrics(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["po_due_date"] = pd.to_datetime(out["po_due_date"], errors="coerce")
    out["arrival_date"] = pd.to_datetime(out["arrival_date"], errors="coerce")
    out["shipment_date"] = pd.to_datetime(out["shipment_date"], errors="coerce")

    out["delivery_delay_days"] = (out["arrival_date"] - out["po_due_date"]).dt.days

    pq = pd.to_numeric(out["po_quantity"], errors="coerce")
    sq = pd.to_numeric(out["shipped_quantity"], errors="coerce")
    rj = pd.to_numeric(out["rm_rejected"], errors="coerce")
    out["fill_rate_pct"] = (sq / pq.replace(0, pd.NA)) * 100.0
    out["rejection_rate_pct"] = (rj / sq.replace(0, pd.NA)) * 100.0

    out["on_time_delivery"] = (out["delivery_delay_days"] <= 0).astype("Int64")
    out.loc[out["delivery_delay_days"].isna(), "on_time_delivery"] = pd.NA

    out["lead_time_ship_to_arrival_days"] = (out["arrival_date"] - out["shipment_date"]).dt.days
    return out
