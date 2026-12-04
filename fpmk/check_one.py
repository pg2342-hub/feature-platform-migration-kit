"""python -m fpmk.check_one <module.py> <view> <transactions> <customers>  -> one JSON line."""
import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd

from fpmk import checks, parity


def load(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def smoke(mod, view: str, users, tx) -> dict:
    """Call a translated resolver for 20 real users; it must return without error."""
    res = getattr(mod, view)
    ann = {k: v for k, v in res.fn.__annotations__.items() if k != "return"}
    ok, errors = 0, []
    for u in users.head(20).itertuples(index=False):
        ut = tx[tx["user_id"] == u.user_id]
        last = ut.iloc[-1] if len(ut) else None
        vals = {f"users__{c}": getattr(u, c) for c in users.columns}
        other = users[users["user_id"] != u.user_id].iloc[0]  # the recipient is a different user
        vals.update({f"recipient_users__{c}": other[c] for c in users.columns})
        vals.update({"user_home_location__lat": u.lat, "user_home_location__long": u.long,
                     "recipient_user_home_location__lat": other["lat"],
                     "recipient_user_home_location__long": other["long"]})
        vals["user_date_of_birth__user_date_of_birth"] = str(pd.Timestamp(u.dob).date())
        if last is not None:
            vals.update({"request_timestamp": last["timestamp"].isoformat(), "request_lat": last["merch_lat"],
                         "request_long": last["merch_long"], "request_amt": last["amt"]})
        try:
            args = [checks._arg_value(a, k, {**checks.DEFAULTS, **vals, "ts": last["timestamp"].to_pydatetime() if last is not None else None},
                                      ut, parity._chalk_frame) for k, a in ann.items()]
            res(*args)
            ok += 1
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}")
    calls = 20
    if len(users):
        calls += 1
        u = users.iloc[0]
        ut = tx[tx["user_id"] == u.user_id]
        vals = {k: None for k in checks.DEFAULTS if not k.startswith("request_string") and
                not k.startswith("request_two") and not k.startswith("request_simple")}
        vals.update({f"users__{c}": None for c in users.columns if c != "user_id"})
        vals.update({f"recipient_users__{c}": None for c in users.columns if c != "user_id"})
        vals.update({"user_home_location__lat": None, "user_home_location__long": None,
                     "recipient_user_home_location__lat": None, "recipient_user_home_location__long": None,
                     "user_date_of_birth__user_date_of_birth": None, "users__cc_num": float("nan")})
        try:
            args = [checks._arg_value(a, k, {**checks.DEFAULTS, **vals, "ts": ut["timestamp"].iloc[-1].to_pydatetime()},
                                      ut, parity._chalk_frame) for k, a in ann.items()]
            res(*args)
            ok += 1
        except Exception as e:
            errors.append(f"missing-value call: {type(e).__name__}: {e}")
    return {"calls": calls, "ok": ok, "first_error": errors[0] if errors else None}



if __name__ == "__main__":
    path, view, tx_path, users_path = sys.argv[1:5]
    mod = load(path, "checked_module")
    out = {"cases": checks.run_cases(view, getattr(mod, view), parity._chalk_frame), "smoke": None}
    if Path(tx_path).exists() and Path(users_path).exists():
        tx = parity.load_transactions(Path(tx_path))
        users = pd.read_parquet(users_path)
        users["user_id"] = users["user_id"].astype(str)
        out["smoke"] = smoke(mod, view, users, tx)
    print(json.dumps(out, default=str))
