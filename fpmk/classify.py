"""Decide who converts each feature view: code, the model, or a person.

Code handles what has one meaning in both systems. The model handles custom
transform bodies. A person decides anything where Chalk would give a different
number on purpose (approximate sketches, tiled windows, series windows), or where
the Tecton definition itself looks wrong.
"""
from __future__ import annotations

EXACT_FUNCS = {"sum", "mean", "count", "min", "max", "last", "first", "last_distinct", "first_distinct",
               "stddev_pop", "stddev_samp", "var_pop", "var_samp"}
APPROX_FUNCS = {"approx_count_distinct", "approx_percentile"}


def classify(view: dict) -> dict:
    route, notes, checks = "code", [], []
    feats = view["features"]
    shape = view["body_shape"]["shape"]

    if not feats:
        return {"route": "person", "notes": ["Features are built in a loop at import time; "
                                             "list them by hand before converting."], "checks": []}
    if shape == "custom" or (view["kind"] == "realtime" and view["mode"] == "python"):
        route = "model"
        notes.append("Custom transform body; the model translates it and code checks the result.")
    for f in feats:
        if f["kind"] == "unparsed":
            route = "person"
            notes.append(f"Could not read feature {f['name']}.")
        if f["kind"] == "aggregate":
            fn = f["function"]
            if fn in APPROX_FUNCS:
                route = "person" if route == "code" else route
                notes.append(f"{f['name']}: Tecton uses an approximate sketch ({fn}); Chalk can compute it "
                             "exactly, so values will differ slightly. Decide whether exact is acceptable.")
            elif fn not in EXACT_FUNCS:
                route = "person"
                notes.append(f"{f['name']}: aggregation '{fn}' has no mapping yet.")
            if f["window_series"]:
                route = "person"
                notes.append(f"{f['name']}: time-window series ({f['window_series']}) returns a list per "
                             "day; map it to a Chalk windowed feature list by hand.")
            # count over a 0/1 indicator counts every row, not the 1s
            if fn == "count" and f["input_column"] and f["input_column"].startswith("is_"):
                checks.append(f"{f['name']}: 'count' over the 0/1 column '{f['input_column']}' counts every "
                              "transaction, weekend or not. The name suggests 'sum' was meant.")
    if view["aggregation_interval_s"]:
        checks.append(f"Tecton serves this view in {view['aggregation_interval_s'] // 3600}h tiles, so a value can be up to "
                      "a full tile old. The Chalk version computes at request time; the parity run uses a "
                      "tile-aligned mode first, then measures the freshness gain.")
    if "select_range" in " ".join(view["source_exprs"]):
        checks.append("Source uses select_range with incremental backfills: the value is recomputed once per "
                      "batch run over a 30-day lookback and served until the next run.")
    if view["online"] is False and view["offline"] is False:
        notes.append("Not materialized in Tecton (online and offline both off); likely unused. Confirm before migrating.")
    fst = (view.get("options") or {}).get("feature_start_time")
    if fst:
        checks.append(f"feature_start_time={fst}: Tecton serves nothing from before it, while a Chalk resolver reads "
                      "all history. Decide the backfill start with the customer; the parity run only scores events "
                      "whose windows start after it.")
    return {"route": route, "notes": notes, "checks": checks}
