"""Small helpers the generated Chalk resolvers call.

Kept apart from the generated file so the generated code reads like something a
customer's engineer would write, and so the window rules live in one place.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

# Shadow mode: match Tecton's daily tiles first, flip to False to serve fresh values.
TECTON_COMPAT = True


def as_utc(ts) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def window_bounds(now, window: timedelta, interval: timedelta | None, compat: bool | None = None):
    """[start, end) of the events that count toward a value requested at `now`.

    Continuous windows end at the request time. Tiled windows (Tecton
    aggregation_interval) end at the last complete tile when compat is on.
    """
    compat = TECTON_COMPAT if compat is None else compat
    end = as_utc(now)
    if interval is not None and compat:
        end = end.floor(pd.Timedelta(interval))
    return end - pd.Timedelta(window), end


def in_window(df: pd.DataFrame, ts_col: str, now, window, interval=None, compat=None) -> pd.DataFrame:
    if df.empty:
        return df
    start, end = window_bounds(now, window, interval, compat)
    ts = pd.to_datetime(df[ts_col], utc=True)
    return df[(ts >= start) & (ts < end)]


def aggregate(values: pd.Series, fn: str, n: int | None = None, percentile: float = 0.5):
    v = values.dropna()
    if fn == "count":
        return int(len(v))
    if len(v) == 0:
        return None
    if fn == "sum":
        return float(v.sum())
    if fn == "mean":
        return float(v.mean())
    if fn == "min":
        return float(v.min())
    if fn == "max":
        return float(v.max())
    if fn in ("stddev_pop", "var_pop"):
        r = float(np.var(v.astype(float), ddof=0))
        return r ** 0.5 if fn.startswith("stddev") else r
    if fn in ("stddev_samp", "var_samp"):
        if len(v) < 2:
            return None
        r = float(np.var(v.astype(float), ddof=1))
        return r ** 0.5 if fn.startswith("stddev") else r
    if fn == "last":
        return v.iloc[-1] if n is None else list(v.iloc[-n:])
    if fn == "first":
        return v.iloc[0] if n is None else list(v.iloc[:n])
    if fn == "last_distinct":
        return list(pd.unique(v[::-1]))[:n][::-1]
    if fn == "first_distinct":
        return list(pd.unique(v))[:n]
    if fn == "approx_count_distinct":
        return int(v.nunique())
    if fn == "approx_percentile":
        return float(np.percentile(v.astype(float), percentile * 100))
    raise ValueError(f"no rule for {fn}")
