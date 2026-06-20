#!/usr/bin/env python
"""Run a factor over a date range."""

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
from northstar.context.builder import ContextBuilder
from northstar.execution.runner import BatchRunner
from northstar.factors.ofi_expectation_gap import ofi_expectation_gap
from northstar.registry.manifest import FactorManifest

REGISTRY: dict[str, FactorManifest] = {
    "ofi_expectation_gap": ofi_expectation_gap,
}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--name", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--start", required=True, type=date.fromisoformat)
    p.add_argument("--end", required=True, type=date.fromisoformat)
    p.add_argument("--data-root", default=None)
    p.add_argument("--derived-version", default="1.0",
                   help="derived version to load for upstream deps")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    manifest = REGISTRY.get(args.name)
    if manifest is None:
        print(f"unknown factor: {args.name}", file=sys.stderr)
        return 2
    if manifest.version != args.version:
        print(
            f"version mismatch: requested {args.version}, registered {manifest.version}",
            file=sys.stderr,
        )
        return 2

    derived_versions: dict[str, str] = {}
    for dep in manifest.daily_deps:
        namespace = ".".join(dep.key.split(".")[:3])
        derived_versions[namespace] = args.derived_version

    ctx = bootstrap(data_root=args.data_root, derived_versions=derived_versions)
    builder = ContextBuilder(loader=ctx.loader, sink=ctx.derived_sink, calendar=ctx.calendar)
    with make_registry_writer(ctx) as writer:
        runner = BatchRunner(
            loader=ctx.loader,
            context_builder=builder,
            calendar=ctx.calendar,
            registry=writer,
            paths=ctx.data_root,
            factor_sink=ctx.factor_sink,
            file_hasher=ctx.file_hasher,
            sink=ctx.derived_sink,
            run_id=ctx.run_id,
            shadow=True,
        )
        results = runner.run_factor(manifest, start=args.start, end=args.end, universe=ctx.universe)
    n_ok = sum(1 for r in results if r.status == "ok")
    n_skip = sum(1 for r in results if r.status == "skipped")
    n_fail = sum(1 for r in results if r.status == "failed")
    print(
        f"factor {manifest.name}@{manifest.version} "
        f"ok={n_ok} skipped={n_skip} failed={n_fail}"
    )
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
