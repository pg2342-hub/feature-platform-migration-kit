"""Build docs/index.html from results/summary.json and results/inventory.json (house demo-page layout)."""
from __future__ import annotations

import html
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "feature-platform-migration-kit"
CSS = (ROOT / "scripts" / "_starter_css.txt").read_text()
e = html.escape

PAGE_CSS = """
.scroll{overflow-x:auto;max-width:100%;min-width:0}
.point{overflow-wrap:anywhere}
.tx code{overflow-wrap:anywhere}
@media (max-width:640px){.hv{display:none}.tiebox{padding:0 12px 8px}}
.tiebox{padding:0 24px 8px}.tiebox table{width:100%}.tiebox td code{font:400 13px/1.35 var(--mono);overflow-wrap:anywhere}
.ties{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:0;border-top:1px solid var(--rule-soft)}
.tie{display:grid;grid-template-columns:14px minmax(0,1fr) auto;gap:10px;align-items:center;padding:11px 24px;border-bottom:1px solid var(--rule-soft);font-size:14px}
.tie i{width:12px;height:12px;border-radius:3px;background:var(--green)}
.tie.brk i{background:var(--paper);border:1.5px solid var(--ink)}
.tie code{font:400 12.5px/1.35 var(--mono);overflow-wrap:anywhere}
.tie span{font:400 12px/1 var(--mono);color:var(--ink-2);white-space:nowrap}
.big{display:flex;flex-wrap:wrap;gap:10px 40px;padding:20px 24px;align-items:baseline}
.big div b{display:block;font:300 44px/1 var(--serif)}
.big div span{display:block;color:var(--ink-2);font-size:13px;margin-top:6px;max-width:15em}
.grid26{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px;margin:8px 0 6px}
.vw{display:block;width:100%;border:1px solid var(--rule);border-radius:12px;padding:12px 14px;background:#f7f7f5;font-size:13px;cursor:pointer;text-align:left;color:var(--ink);font-family:var(--sans)}
.vw b{display:block;font:400 12.5px/1.35 var(--mono);overflow-wrap:anywhere;margin-bottom:6px}
.vw.code{background:var(--green-wash);border-color:var(--green-wash)}
.vw.model{background:var(--paper)}
.vw.person{background:var(--paper);border-style:dashed}
.vw[hidden]{display:none}
.vw.sel{outline:2px solid var(--ink)}
.detail{overflow-wrap:anywhere;border:1px solid var(--rule);border-radius:16px;padding:18px 22px;margin-top:12px;font-size:15px;background:#f7f7f5}
.detail h3{margin:0 0 6px;font:300 22px/1.2 var(--serif)}
.detail ul{margin:6px 0 0;padding-left:20px}
.bars{width:100%;height:auto;display:block;margin-top:8px}
.bars text{font-family:var(--sans);font-size:13px;fill:var(--ink)}
.bars .lab{fill:var(--ink-2)}
.flag{border:1px solid var(--ink);border-radius:16px;padding:16px 20px;margin:10px 0;font-size:15px}
.flag code{font:400 13px/1.4 var(--mono)}
"""


def pct(x):
    return "n/a" if x is None else f"{round(100 * x)}%"


def main():
    s = json.loads((ROOT / "results" / "summary.json").read_text())
    inv = json.loads((ROOT / "results" / "inventory.json").read_text())["views"]
    p = s.get("parity")
    shipped = set(s.get("translated_and_shipped", []))

    # ---- result card: tie status per feature in the fraud service, both modes
    rows, ties, total = [], 0, 0
    if p:
        for col, v in p["tecton_compat"].items():
            view, feat = col.split("__", 1)
            fv = p["fresh"].get(col, {})
            total += 1
            if "rows" not in v:
                rows.append(f'<tr><td><code>{e(feat)}</code></td><td class="n hv">{e(view)}</td><td class="v bad" colspan="2">Not converted</td></tr>')
                continue
            okc, okf = v["match"] == v["rows"], fv.get("match") == fv.get("rows")
            ties += okc and okf
            rows.append(f'<tr><td><code>{e(feat)}</code></td><td class="n hv">{e(view)}</td>'
                        f'<td class="v {"ok" if okc else "bad"}">{v["match"]} of {v["rows"]}</td>'
                        f'<td class="v {"ok" if okf else "bad"}">{fv.get("match")} of {fv.get("rows")}</td></tr>')
    d = p["data"] if p else {}
    tie_line = (f"<b>{ties} of {total}</b> features tie on {d.get('scored_events', 0):,} scored transactions, "
                "in both modes") if p else "Parity has not run yet."

    # ---- routing board (signature visual)
    def card(v):
        r = v["route"]
        status = {"code": "Converted by code", "model": "Translated by the model" + (", all checks passed" if v["name"] in shipped else ", not shipped yet"),
                  "person": "Needs a person"}[r]
        notes = v["notes"] + v["checks"]
        detail = "".join(f"<li>{e(n)}</li>" for n in notes) or "<li>Nothing to decide.</li>"
        return (f'<button type="button" class="vw {r}" data-r="{r}" data-d="{e(json.dumps({"n": v["name"], "s": status, "k": v["kind"], "f": v["file"], "h": detail}))}">'
                f'<b>{e(v["name"])}</b>{e(v["kind"])} view, {(str(len(v["features"])) + " feature" + ("s" if len(v["features"]) != 1 else "")) if v["features"] else "features built in a loop"}<br>{e(status)}</button>')
    counts = {r: sum(v["route"] == r for v in inv) for r in ("code", "model", "person")}
    board = "".join(card(v) for v in inv)

    # ---- freshness bars
    fr = p["freshness"] if p else None
    bars = ""
    if fr:
        items = [("Fraud", fr["fraud"]), ("Not fraud", fr["legit"])]
        w = 560
        parts = []
        for i, (lab, g) in enumerate(items):
            y = 18 + i * 54
            share = g["share_with_unseen_same_day_txns"] or 0
            parts.append(f'<text class="lab" x="0" y="{y}">{lab} ({g["events"]} transactions)</text>')
            parts.append(f'<rect x="0" y="{y + 8}" width="{w}" height="20" rx="4" fill="#f7f7f5" stroke="var(--rule)"/>')
            parts.append(f'<rect x="0" y="{y + 8}" width="{w * share:.1f}" height="20" rx="4" fill="{"var(--ink)" if i == 0 else "var(--green)"}"/>')
            parts.append(f'<text x="{min(w * share + 8, w - 40):.1f}" y="{y + 23}">{pct(share)}</text>')
        bars = f'<svg class="bars" viewBox="0 0 {w + 50} 120" role="img" aria-label="Share of scored transactions whose same-day history a daily tile cannot see">{"".join(parts)}</svg>'

    # ---- model runs table
    runs = s.get("model_runs", [])
    mrows = ""
    if runs:
        for name in sorted(runs[0]["views"]):
            vs = [r["views"].get(name, {}) for r in runs]
            passed = sum(bool(v.get("passed")) for v in vs)
            v0 = vs[0]
            c = v0.get("cases") or []
            sm = v0.get("smoke") or {}
            detail = ", ".join(x for x in [f"{sum(x['ok'] for x in c)}/{len(c)} test cases" if c else "",
                                           f"{sm.get('ok')}/{sm.get('calls')} real users" if sm else ""] if x)
            why = ""
            for i, v in enumerate(vs):
                if not v.get("passed"):
                    errs = [x.get("error") for x in (v.get("cases") or []) if x.get("error")] + \
                           [(v.get("smoke") or {}).get("first_error"), v.get("error")]
                    err = next((x for x in errs if x), "a test case returned the wrong value")
                    why = f"Run {i + 1}: {err}"
                    break
            res = f"{passed} of {len(vs)} runs passed" + (" (shipped)" if passed == len(vs) else " (goes to a person)")
            flags = " ".join(v0.get("flags") or [])
            mrows += (f'<tr><td class="tx"><code>{e(name)}</code>{f"<div class=ch>{e(flags)}</div>" if flags else ""}</td>'
                      f'<td class="v {"ok" if passed == len(vs) else "bad"}">{e(res)}<div class=ch>{e(why or "Run 1: " + detail)}</div></td></tr>')
        model_table = f'<div class="scroll"><table class="t"><thead><tr><th>View and the model\'s notes</th><th>Result</th></tr></thead><tbody>{mrows}</tbody></table></div>'
    else:
        model_table = '<p class="note">The model step has not run yet.</p>'

    defs = "".join(f'<div class="flag"><code>{e(n)}</code><br>{e(c)}</div>'
                   for n, cs in s["definition_checks"].items() for c in cs if "counts every" in c)
    lat = p["local_ms_per_call_p50"] if p else {}

    body = f"""<main>
<div class="head">
<h1>Feature platform migration kit</h1>
<p class="lead">Reads a Tecton feature repo without running it, rewrites each feature view as Chalk features and resolvers, and checks every converted value against an independent SQL reference on the same transactions. Runs here on Tecton's public fraud sample.</p>
</div>

<section class="verdict" aria-labelledby="verdict-h">
  <div class="vhead"><h2 id="verdict-h">Fraud feature service: Chalk values against the reference</h2><p>{tie_line}</p></div>
  <div class="scroll tiebox"><table class="t"><thead><tr><th>Feature</th><th class="hv">Tecton view</th><th>Tecton-compatible</th><th>Fresh</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
  <div class="legend"><span>Matching rows out of scored transactions. Tecton-compatible mode ends daily windows at the last full day, as Tecton serves them; fresh mode ends them at the request.</span></div>
</section>

<div class="layout">
<div class="content">
  <h2 id="why">Why it matters</h2>
  <p class="point">In a feature platform migration, a window that ends an hour early or a count that skips a row still returns a number, so nobody notices until model scores drift. The kit converts what code can convert, asks the model only for custom transforms, and compares each value with a reference before anything serves traffic. It also points out where the old definitions were already wrong or stale.</p>

  <h2 id="views">All {len(inv)} feature views</h2>
  <div class="seg" role="radiogroup" aria-label="Filter views">
    <button type="button" role="radio" aria-checked="true" data-r="all">All&nbsp; <span>{len(inv)}</span></button>
    <button type="button" role="radio" aria-checked="false" data-r="code">Code&nbsp; <span>{counts['code']}</span></button>
    <button type="button" role="radio" aria-checked="false" data-r="model">Model&nbsp; <span>{counts['model']}</span></button>
    <button type="button" role="radio" aria-checked="false" data-r="person">Person&nbsp; <span>{counts['person']}</span></button>
  </div>
  <div class="grid26">{board}</div>
  <div class="detail" id="vd"><h3>Select a view</h3><p>Each card shows who converts it and why. Select one for its notes.</p></div>

  <h2 id="fresh">What the daily tiles hide</h2>
  <p class="point">Tecton's batch counts arrive in daily tiles, so a transaction scored at 6 PM cannot see anything the same user did earlier that day. Converted to Chalk, the same feature can compute at request time. On the scored transactions, this is the share with earlier same-day activity that the tiled value missed (mean {fr['hours_stale_mean']:.1f} hours of the day unseen):</p>
  {bars}
  <p class="note">Fraud: {fr['fraud']['unseen_same_day_txns_mean']:.2f} unseen same-day transactions on average. Not fraud: {fr['legit']['unseen_same_day_txns_mean']:.2f}. The parity run checks both modes, so serving fresh values later means changing one setting.</p>

  <h2 id="defs">Definition checks</h2>
  <p class="point">Before converting, the kit reads each definition for logic that looks wrong. It keeps Tecton's behaviour and flags it for a person.</p>
  {defs}

  <h2 id="model">Custom transforms translated by the model</h2>
  <p class="point">Ten views have custom Python bodies. The model writes each Chalk resolver; code then checks its shape, runs Tecton's own test cases where they exist, and calls it for 20 real users. A view ships only if it passes on every run.</p>
  {model_table}
  <p class="note">Model cost for these runs: ${s.get('model_cost_usd', 0):.2f} (Batches API, cached prompt).</p>

  <h2 id="checks">Other checks</h2>
  <p class="point">Leakage probe: a $1,000,000,000 transaction added one second after each of {p['leakage']['events'] if p else 0} scored transactions changed <b>{p['leakage']['values_changed_by_future_txn'] if p else 'n/a'}</b> values. Local Python time per resolver call (median, not Chalk's production engine): {", ".join(f"{e(k)} {v} ms" for k, v in lat.items())}.</p>
  <p class="point">Limits. The reference states my reading of Tecton's window rules (README, assumptions 1 to 5), so a match shows the Chalk code follows those rules; the first days of a real shadow run check the rules against Tecton's own served values. Parity calls the resolvers as Python functions, not through Chalk's engine, and covers the 5 views (14 features) of the fraud feature service. The generated resolvers compute windows in pandas to mirror Tecton exactly; a production port would move them to Chalk's windowed features. The leakage probe covers {p['leakage']['events'] if p else 0} events on the user views.</p>
</div>

<aside class="side" aria-label="About this build">
  <nav aria-label="On this page"><a href="#why">Why it matters</a><a href="#views">All feature views</a><a href="#fresh">What the daily tiles hide</a><a href="#defs">Definition checks</a><a href="#model">Custom transforms</a><a href="#checks">Other checks</a></nav>
  <div><h3>Data</h3><p>Feature definitions: Tecton's public sample repo (tecton-ai/tecton-sample-repo, rift/fraud, pinned commit), read in place and not copied here. Transactions: Tecton's public fraud demo dataset (published for its tutorials, so treat it as demo data, not a bank's), {d.get('transactions', 0):,} transactions for {d.get('users', 0):,} users, {e(str(d.get('first', ''))[:10])} to {e(str(d.get('last', ''))[:10])}. Nothing was invented.</p></div>
  <div><h3>Run it yourself</h3><p>Python 3.13, AWS CLI for the public data.</p><pre>pip install -r requirements.txt
scripts/fetch_sources.sh
python scripts/run_all.py</pre></div>
  <div><a class="pill" href="https://github.com/pg2342-hub/{REPO}">Code on GitHub</a></div>
</aside>
</div>
</main>
<script>
const seg=[...document.querySelectorAll('.seg button')];
seg.forEach(b=>b.addEventListener('click',()=>{{
 seg.forEach(x=>x.setAttribute('aria-checked',String(x===b)));
 const r=b.dataset.r;document.querySelectorAll('.vw').forEach(v=>v.hidden=!(r==='all'||v.dataset.r===r));
}}));
document.querySelectorAll('.vw').forEach(v=>v.addEventListener('click',()=>{{
 document.querySelectorAll('.vw.sel').forEach(x=>x.classList.remove('sel'));v.classList.add('sel');
 const d=JSON.parse(v.dataset.d);
 document.getElementById('vd').innerHTML='<h3>'+d.n+'</h3><p>'+d.k+' view in <code>'+d.f+'</code>. '+d.s+'.</p><ul>'+d.h+'</ul>';
}}));
</script>"""
    desc = (f"Tecton to Chalk: {ties} of {total} fraud features tie on {d.get('scored_events', 0):,} real scored transactions."
            if p else "Tecton to Chalk feature migration kit.")
    page = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f"<title>Feature platform migration kit</title>\n<meta name=\"description\" content=\"{e(desc)}\">\n"
            f"<style>\n{CSS}\n{PAGE_CSS}</style></head><body>{body}</body></html>\n")
    out = ROOT / "docs" / "index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page)
    (ROOT / "docs" / ".nojekyll").write_text("")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "demo_chrome.py"), str(out), "--repo", REPO], check=True)


if __name__ == "__main__":
    main()
