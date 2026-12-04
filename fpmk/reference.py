"""An independent reference for Tecton's values, written in SQL (DuckDB).

Tecton itself needs a cluster, so this restates its documented behaviour in a
second, separate implementation. The generated Chalk resolvers never call this
code, and this code never calls theirs.

Assumptions (each is a setting to confirm against the customer's own Tecton
output during shadow mode):
  A1 A value requested at time t uses events with timestamp < t (the event being
     scored is not counted).
  A2 Continuous windows cover [t - W, t).
  A3 Tiled windows (aggregation_interval I) end at the last complete tile:
     [floor(t, I) - W, floor(t, I)).
  A4 A daily batch view materialised for day D (select_range D-29d .. D+1d) is
     visible from D+1d - 1us, so at time t it covers [floor(t, 1d) - 30d, floor(t, 1d)).
"""
from __future__ import annotations

import duckdb
import pandas as pd

AGG_SQL = {"sum": "SUM({c})", "mean": "AVG({c})", "count": "COUNT({c})", "min": "MIN({c})", "max": "MAX({c})",
           "count_distinct": "COUNT(DISTINCT {c})"}

# The fraud_detection_feature_service in Tecton's sample repo, restated by hand
# from the definitions (not generated from the parser, so a parser bug shows up here).
SERVICE = [
    # (output column, entity key, column, function, window_s, interval_s)
    ("user_transaction_amount_metrics__amt_sum_1h_continuous", "user_id", "amt", "sum", 3600, None),
    ("user_transaction_amount_metrics__amt_sum_1d_continuous", "user_id", "amt", "sum", 86400, None),
    ("user_transaction_amount_metrics__amt_sum_3d_continuous", "user_id", "amt", "sum", 259200, None),
    ("user_transaction_amount_metrics__amt_mean_1h_continuous", "user_id", "amt", "mean", 3600, None),
    ("user_transaction_amount_metrics__amt_mean_1d_continuous", "user_id", "amt", "mean", 86400, None),
    ("user_transaction_amount_metrics__amt_mean_3d_continuous", "user_id", "amt", "mean", 259200, None),
    ("user_transaction_counts__transaction_count_1d_1d", "user_id", "1", "count", 86400, 86400),
    ("user_transaction_counts__transaction_count_30d_1d", "user_id", "1", "count", 2592000, 86400),
    ("user_transaction_counts__transaction_count_90d_1d", "user_id", "1", "count", 7776000, 86400),
    ("user_distinct_merchant_transaction_count_30d__distinct_merchant_transaction_count_30d", "user_id",
     "merchant", "count_distinct", 2592000, 86400),
    ("merchant_fraud_rate__is_fraud_mean_1d_1d", "merchant", "is_fraud", "mean", 86400, 86400),
    ("merchant_fraud_rate__is_fraud_mean_30d_1d", "merchant", "is_fraud", "mean", 2592000, 86400),
    ("merchant_fraud_rate__is_fraud_mean_90d_1d", "merchant", "is_fraud", "mean", 7776000, 86400),
]


def _plain(df: pd.DataFrame) -> pd.DataFrame:
    """pandas string columns -> object, which every DuckDB version reads."""
    return df.astype({c: object for c in df.columns if pd.api.types.is_string_dtype(df[c])})


def compute(transactions: pd.DataFrame, events: pd.DataFrame, compat: bool = True) -> pd.DataFrame:
    """events: event_id, user_id, merchant, amt, timestamp (UTC). Returns one row per event."""
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    con.register("tx", _plain(transactions))
    con.register("ev", _plain(events))
    out = events[["event_id"]].copy()
    for col, key, c, fn, w, interval in SERVICE:
        end = (f"time_bucket(INTERVAL '{interval} seconds', e.timestamp)"
               if (interval and compat) else "e.timestamp")
        # count rows via a non-null column: COUNT(1) would count the LEFT JOIN null row
        agg = AGG_SQL[fn].format(c="x." + c if c != "1" else "x.timestamp")
        q = f"""
            SELECT e.event_id, {agg} AS v
            FROM ev e LEFT JOIN tx x
              ON x.{key} = e.{key}
             AND x.timestamp >= {end} - INTERVAL '{w} seconds'
             AND x.timestamp <  {end}
            GROUP BY e.event_id"""
        r = con.execute(q).df().rename(columns={"v": col})
        out = out.merge(r, on="event_id", how="left")
        if fn == "count":
            out[col] = out[col].fillna(0).astype(int)
        elif fn == "count_distinct":
            # a batch view emits no row for a user with no transactions in the window, so Tecton serves null
            out[col] = out[col].where(out[col].fillna(0) > 0).astype("Int64")
    mean = out["user_transaction_amount_metrics__amt_mean_1d_continuous"]
    amt = events.set_index("event_id").loc[out["event_id"], "amt"].to_numpy()
    out["transaction_amount_is_higher_than_average__transaction_amount_is_higher_than_average"] = amt > mean.fillna(0.0).to_numpy()
    return out
