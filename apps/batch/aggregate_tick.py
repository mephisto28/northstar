#!/usr/bin/env python
"""Aggregate raw tick into intraday bars over a date range.

Usage::

    uv run apps/batch/aggregate_tick.py --name stock.1m.quotation --version 1.1 \\
        --start 2024-08-09 --end 2024-08-09 [--legacy] [--force] [--data-root /tmp/ns]

``--legacy`` reads the flat ``01_Raw/01_Tick/{YYYYmmdd}.parquet`` vendor layout
in place instead of the standard ``01_Raw/02_Tick/{dataset}/{YYYY-MM-DD}``.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date

_HERE = __file__
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(_HERE), "..", ".."))
_SRC = os.path.join(_PROJECT_ROOT, "src")
for p in (_PROJECT_ROOT, _SRC):
    if p not in sys.path:
        sys.path.insert(0, p)

from apps._bootstrap import bootstrap, make_registry_writer
from northstar.derived.intraday_runner import IntradayDerivedRunner
from northstar.derived.tick_to_1m import compute_tick_to_1m
from northstar.registry.manifest import IntradayDerivedManifest

REGISTRY: dict[str, IntradayDerivedManifest] = {
    "stock.1m.quotation": compute_tick_to_1m,
}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--legacy", action="store_true", help="read flat vendor tick layout")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--data-root", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    manifest = REGISTRY.get(args.name)
    if manifest is None:
        print(f"unknown intraday derived: {args.name}", file=sys.stderr)
        return 2
    if manifest.version != args.version:
        print(
            f"version mismatch: requested {args.version}, registered {manifest.version}",
            file=sys.stderr,
        )
        return 2
    ctx = bootstrap(data_root=args.data_root, tick_legacy=args.legacy)
    with make_registry_writer(ctx) as writer:
        runner = IntradayDerivedRunner(
            tick_loader=ctx.tick_loader,
            sink=ctx.intraday_sink,
            calendar=ctx.calendar,
            registry=writer,
            artifacts=ctx.data_root,
            file_hasher=ctx.file_hasher,
            run_id=ctx.run_id,
        )
        results = runner.run(manifest, start=args.start, end=args.end, force=args.force)
    n_ok = sum(1 for r in results if r.status == "ok")
    n_fail = sum(1 for r in results if r.status == "failed")
    print(
        f"aggregate_tick {manifest.name}@{manifest.version} "
        f"ok={n_ok} failed={n_fail} skipped={len(results) - n_ok - n_fail}"
    )
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
