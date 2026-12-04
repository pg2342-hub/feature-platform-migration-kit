"""Small synthetic transactions in the Tecton demo schema, for tests only (the real run uses Tecton's public data)."""
import numpy as np
import pandas as pd


def make(n_users=20, n_tx=3000, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    ts = pd.Timestamp("2022-05-01", tz="UTC") + pd.to_timedelta(rng.integers(0, 120 * 86400, n_tx), unit="s")
    return pd.DataFrame({
        "user_id": rng.choice([f"user_{i}" for i in range(n_users)], n_tx),
        "transaction_id": [f"t{i}" for i in range(n_tx)],
        "category": rng.choice(["food", "travel", "shopping"], n_tx),
        "amt": rng.gamma(2.0, 40.0, n_tx).round(2),
        "is_fraud": (rng.random(n_tx) < 0.05).astype(int),
        "merchant": rng.choice([f"m{i}" for i in range(15)], n_tx),
        "merch_lat": rng.uniform(30, 45, n_tx), "merch_long": rng.uniform(-120, -75, n_tx),
        "timestamp": ts,
    }).sort_values("timestamp")
