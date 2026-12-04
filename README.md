# feature-platform-migration-kit

Demo page: https://pranavgudise.dev/feature-platform-migration-kit/

[![ci](https://github.com/pg2342-hub/feature-platform-migration-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/pg2342-hub/feature-platform-migration-kit/actions/workflows/ci.yml)

Moves Tecton feature definitions to Chalk and proves the converted features return the same values.

It reads a Tecton feature repo with Python's `ast` (Tecton can't import its own definitions without a cluster), sorts every feature view into three groups, and converts them:

- **Code** converts what means the same thing in both systems: windowed aggregations, attributes, and realtime `Calculation` expressions. These become Chalk `@features` classes and `@online` resolvers, plus Chalk SQL resolvers for profile tables.
- **The model** (Claude, through the Batches API with a cached prompt) translates custom Python transform bodies. Code then checks each answer: its shape, imports, Tecton's own test cases where they exist, and calls for 20 real users. A translation ships only if it passes on every run.
- **A person** decides anything where Chalk would give a different number on purpose, such as approximate sketches, time-window series, or features built in a loop.

Then it scores real transactions through the generated resolvers and through an independent SQL reference (DuckDB) of Tecton's semantics, row by row, in two modes:

- **Tecton-compatible**: daily windows end at the last full day, as Tecton serves its tiles. This is the shadow-mode setting.
- **Fresh**: every window ends at the request time.

## Results

See `results/summary.json` and the demo page. CI reruns everything on every push, without API calls.

## Run it

```
pip install -r requirements.txt
scripts/fetch_sources.sh          # Tecton sample repo at a pinned commit + Tecton's public fraud demo data
pytest -q tests
python scripts/run_all.py         # uses saved model answers
python scripts/run_all.py --translate --runs 3   # asks the model again (needs ANTHROPIC_API_KEY)
python scripts/build_demo.py
```

## Reference assumptions

The SQL reference states Tecton's behaviour as five settings. Each is something to confirm against the customer's own Tecton output in the first days of shadow mode:

1. A value requested at time t uses events with timestamp < t (the scored event is not counted).
2. Continuous windows cover [t - W, t).
3. Tiled windows (`aggregation_interval` I) cover [floor(t, I) - W, floor(t, I)).
4. A daily batch view materialised for day D is visible from D+1d - 1us.
5. Nothing is served from before a view's `feature_start_time`, so parity only scores events whose 90-day history starts after 2022-05-01. A batch view emits no row for a user with no events in its window, so it serves null, not 0.

## Limits

- The reference encodes the assumptions above, so a match shows the generated Chalk code follows them. Shadow mode against Tecton's own served values is what confirms them.
- Parity calls the generated `@online` resolvers as Python functions; it does not deploy to Chalk or go through `ChalkClient`. It covers the fraud feature service (5 views, 14 features).
- Generated resolvers compute windows in pandas so they can mirror Tecton's tiles exactly. A production port would move them to Chalk windowed features.
- The generated module imports `math` and `datetime` for every resolver, so a model answer that forgets one of those imports still runs.

## Layout

```
fpmk/parse_tecton.py   read Tecton definitions without running them
fpmk/classify.py       route each view to code, the model, or a person; flag suspect definitions
fpmk/codegen_chalk.py  write Chalk features, resolvers and SQL resolvers
fpmk/translate.py      model translation (Batches API, cached prompt) and answer checks
fpmk/checks.py         Tecton's own test cases plus cases written from the definitions
fpmk/reference.py      independent DuckDB reference of Tecton's semantics
fpmk/parity.py         row-level comparison, freshness gap, leakage probe
generated/             the Chalk code the kit writes
results/               inventory, model runs, parity
```

Tecton's sample repo has no license file, so this repo reads it at a pinned commit and copies none of it.
