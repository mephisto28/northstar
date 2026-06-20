# Northstar CLI tools

Three entrypoints. All flags are uniform:
`--start YYYY-MM-DD --end YYYY-MM-DD`. Data root is read from `NORTHSTAR_DATA_ROOT`
(defaults to `/mnt/nvme03/northstar`) and can be overridden via `--data-root`.

```bash
# 1. Backfill the OFI impact derived dataset for an interval.
uv run apps/batch/derive.py --name stock.1d.ofi_impact --version 1.0 \
    --start 2024-01-02 --end 2024-12-31

# 2. Run the OFI gap factor on intraday minute bars.
uv run apps/batch/run_factor.py --name ofi_expectation_gap --version 1.0 \
    --start 2024-04-01 --end 2024-04-30

# 3. Evaluate the factor against forward returns.
uv run apps/batch/evaluate.py --factor ofi_expectation_gap --version 1.0 \
    --start 2024-04-01 --end 2024-04-30
```

`apps/devtools/seed_fixtures.py` writes a synthetic minute-bar dataset for
the demo universe so the walkthrough runs end-to-end on a clean machine.
