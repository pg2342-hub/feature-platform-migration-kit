import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SRC = ROOT / ".cache" / "tecton-sample-repo" / "rift" / "fraud"


@pytest.fixture(scope="session")
def inventory():
    from fpmk.parse_tecton import parse_repo
    return parse_repo(SRC)


@pytest.fixture(scope="session")
def generated(inventory, tmp_path_factory):
    import importlib.util
    from fpmk.classify import classify
    from fpmk.codegen_chalk import generate
    routes = {v["name"]: classify(v) for v in inventory["views"]}
    src, sql, names = generate(inventory, routes, "test")
    p = tmp_path_factory.mktemp("gen") / "gen_features.py"
    p.write_text(src)
    spec = importlib.util.spec_from_file_location("gen_features", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["gen_features"] = mod
    spec.loader.exec_module(mod)
    return {"src": src, "sql": sql, "names": names, "module": mod, "routes": routes}
