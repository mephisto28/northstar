# Northstar — MVP

A minimal-yet-strict end-to-end implementation of the Northstar quant research
platform per `docs/exec-plans/001_mvp.md`.

## Quick start

```bash
# 0. Install (editable). uv is the canonical workflow.
uv sync --extra dev

# 1. Pick a data root for the demo run.
export NORTHSTAR_DATA_ROOT=/tmp/northstar-demo

# 2. Seed synthetic minute bars + daily summary for 2024-Jan .. 2024-Apr.
uv run python apps/devtools/seed_fixtures.py \
    --start 2024-01-02 --end 2024-04-30

# 3. Backfill the OFI impact derived dataset.
uv run python apps/batch/derive.py \
    --name stock.1d.ofi_impact --version 1.0 \
    --start 2024-01-02 --end 2024-04-30

# 4. Run the OFI gap factor.
uv run python apps/batch/run_factor.py \
    --name ofi_expectation_gap --version 1.0 \
    --start 2024-04-01 --end 2024-04-30

# 5. Evaluate.
uv run python apps/batch/evaluate.py \
    --factor ofi_expectation_gap --version 1.0 \
    --start 2024-04-01 --end 2024-04-30
```

After step 5 you'll find:

```
$NORTHSTAR_DATA_ROOT
├── raw/intraday/1m/quotation/YYYY-MM-DD.parquet
├── raw/daily/quotation/YYYY-MM-DD.parquet
├── derived/stock__1d__ofi_impact/v1.0/YYYY-MM-DD.parquet
├── factors/shadow/ofi_expectation_gap/v1.0/YYYY-MM-DD.parquet
├── evaluation/ofi_expectation_gap/summary/YYYY-MM-DD.parquet
└── registry/events/<run_id>.parquet
```

Every parquet file carries `content_hash`, `input_hashes`, `code_version`, and
`runner_id` in its schema metadata. Re-running the same CLI is bit-stable.

## Repository layout

| Path | Contents |
|---|---|
| `docs/architecture.md` | top-level architecture & invariants |
| `docs/core-design/` | per-module contracts (≤150 lines each) |
| `docs/exec-plans/001_mvp.md` | the MVP plan this implementation satisfies |
| `src/northstar/core/` | domain types (`DatasetKey`, `Calendar`, `DensePanel`, …) |
| `src/northstar/data/` | `SchemaRegistry`, `DataLoader` Protocol, validation, storage / sink Protocols |
| `src/northstar/derived/` | `@derived` decorator, runner, sink Protocols, OFI impact demo |
| `src/northstar/factors/` | `@factor` decorator, deps, OFI gap factor |
| `src/northstar/context/` | `ContextBuilder`, daily cache, `as_of` alignment |
| `src/northstar/execution/` | `BatchRunner`, Pipeline, Clock, DataSource |
| `src/northstar/evaluation/` | `FactorPanel`, IC, daily summary |
| `src/northstar/registry/` | manifests, append-only event writer, content hashing |
| `src/northstar/observability/` | structured loguru bindings |
| `adapters/storage/` | parquet implementation of every storage Protocol |
| `apps/batch/` | three CLIs: derive / run_factor / evaluate |
| `apps/devtools/` | fixture seeding, dep checking, replay placeholder |
| `tests/` | unit + e2e |

## Verifying the §9 acceptance checklist

```bash
# Test suite
uv run pytest -q

# Dependency direction (src/northstar must NOT import adapters)
uv run python apps/devtools/check_deps.py

# Reproducibility: re-running CLIs hits the same content_hash + values_hash.
uv run python apps/batch/run_factor.py --name ofi_expectation_gap --version 1.0 \
    --start 2024-04-01 --end 2024-04-30
```

## Module boundaries

* `src/northstar/` never imports `adapters/` or `apps/`. Storage paths,
  parquet writes, and file hashing are all expressed as Protocols in
  `northstar.data.storage` / `northstar.data.write_meta` and injected by
  `apps/_bootstrap.py`. `apps/devtools/check_deps.py` enforces this.
* Pandas does not appear inside `src/northstar/`; it is allowed in evaluation
  reports & CLI output only.
* Every dataset access goes through `DataLoader.load(DataRequest)`. There is no
  ad-hoc `open(...)` anywhere in `src/`.
* Calendars and intraday grids are produced by `core.Calendar`. No module
  builds its own trading-day axis.
