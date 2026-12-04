"""Run the Chalk resolvers and the SQL reference on the same scored transactions and compare."""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd
from chalk.features import DataFrame

from fpmk import reference, runtime

TX_COLS = {"transaction_id": "id", "user_id": "user_id", "merchant": "merchant", "category": "category",
           "amt": "amt", "is_fraud": "is_fraud", "merch_lat": "merch_lat", "merch_long": "merch_long",
           "timestamp": "timestamp"}

USER_VIEWS = ["user_transaction_amount_metrics", "user_transaction_counts",
              "user_distinct_merchant_transaction_count_30d"]
MERCHANT_VIEWS = ["merchant_fraud_rate"]
CALC = "transaction_amount_is_higher_than_average"


def load_transactions(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df[list(TX_COLS)].copy()
    df["user_id"] = df["user_id"].astype(str)
    df["is_fraud"] = df["is_fraud"].astype(int)
    return df.sort_values("timestamp").reset_index(drop=True)


FEATURE_START = pd.Timestamp("2022-05-01", tz="UTC")


def sample_events(tx: pd.DataFrame, n: int, seed: int = 7, days: int = 30) -> pd.DataFrame:
    """Score n real transactions from the last `days` days (each scored at its own timestamp)."""
    # events need 90 days of history behind them (the longest window), and that history must lie after
    # the views' feature_start_time (2022-05-01): Tecton has no materialized values before it (A5)
    start = max(tx["timestamp"].min(), FEATURE_START)
    eligible = tx[tx["timestamp"] >= start + pd.Timedelta(days=90)]
    recent = eligible[eligible["timestamp"] >= tx["timestamp"].max() - pd.Timedelta(days=days)]
    if len(recent) < n:
        recent = eligible
    n = min(n, len(recent))
    fraud = recent[recent["is_fraud"] == 1]
    k = min(len(fraud), n // 5)  # keep enough fraud cases to say something about them
    legit = recent[recent["is_fraud"] == 0]
    ev = pd.concat([fraud.sample(k, random_state=seed), legit.sample(min(n - k, len(legit)), random_state=seed)])
    ev = ev.rename(columns={"transaction_id": "event_id"}).reset_index(drop=True)
    return ev[["event_id", "user_id", "merchant", "amt", "is_fraud", "timestamp"]]


def _chalk_frame(df: pd.DataFrame) -> DataFrame:
    d = df.rename(columns=TX_COLS)
    d["user_merchant_id"] = d["user_id"] + "|" + d["merchant"]
    return DataFrame(d.rename(columns={c: f"transaction.{c}" for c in d.columns}))


def run_chalk(module, tx: pd.DataFrame, events: pd.DataFrame, compat: bool) -> tuple[pd.DataFrame, dict]:
    runtime.TECTON_COMPAT = compat
    by_user = {k: g for k, g in tx.groupby("user_id")}
    by_merchant = {k: g for k, g in tx.groupby("merchant")}
    rows, timings = [], {v: [] for v in USER_VIEWS + MERCHANT_VIEWS + [CALC]}
    cache_u, cache_m = {}, {}
    for e in events.itertuples(index=False):
        now = e.timestamp.to_pydatetime()
        # every transaction for the user goes in, including later ones: the resolver must ignore the future
        uf = cache_u.setdefault(e.user_id, _chalk_frame(by_user[e.user_id]))
        mf = cache_m.setdefault(e.merchant, _chalk_frame(by_merchant[e.merchant]))
        row = {"event_id": e.event_id}
        for name in USER_VIEWS + MERCHANT_VIEWS:
            fn = getattr(module, name, None)
            if fn is None:
                continue
            t0 = time.perf_counter()
            res = fn(uf if name in USER_VIEWS else mf, now)
            timings[name].append(time.perf_counter() - t0)
            row.update({k.split(".")[-1]: v for k, v in _items(res, fn)})
        mean = row.get("user_transaction_amount_metrics__amt_mean_1d_continuous")
        t0 = time.perf_counter()
        row[f"{CALC}__{CALC}"] = getattr(module, CALC)(float(e.amt), mean)
        timings[CALC].append(time.perf_counter() - t0)
        rows.append(row)
    return pd.DataFrame(rows), timings


def _items(res, fn=None):
    if res is None or isinstance(res, (int, float, str, bool)):
        # a single-feature resolver returns the bare value; its name is the return annotation
        return [(str(fn.fn.__annotations__["return"]), res)]
    if hasattr(res, "items"):
        return list(res.items())
    return [(k, getattr(res, k)) for k in vars(res) if not k.startswith("_")]


def _same(a, b) -> bool:
    na = a is None or (isinstance(a, float) and math.isnan(a))
    nb = b is None or (isinstance(b, float) and math.isnan(b))
    if na or nb:
        return na and nb
    if isinstance(a, (bool, np.bool_)) or isinstance(b, (bool, np.bool_)):
        return bool(a) == bool(b)
    return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)


def compare(chalk: pd.DataFrame, ref: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    m = chalk.merge(ref, on="event_id", suffixes=("_chalk", "_ref"))
    per_feature, bad = {}, []
    for col in ref.columns:
        if col == "event_id":
            continue
        if f"{col}_chalk" not in m:
            per_feature[col] = {"status": "not generated"}
            continue
        ok = [_same(a, b) for a, b in zip(m[f"{col}_chalk"], m[f"{col}_ref"])]
        per_feature[col] = {"rows": len(ok), "match": int(sum(ok))}
        for i, good in enumerate(ok):
            if not good:
                bad.append({"event_id": m["event_id"].iloc[i], "feature": col,
                            "chalk": m[f"{col}_chalk"].iloc[i], "reference": m[f"{col}_ref"].iloc[i]})
    return per_feature, pd.DataFrame(bad)


def freshness(tx: pd.DataFrame, events: pd.DataFrame, ref_tiled: pd.DataFrame, ref_fresh: pd.DataFrame) -> dict:
    """What the daily tile hides: same-day transactions missing from the 1-day count when the event is scored."""
    col = "user_transaction_counts__transaction_count_1d_1d"
    m = events.merge(ref_tiled[["event_id", col]], on="event_id").merge(
        ref_fresh[["event_id", col]], on="event_id", suffixes=("_tiled", "_fresh"))
    m["missed"] = m[f"{col}_fresh"] - m[f"{col}_tiled"]  # can be negative: tile includes yesterday's early hours
    # same-day transactions before the scored one, which the tiled value can never see
    day = m["timestamp"].dt.floor("D")
    same_day = []
    for e, d in zip(m.itertuples(index=False), day):
        u = tx[(tx["user_id"] == e.user_id) & (tx["timestamp"] >= d) & (tx["timestamp"] < e.timestamp)]
        same_day.append(len(u))
    m["same_day_prior"] = same_day
    out = {"hours_stale_mean": float(((m["timestamp"] - day).dt.total_seconds() / 3600).mean())}
    for label, g in (("fraud", m[m["is_fraud"] == 1]), ("legit", m[m["is_fraud"] == 0])):
        out[label] = {"events": int(len(g)),
                      "share_with_unseen_same_day_txns": float((g["same_day_prior"] > 0).mean()) if len(g) else None,
                      "unseen_same_day_txns_mean": float(g["same_day_prior"].mean()) if len(g) else None,
                      "share_1d_value_differs": float((g["missed"] != 0).mean()) if len(g) else None}
    return out


def leakage_probe(module, tx: pd.DataFrame, events: pd.DataFrame, k: int = 50) -> dict:
    """Add a huge transaction one second after each scored event; no value may change."""
    runtime.TECTON_COMPAT = True
    changed = 0
    for e in events.head(k).itertuples(index=False):
        base = tx[tx["user_id"] == e.user_id]
        fut = base.iloc[[-1]].copy()
        fut["transaction_id"] = "future"
        fut["timestamp"] = e.timestamp + pd.Timedelta(seconds=1)
        fut["amt"] = 1e9
        now = e.timestamp.to_pydatetime()
        for name in USER_VIEWS:
            fn = getattr(module, name, None)
            if fn is None:
                continue
            a = dict(_items(fn(_chalk_frame(base), now), fn))
            b = dict(_items(fn(_chalk_frame(pd.concat([base, fut])), now), fn))
            changed += sum(not _same(a[x], b[x]) for x in a)
    return {"events": k, "values_changed_by_future_txn": changed}


def run(module, tx_path: Path, n: int, out_dir: Path) -> dict:
    tx = load_transactions(tx_path)
    events = sample_events(tx, n)
    ref_t = reference.compute(tx, events, compat=True)
    ref_f = reference.compute(tx, events, compat=False)
    chalk_t, timings = run_chalk(module, tx, events, compat=True)
    chalk_f, _ = run_chalk(module, tx, events, compat=False)
    tiled, bad_t = compare(chalk_t, ref_t)
    fresh, bad_f = compare(chalk_f, ref_f)
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.concat([bad_t.assign(mode="tecton_compat"), bad_f.assign(mode="fresh")]).to_csv(out_dir / "mismatches.csv", index=False)
    result = {
        "data": {"transactions": int(len(tx)), "users": int(tx["user_id"].nunique()),
                 "merchants": int(tx["merchant"].nunique()),
                 "first": str(tx["timestamp"].min()), "last": str(tx["timestamp"].max()),
                 "scored_events": int(len(events)), "fraud_events": int(events["is_fraud"].sum())},
        "tecton_compat": tiled, "fresh": fresh,
        "freshness": freshness(tx, events, ref_t, ref_f),
        "leakage": leakage_probe(module, tx, events),
        "local_ms_per_call_p50": {k: round(float(np.median(v)) * 1000, 2) for k, v in timings.items() if v},
    }
    (out_dir / "parity.json").write_text(json.dumps(result, indent=2, default=str))
    return result
