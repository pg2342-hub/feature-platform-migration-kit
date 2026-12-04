"""Translate the custom Tecton transforms code can't map, then check every answer in code.

One request per view. The shared instructions and the generated Chalk module go
in a cached system prompt; only the Tecton source changes per request. Final runs
go through the Message Batches API (half price); --sync is for a single quick try.
"""
from __future__ import annotations

import ast
import json
import re
import time
from pathlib import Path

MODEL = "claude-opus-5-5"

RULES = """You convert one Tecton feature view into Chalk (chalkpy) Python.

You are given the Chalk module that code already generated (feature classes
Transaction, User, Merchant, UserMerchant and helper module `rt`), and one Tecton
feature view's source. Write the Chalk version of that view.

Reply with exactly one ```python block containing:
1. A comment line `# FIELDS <Class>` followed by one line per new feature field,
   indented 4 spaces, named <view_name>__<feature_name> with a Python type,
   e.g. `    user_age__user_age: int | None`. Use User for user-keyed views.
   Request-time inputs the view needs (e.g. a request timestamp, lat/long) are
   fields on Transaction; list them under `# FIELDS Transaction` if missing.
2. A comment line `# RESOLVER`, then one function decorated with @online and named
   exactly <view_name>. Its parameters are Chalk features (e.g. `dob: User.user_date_of_birth__user_date_of_birth`,
   `txns: User.transactions[Transaction.merchant, Transaction.timestamp]`,
   `now: User.ts`). Return a single feature value, or Class(**{...}) with
   Features[...] for several outputs.

Rules:
- Keep Tecton's meaning exactly, including time semantics: batch views are
  computed once per batch_schedule run and served until the next run; use
  rt.in_window(df, 'timestamp', now, window, interval) for windows and
  _frame(txns) to turn a Chalk DataFrame into pandas.
- Name inputs with this vocabulary, so tests can call your resolver:
  * request-time fields (Tecton RequestSource columns): Transaction.request_<column>
  * columns of the users table (dob, cc_num, lat, long, signup_timestamp): User.users__<column>
    (a second user, e.g. a recipient, is Transaction.recipient_users__<column>)
  * another view's feature: User.<view_name>__<feature_name>
  * the user's transactions: User.transactions[Transaction.<col>, ...]; request time: User.ts
  Declare any of these that are missing under # FIELDS.
- Request-time realtime views return Transaction.<view_name>__<feature> features;
  views keyed by user return User.<view_name>__<feature> features.
- Use only the standard library, pandas (rt.pd), numpy (rt.np) and math. No haversine package:
  write the formula (mean Earth radius 6371.0088 km, as haversine 2.x uses).
- If Tecton's definition looks wrong (for example a count that was meant to be a
  sum), keep Tecton's behaviour and add a comment starting `# CHECK:` saying why.
- No prose outside the code block."""


def build_requests(views: list[dict], module_src: str) -> list[dict]:
    system = [{"type": "text", "text": RULES},
              {"type": "text", "text": "Generated Chalk module:\n```python\n" + module_src + "\n```",
               "cache_control": {"type": "ephemeral"}}]
    reqs = []
    for v in views:
        user = (f"View name: {v['name']}\nKind: {v['kind']} (mode={v['mode']}, batch_schedule_s={v['batch_schedule_s']}, "
                f"ttl_s={v['ttl_s']}, aggregation_interval_s={v['aggregation_interval_s']})\n"
                f"Sources: {', '.join(v['source_exprs'])}\nEntities: {', '.join(v['entities'])}\n"
                f"Features: {json.dumps([{k: f[k] for k in ('kind', 'name', 'dtype', 'function', 'window_s')} for f in v['features']])}\n\n"
                f"Tecton source ({v['file']}):\n```python\n{v['_file_source']}\n```")
        reqs.append({"custom_id": v["name"], "params": {
            "model": MODEL, "max_tokens": 16000, "system": system,
            "output_config": {"effort": "high"},
            "messages": [{"role": "user", "content": user}]}})
    return reqs


def run(reqs: list[dict], sync: bool = False) -> dict[str, dict]:
    import anthropic
    client = anthropic.Anthropic()
    out = {}
    if sync:
        for r in reqs:
            t0 = time.time()
            msg = client.messages.create(**r["params"])
            out[r["custom_id"]] = _record(msg, time.time() - t0)
        return out
    batch = client.messages.batches.create(requests=reqs)
    while client.messages.batches.retrieve(batch.id).processing_status != "ended":
        time.sleep(20)
    for res in client.messages.batches.results(batch.id):
        if res.result.type == "succeeded":
            out[res.custom_id] = _record(res.result.message, None)
        else:
            out[res.custom_id] = {"error": res.result.type}
    return out


def _record(msg, seconds) -> dict:
    text = "".join(b.text for b in msg.content if b.type == "text")
    u = msg.usage
    return {"text": text, "stop_reason": msg.stop_reason, "seconds": seconds,
            "usage": {"input": u.input_tokens, "output": u.output_tokens,
                      "cache_read": u.cache_read_input_tokens or 0,
                      "cache_write": u.cache_creation_input_tokens or 0}}


def cost_usd(usage: dict, batch: bool) -> float:
    # claude-opus-5-5: $4 in, $20 out per MTok; cache read $0.20; cache write 1.25x input
    c = (usage["input"] * 4 + usage["output"] * 20 + usage["cache_read"] * 0.2 + usage["cache_write"] * 5) / 1e6
    return c * (0.5 if batch else 1.0)


def parse_answer(view_name: str, text: str) -> dict:
    """Pull fields and the resolver out of the reply and check its shape in code."""
    m = re.search(r"```python\n(.*?)```", text, re.S)
    if not m:
        raise ValueError("no python block")
    code = m.group(1)
    if "# RESOLVER" not in code:
        raise ValueError("no # RESOLVER marker")
    head, resolver = code.split("# RESOLVER", 1)
    fields: dict[str, list[str]] = {}
    cls = None
    for line in head.splitlines():
        h = re.match(r"\s*# FIELDS (\w+)", line)
        if h:
            cls = h.group(1); fields.setdefault(cls, []); continue
        if cls and re.match(r"\s{4}\w+\s*:", line):
            fields[cls].append(line.rstrip())
    tree = ast.parse(resolver)
    fns = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if len(fns) != 1 or fns[0].name != view_name:
        raise ValueError(f"expected one function named {view_name}")
    if not any(getattr(d, "id", None) == "online" for d in fns[0].decorator_list):
        raise ValueError("resolver is not decorated with @online")
    banned = {"haversine", "requests", "os", "subprocess"}
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            names = {a.name.split(".")[0] for a in n.names} | ({n.module.split(".")[0]} if getattr(n, "module", None) else set())
            if names & banned:
                raise ValueError(f"uses a banned import: {names & banned}")
    # a CHECK comment runs on over the following comment lines
    checks = [" ".join(re.sub(r"\s*#\s?", " ", m).split())
              for m in re.findall(r"# CHECK:(.*(?:\n[ \t]*#(?! CHECK:).*)*)", code)]
    return {"fields": fields, "resolver": resolver.strip() + "\n", "checks": checks}


def splice(module_src: str, answers: dict[str, dict]) -> str:
    """Add model-written fields to their classes and append the resolvers."""
    src = module_src
    for name, a in answers.items():
        for cls, lines in a["fields"].items():
            marker = f"\n\n@features\nclass {cls}:\n"
            i = src.find(marker)
            if i < 0:
                raise ValueError(f"{name}: unknown class {cls}")
            # insert after the class body's first line block (before the next blank-line-separated block)
            j = src.find("\n\n\n", i + len(marker))
            existing = src[i:j]
            add = "\n".join(l for l in lines if l.strip().split(":")[0] not in existing)
            if add:
                src = src[:j] + "\n" + add + src[j:]
        src += f"\n\n# --- {name}: translated by {MODEL}, checked in code ---\n" + a["resolver"]
    return src
