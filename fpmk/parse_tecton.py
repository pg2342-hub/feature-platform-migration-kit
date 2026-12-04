"""Read a Tecton feature repo without running it.

Tecton definitions are Python, but importing them needs a Tecton cluster, so this
module reads them with `ast` and builds a plain-dict inventory: entities, data
sources and every feature view with its features, windows and transform body.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path

VIEW_DECORATORS = {"batch_feature_view", "stream_feature_view", "realtime_feature_view"}
VIEW_CALLS = {"RealtimeFeatureView", "BatchFeatureView", "StreamFeatureView"}


def td_seconds(node: ast.AST | None) -> int | None:
    """timedelta(days=1, hours=2) -> seconds. Returns None for anything else."""
    if not isinstance(node, ast.Call) or getattr(node.func, "id", None) != "timedelta":
        return None
    mult = {"weeks": 604800, "days": 86400, "hours": 3600, "minutes": 60, "seconds": 1, "microseconds": 1e-6}
    total = 0.0
    for kw in node.keywords:
        total += mult[kw.arg] * ast.literal_eval(kw.value)
    for i, a in enumerate(node.args):  # timedelta(days, seconds, ...)
        total += [86400, 1, 1e-6][i] * ast.literal_eval(a)
    return int(total)


def window_name(seconds: int | None) -> str:
    if seconds is None:
        return "continuous"
    for unit, s in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds % s == 0:
            return f"{seconds // s}{unit}"
    return f"{seconds}s"


@dataclass
class Feature:
    kind: str                     # aggregate | attribute | calculation
    name: str
    dtype: str | None = None
    input_column: str | None = None
    function: str | None = None   # sum, mean, count, last_distinct(10), ...
    function_args: dict = field(default_factory=dict)
    window_s: int | None = None
    window_series: str | None = None
    expr: str | None = None


@dataclass
class FeatureView:
    name: str
    kind: str                     # batch | stream | realtime
    file: str
    entities: list[str]
    sources: list[str]
    source_exprs: list[str]
    mode: str | None
    aggregation_interval_s: int | None
    batch_schedule_s: int | None
    ttl_s: int | None
    stream_processing_mode: str | None
    leading_edge: str | None
    timestamp_field: str | None
    online: bool | None
    offline: bool | None
    features: list[Feature]
    body_source: str | None
    body_shape: dict
    options: dict


def _kw(call: ast.Call) -> dict[str, ast.AST]:
    return {k.arg: k.value for k in call.keywords if k.arg}


def _const(node):
    try:
        return ast.literal_eval(node)
    except Exception:
        return None


def _field(node: ast.AST) -> tuple[str | None, str | None]:
    """Field('amt', Float64) -> ('amt', 'Float64')"""
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Field":
        name = _const(node.args[0])
        dtype = ast.unparse(node.args[1]) if len(node.args) > 1 else None
        return name, dtype
    return None, None


def _resolve_list(node: ast.AST, module_assigns: dict[str, ast.AST]) -> list[ast.AST]:
    if isinstance(node, ast.Name) and node.id in module_assigns:
        node = module_assigns[node.id]
    if isinstance(node, ast.List):
        return list(node.elts)
    return []


def _parse_features(nodes: list[ast.AST], interval_s: int | None, kind: str) -> list[Feature]:
    out = []
    for n in nodes:
        if not isinstance(n, ast.Call):
            out.append(Feature(kind="unparsed", name=ast.unparse(n)))
            continue
        fname = getattr(n.func, "id", None)
        kw = _kw(n)
        if fname == "Aggregate":
            col, dtype = _field(kw.get("input_column"))
            fn_node = kw.get("function")
            fn_args = {}
            if isinstance(fn_node, ast.Call):
                fn = getattr(fn_node.func, "id", ast.unparse(fn_node.func))
                fn_args = {k.arg: _const(k.value) for k in fn_node.keywords}
                if fn_node.args:
                    fn_args["n"] = _const(fn_node.args[0])
            else:
                fn = _const(fn_node)
            tw = kw.get("time_window")
            win = td_seconds(tw)
            series = None if win is not None else (ast.unparse(tw) if tw is not None else None)
            explicit = _const(kw["name"]) if "name" in kw else None
            # Tecton's default name: <column>_<function>_<window>_<interval|continuous>
            fn_label = fn if not fn_args else fn + "".join(f"_{v}" for v in fn_args.values() if v is not None)
            fn_label = re.sub(r"[^a-z0-9_]", "", fn_label.replace(".", "_"))
            interval = window_name(interval_s) if interval_s else "continuous"
            default = f"{col}_{fn_label}_{window_name(win) if win else 'series'}_{interval}"
            out.append(Feature(kind="aggregate", name=explicit or default, dtype=dtype, input_column=col,
                               function=fn, function_args=fn_args, window_s=win, window_series=series))
        elif fname == "Attribute":
            out.append(Feature(kind="attribute", name=_const(n.args[0]),
                               dtype=ast.unparse(n.args[1]) if len(n.args) > 1 else None))
        elif fname == "Calculation":
            out.append(Feature(kind="calculation", name=_const(kw.get("name")), expr=_const(kw.get("expr"))))
        else:
            out.append(Feature(kind="unparsed", name=ast.unparse(n)))
    return out


def body_shape(fn: ast.FunctionDef | None) -> dict:
    """Recognise the transform bodies code can convert on its own.

    select:     return src[['a', 'b']]
    constant:   df = src[[...]].copy(); df['transaction'] = 1; return df
    anything else is 'custom' and goes to the model.
    """
    if fn is None:
        return {"shape": "none"}
    stmts = [s for s in fn.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
    def cols(node):
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.List):
            return [_const(e) for e in node.slice.elts]
        return None
    if len(stmts) == 1 and isinstance(stmts[0], ast.Return):
        c = cols(stmts[0].value)
        if c:
            return {"shape": "select", "columns": c}
    if len(stmts) == 3 and isinstance(stmts[0], ast.Assign) and isinstance(stmts[1], ast.Assign) \
            and isinstance(stmts[2], ast.Return):
        base = stmts[0].value
        if isinstance(base, ast.Call) and getattr(base.func, "attr", None) == "copy":
            base = base.func.value
        c = cols(base)
        tgt = stmts[1].targets[0]
        if c and isinstance(tgt, ast.Subscript) and isinstance(stmts[1].value, ast.Constant):
            return {"shape": "constant", "columns": c, "constant_column": _const(tgt.slice),
                    "constant_value": stmts[1].value.value}
    return {"shape": "custom"}


def parse_repo(root: Path) -> dict:
    root = Path(root)
    entities, sources, views = {}, {}, []
    for path in sorted(root.rglob("*.py")):
        if "tests" in path.parts:
            continue
        rel = str(path.relative_to(root))
        src = path.read_text()
        tree = ast.parse(src)
        assigns = {t.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                   for t in node.targets if isinstance(t, ast.Name)}
        # entities and sources
        for name, value in assigns.items():
            if not isinstance(value, ast.Call):
                continue
            ctor = getattr(value.func, "id", None)
            kw = _kw(value)
            if ctor == "Entity":
                keys = [_field(k)[0] for k in _resolve_list(kw.get("join_keys"), assigns)]
                entities[name] = {"name": _const(kw.get("name")), "join_keys": keys, "file": rel}
            elif ctor in ("BatchSource", "StreamSource"):
                cfg = kw.get("batch_config")
                if isinstance(cfg, ast.Name):
                    cfg = assigns.get(cfg.id)
                ck = _kw(cfg) if isinstance(cfg, ast.Call) else {}
                sources[name] = {"name": _const(kw.get("name")), "type": ctor, "file": rel,
                                 "uri": _const(ck.get("uri")), "timestamp_field": _const(ck.get("timestamp_field"))}
        # feature views
        for node in tree.body:
            call, fn = None, None
            if isinstance(node, ast.FunctionDef):
                for d in node.decorator_list:
                    if isinstance(d, ast.Call) and getattr(d.func, "id", None) in VIEW_DECORATORS:
                        call, fn = d, node
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                    and getattr(node.value.func, "id", None) in VIEW_CALLS:
                call = node.value
            if call is None:
                continue
            ctor = getattr(call.func, "id")
            kind = "batch" if "batch" in ctor.lower() else "stream" if "stream" in ctor.lower() else "realtime"
            kw = _kw(call)
            src_nodes = kw.get("sources") or ([kw["source"]] if "source" in kw else [])
            src_list = _resolve_list(src_nodes, assigns) if not isinstance(src_nodes, list) else src_nodes
            src_exprs = [ast.unparse(s) for s in src_list]
            src_names = [re.match(r"[A-Za-z_]\w*", e).group(0) for e in src_exprs]
            interval = td_seconds(kw.get("aggregation_interval"))
            feats = _parse_features(_resolve_list(kw.get("features"), assigns), interval, kind)
            name = _const(kw.get("name")) or (fn.name if fn else node.targets[0].id)
            opts = {k: ast.unparse(v) for k, v in kw.items()
                    if k in ("incremental_backfills", "environments", "feature_start_time")}
            views.append(FeatureView(
                name=name, kind=kind, file=rel,
                entities=[ast.unparse(e) for e in _resolve_list(kw.get("entities"), assigns)],
                sources=src_names, source_exprs=src_exprs, mode=_const(kw.get("mode")),
                aggregation_interval_s=interval, batch_schedule_s=td_seconds(kw.get("batch_schedule")),
                ttl_s=td_seconds(kw.get("ttl")),
                stream_processing_mode=ast.unparse(kw["stream_processing_mode"]) if "stream_processing_mode" in kw else None,
                leading_edge=ast.unparse(kw["aggregation_leading_edge"]) if "aggregation_leading_edge" in kw else None,
                timestamp_field=_const(kw.get("timestamp_field")),
                online=_const(kw.get("online")), offline=_const(kw.get("offline")),
                features=feats, body_source=ast.get_source_segment(src, fn) if fn else None,
                body_shape=body_shape(fn), options=opts,
            ))
    return {"entities": entities, "sources": sources, "views": [asdict(v) for v in views]}
