"""Code checks for model-translated resolvers.

Cases marked TECTON come from the tests in Tecton's sample repo (same inputs and
expected outputs). Cases marked SPEC are written here from the Tecton definition.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

import pandas as pd

U = lambda *a: datetime(*a, tzinfo=timezone.utc)

TX = pd.DataFrame({  # Tecton test_user_distinct_merchant_transaction_count_30d.py
    "transaction_id": ["a", "b", "c"], "user_id": ["user_1", "user_1", "user_2"],
    "merchant": ["merchant_1", "merchant_2", "merchant_1"], "category": "x", "amt": [10.0, 20.0, 30.0],
    "is_fraud": 0, "merch_lat": 0.0, "merch_long": 0.0,
    "timestamp": pd.to_datetime(["2022-04-10", "2022-04-25", "2022-05-01"], utc=True)})

CASES = {
    "user_age": [("TECTON", {"request_timestamp": "2021-05-14T00:00:00.000+00:00",
                             "user_date_of_birth__user_date_of_birth": "1992-12-05"},
                  {"user_age__user_age": 10387})],
    "user_distinct_merchant_transaction_count_30d": [
        ("TECTON", {"_tx_user": "user_1", "ts": U(2022, 5, 2)},
         {"user_distinct_merchant_transaction_count_30d__distinct_merchant_transaction_count_30d": 2}),
        ("TECTON", {"_tx_user": "user_2", "ts": U(2022, 5, 2)},
         {"user_distinct_merchant_transaction_count_30d__distinct_merchant_transaction_count_30d": 1}),
        # Before the May 1 run publishes, the latest run covers Apr 1 to May 1, where user_2 has no
        # transactions, so Tecton emits no row and serves null.
        ("SPEC", {"_tx_user": "user_2", "ts": U(2022, 5, 1, 23)},
         {"user_distinct_merchant_transaction_count_30d__distinct_merchant_transaction_count_30d": None}),
    ],
    "user_credit_card_issuer": [
        ("SPEC", {"users__cc_num": 4111111111111111}, {"user_credit_card_issuer__credit_card_issuer": "Visa"}),
        ("SPEC", {"users__cc_num": 5500000000000004}, {"user_credit_card_issuer__credit_card_issuer": "MasterCard"}),
        ("SPEC", {"users__cc_num": 6011000000000004}, {"user_credit_card_issuer__credit_card_issuer": "Discover"}),
        ("SPEC", {"users__cc_num": 3714496353984310}, {"user_credit_card_issuer__credit_card_issuer": "other"}),
    ],
    "complex_data_type_odfv": [  # Tecton tests/realtime_features/test_complex_data_type.py shape
        ("SPEC", {"request_string_map": {"k": "v"}, "request_two_dimensional_array": [["a", "b"]],
                  "request_simple_struct": {"string_field": "s", "float64_field": 1.5}},
         {"complex_data_type_odfv__output_string_map": {"k": "v", "new_key": "new_value"},
          "complex_data_type_odfv__output_two_dimensional_array": [["a", "b"], ["value"]],
          "complex_data_type_odfv__output_simple_struct": {"string_field": None, "float64_field": 1.5}}),
    ],
    "user_date_of_birth": [("SPEC", {"users__dob": "1992-12-05"},
                            {"user_date_of_birth__user_date_of_birth": "1992-12-05"})],
    "transaction_distance_from_home": [  # SF to NYC, haversine 2.x mean radius
        ("SPEC", {"request_lat": 40.7128, "request_long": -74.0060, "users__lat": 37.7749, "users__long": -122.4194,
                  "user_home_location__lat": 37.7749, "user_home_location__long": -122.4194},
         {"transaction_distance_from_home__dist_km": 4129.09}),
    ],
    "user_to_user_distance": [
        ("SPEC", {"users__lat": 37.7749, "users__long": -122.4194,
                  "user_home_location__lat": 37.7749, "user_home_location__long": -122.4194,
                  "recipient_users__lat": 40.7128, "recipient_users__long": -74.0060,
                  "recipient_user_home_location__lat": 40.7128, "recipient_user_home_location__long": -74.0060},
         {"user_to_user_distance__dist_km": 4129.09}),
    ],
}


# Inputs a case does not pin: one plausible user row and request. A translation may read
# extra columns (e.g. a feature timestamp); those get these values, not a failure.
DEFAULTS = {"users__signup_timestamp": U(2018, 1, 1), "users__cc_num": 4111111111111111,
            "users__dob": "1992-12-05", "users__lat": 37.7749, "users__long": -122.4194,
            "request_timestamp": "2022-05-02T00:00:00+00:00", "request_amt": 50.0,
            "request_lat": 40.7128, "request_long": -74.0060,
            "request_string_map": {"k": "v"}, "request_two_dimensional_array": [["a"]],
            "request_simple_struct": {"string_field": "s", "float64_field": 1.0}}


def _arg_value(annotation: str, name: str, inputs: dict, tx: pd.DataFrame, make_frame):
    if ".transactions" in annotation:
        return make_frame(tx[tx["user_id"] == inputs["_tx_user"]] if "_tx_user" in inputs else tx)
    if annotation.endswith(".ts"):
        return inputs.get("ts", U(2022, 5, 2))
    key = re.sub(r"^(User|Transaction)\.(user\.)?", "", annotation)
    if key in inputs:
        return inputs[key]
    if key in DEFAULTS:
        return DEFAULTS[key]
    raise KeyError(f"no test value for input {annotation}")


def _outputs(res) -> dict:
    if hasattr(res, "items"):
        return {k.split(".")[-1]: v for k, v in res.items()}
    if hasattr(res, "__dict__") and not isinstance(res, (str, int, float, bool)):
        return {k: v for k, v in vars(res).items() if not k.startswith("_")}
    return {"_scalar": res}


def run_cases(name: str, resolver, make_frame) -> list[dict]:
    out = []
    fn = resolver.fn
    ann = {k: v for k, v in fn.__annotations__.items() if k != "return"}
    ret = fn.__annotations__.get("return", "")
    for origin, inputs, expected in CASES.get(name, []):
        try:
            args = [_arg_value(a, k, inputs, TX, make_frame) for k, a in ann.items()]
            got = _outputs(resolver(*args))
            if "_scalar" in got:
                got = {ret.split(".")[-1]: got["_scalar"]}
            ok = all(_close(got.get(k), v) for k, v in expected.items())
            out.append({"origin": origin, "ok": ok, "expected": expected,
                        "got": {k: got.get(k) for k in expected}})
        except Exception as e:  # a failing case is a result, not a crash
            out.append({"origin": origin, "ok": False, "error": f"{type(e).__name__}: {e}"})
    return out


def _close(a, b) -> bool:
    if isinstance(b, float):
        return a is not None and abs(float(a) - b) <= 0.01
    return a == b
