#!/usr/bin/env python
"""Backfill a derived dataset over a date range.

Usage::

    uv run apps/batch/derive.py --name stock.1d.ofi_impact --version 1.0 \\
        --start 2024-01-02 --end 2024-12-31 [--force] [--data-root /tmp/ns]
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
from northstar.derived.ofi_impact import compute_ofi_impact
from northstar.derived.runner import DerivedRunner
from northstar.registry.manifest import DerivedManifest

REGISTRY: dict[str, DerivedManifest] = {
    "stock.1d.ofi_impact": compute_ofi_impact,
}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--data-root", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    manifest = REGISTRY.get(args.name)
    if manifest is None:
        print(f"unknown derived: {args.name}", file=sys.stderr)
        return 2
    if manifest.version != args.version:
        print(
            f"version mismatch: requested {args.version}, registered {manifest.version}",
            file=sys.stderr,
        )
        return 2
    ctx = bootstrap(data_root=args.data_root, derived_versions={manifest.name: args.version})
    with make_registry_writer(ctx) as writer:
        runner = DerivedRunner(
            loader=ctx.loader,
            sink=ctx.derived_sink,
            calendar=ctx.calendar,
            universe=ctx.universe,
            registry=writer,
            paths=ctx.data_root,
            file_hasher=ctx.file_hasher,
            run_id=ctx.run_id,
        )
        results = runner.run(manifest, start=args.start, end=args.end, force=args.force)
    n_ok = sum(1 for r in results if r.status == "ok")
    n_fail = sum(1 for r in results if r.status == "failed")
    print(
        f"derive {manifest.name}@{manifest.version} "
        f"ok={n_ok} failed={n_fail} skipped={len(results) - n_ok - n_fail}"
    )
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
