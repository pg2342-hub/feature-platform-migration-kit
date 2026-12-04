"""Run the whole migration: read Tecton, convert, translate, check, and measure parity.

  python scripts/run_all.py                      # uses saved model answers, no API calls
  python scripts/run_all.py --translate --runs 3 # asks the model again (Batches API)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fpmk import checks, parity, translate  # noqa: E402
from fpmk.classify import classify  # noqa: E402
from fpmk.codegen_chalk import generate  # noqa: E402
from fpmk.parse_tecton import parse_repo  # noqa: E402

TECTON_SHA = "4b1f1f0fe8cf2361c17b82ae090bd4b442345ca5"
CACHE = ROOT / ".cache"
RESULTS = ROOT / "results"
GEN = ROOT / "generated"


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--translate", action="store_true")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--sync", action="store_true")
    ap.add_argument("--events", type=int, default=1000)
    a = ap.parse_args()

    repo = CACHE / "tecton-sample-repo"
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert head == TECTON_SHA, f"expected Tecton sample repo at {TECTON_SHA}, found {head or 'nothing'}"
    src_root = repo / "rift" / "fraud"

    inv = parse_repo(src_root)
    routes = {v["name"]: classify(v) for v in inv["views"]}
    base_src, sql, generated = generate(inv, routes, TECTON_SHA[:7])
    RESULTS.mkdir(exist_ok=True)
    GEN.mkdir(exist_ok=True)
    (RESULTS / "inventory.json").write_text(json.dumps({"views": [
        {**{k: v[k] for k in ("name", "kind", "file", "entities", "aggregation_interval_s", "batch_schedule_s", "ttl_s")},
         "features": [f["name"] for f in v["features"]], **routes[v["name"]]} for v in inv["views"]]}, indent=2))
    for name, text in sql.items():
        (GEN / f"{name}.chalk.sql").write_text(text)

    model_views = [v for v in inv["views"] if routes[v["name"]]["route"] == "model"]
    for v in model_views:
        v["_file_source"] = (src_root / v["file"]).read_text()

    tdir = RESULTS / "translations"
    tdir.mkdir(exist_ok=True)
    if a.translate:
        reqs = translate.build_requests(model_views, base_src)
        for i in range(1, a.runs + 1):
            answers = translate.run(reqs, sync=a.sync)
            (tdir / f"run{i}.json").write_text(json.dumps(answers, indent=2))
    runs = sorted(tdir.glob("run*.json"))

    tx_path, users_path = CACHE / "data" / "transactions", CACHE / "data" / "customers"
    tx = tx_path if tx_path.exists() else None

    per_run, cost = [], 0.0
    for rp in runs:
        answers = json.loads(rp.read_text())
        rec = {}
        for v in model_views:
            name, r = v["name"], answers.get(v["name"], {})
            entry = {"usage": r.get("usage")}
            if r.get("usage"):
                cost += translate.cost_usd(r["usage"], batch=r.get("seconds") is None)
            try:
                parsed = translate.parse_answer(name, r.get("text", ""))
                text = translate.splice(base_src, {name: parsed})
                tmp = GEN / f"_check_{name}.py"
                tmp.write_text(text)
                # Chalk keeps one global feature registry, so each check runs in its own process
                out = subprocess.run([sys.executable, "-m", "fpmk.check_one", str(tmp), name,
                                      str(tx_path), str(users_path)], capture_output=True, text=True, cwd=ROOT)
                if out.returncode != 0:
                    raise RuntimeError(out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "check failed")
                entry.update(json.loads(out.stdout.strip().splitlines()[-1]))
                entry["flags"] = parsed["checks"]
                entry["passed"] = all(c["ok"] for c in entry["cases"]) and (
                    entry["smoke"] is None or entry["smoke"]["ok"] == entry["smoke"]["calls"])
                entry["_parsed"] = parsed
            except Exception as e:
                entry.update(passed=False, error=f"{type(e).__name__}: {e}", trace=traceback.format_exc(limit=2))
            finally:
                for f in GEN.glob(f"_check_{name}.py"):
                    f.unlink()
            rec[name] = entry
        per_run.append({"run": rp.name, "views": rec})

    # ship run 1's answers for every view that passed on every run
    final = base_src
    shipped = []
    if per_run:
        keep = {n: per_run[0]["views"][n]["_parsed"] for n in per_run[0]["views"]
                if all(r["views"][n].get("passed") for r in per_run)}
        final = translate.splice(base_src, keep)
        shipped = sorted(keep)
    (GEN / "fraud_features.py").write_text(final)

    summary = {"tecton_sha": TECTON_SHA, "views": len(inv["views"]),
               "routes": {r: sorted(n for n, x in routes.items() if x["route"] == r) for r in ("code", "model", "person")},
               "generated_by_code": generated, "translated_and_shipped": shipped,
               "model_runs": [{"run": r["run"], "views": {n: {k: v for k, v in e.items() if not k.startswith("_")}
                                                          for n, e in r["views"].items()}} for r in per_run],
               "model_cost_usd": round(cost, 2),
               "definition_checks": {n: x["checks"] for n, x in routes.items() if x["checks"]}}
    if tx is not None:
        out = subprocess.run([sys.executable, "-m", "fpmk.parity_cli", str(GEN / "fraud_features.py"), str(tx_path),
                              str(a.events), str(RESULTS)], capture_output=True, text=True, cwd=ROOT)
        if out.returncode != 0:
            raise RuntimeError(out.stderr)
        summary["parity"] = json.loads((RESULTS / "parity.json").read_text())
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps({k: summary[k] for k in ("routes", "translated_and_shipped", "model_cost_usd")}, indent=2))


if __name__ == "__main__":
    main()
