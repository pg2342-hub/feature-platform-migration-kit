import pytest

from fpmk import checks, parity, translate


def test_reads_every_view(inventory):
    names = {v["name"] for v in inventory["views"]}
    assert len(names) == 26
    v = next(v for v in inventory["views"] if v["name"] == "user_transaction_counts")
    assert [f["name"] for f in v["features"]] == ["transaction_count_1d_1d", "transaction_count_30d_1d", "transaction_count_90d_1d"]
    assert v["body_shape"]["shape"] == "constant"


def test_routes(generated):
    r = generated["routes"]
    assert r["user_transaction_amount_metrics"]["route"] == "code"
    assert r["user_age"]["route"] == "model"
    assert r["user_median_transaction_amount_30d"]["route"] == "person"  # approximate percentile


def test_flags_count_over_indicator(generated):
    checks_ = generated["routes"]["user_weekend_transaction_count_30d"]["checks"]
    assert any("counts every transaction" in c for c in checks_)


# Tecton's own test cases (rift/fraud/features/realtime_features/tests)
@pytest.mark.parametrize("amount,expected", [(90, False), (100, False), (110, True)])
def test_tecton_case_amount_is_high(generated, amount, expected):
    assert generated["module"].transaction_amount_is_high(float(amount)) is expected


@pytest.mark.parametrize("mean,amount,expected", [(100, 200, True), (100, 10, False), (100, 100, False)])
def test_tecton_case_higher_than_average(generated, mean, amount, expected):
    assert generated["module"].transaction_amount_is_higher_than_average(float(amount), float(mean)) is expected


def test_parity_and_no_leakage_on_synthetic(generated, tmp_path):
    from tests.synth import make
    p = tmp_path / "tx.parquet"
    make().to_parquet(p)
    r = parity.run(generated["module"], p, 80, tmp_path)
    for mode in ("tecton_compat", "fresh"):
        for col, v in r[mode].items():
            if "rows" in v:
                assert v["match"] == v["rows"], (mode, col)
    assert r["leakage"]["values_changed_by_future_txn"] == 0


GOOD = '''```python
# FIELDS User
    user_date_of_birth__user_date_of_birth: str | None
# FIELDS Transaction
    request_timestamp: str
    user_age__user_age: int | None
# RESOLVER
@online
def user_age(ts: Transaction.request_timestamp, dob: Transaction.user.user_date_of_birth__user_date_of_birth) -> Transaction.user_age__user_age:
    req = datetime.fromisoformat(ts).replace(tzinfo=None)
    return (req - datetime.fromisoformat(dob)).days
```'''


def test_checker_accepts_correct_translation(generated, tmp_path):
    import json, subprocess, sys
    from pathlib import Path
    parsed = translate.parse_answer("user_age", GOOD)
    src = translate.splice(generated["src"], {"user_age": parsed})
    p = tmp_path / "with_age.py"
    p.write_text(src)
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, "-m", "fpmk.check_one", str(p), "user_age", "/nonexistent", "/nonexistent"],
                         capture_output=True, text=True, cwd=root)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])["cases"]
    assert res and all(c["ok"] for c in res), res


def test_checker_rejects_wrong_name_and_banned_import():
    with pytest.raises(ValueError):
        translate.parse_answer("user_age", GOOD.replace("def user_age", "def age"))
    with pytest.raises(ValueError):
        translate.parse_answer("user_age", GOOD.replace("@online", "from haversine import haversine\n@online"))
