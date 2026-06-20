#!/usr/bin/env python
"""Replay a failed run from a registry event.

MVP placeholder per ``001_mvp.md`` §6.M5 — only the happy path is exercised in
tests. The script accepts an event_id and prints what it would do to reproduce.
Full implementation is deferred to 002+.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pyarrow.parquet as pq

_HERE = __file__
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(_HERE), "..", ".."))
_SRC = os.path.join(_PROJECT_ROOT, "src")
for p in (_PROJECT_ROOT, _SRC):
    if p not in sys.path:
        sys.path.insert(0, p)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event-id", required=True)
    parser.add_argument("--events-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    files = sorted(args.events_dir.glob("*.parquet"))
    for f in files:
        t = pq.read_table(f)
        ids = t["event_id"].to_pylist()
        if args.event_id in ids:
            idx = ids.index(args.event_id)
            row = {col: t[col].to_pylist()[idx] for col in t.column_names}
            print("event matched:")
            for k, v in row.items():
                print(f"  {k}: {v}")
            print(
                "\nMVP placeholder: re-run with the original CLI invocation; the events\n"
                "file already records all inputs (content_hash + input_hashes)."
            )
            return 0
    print(f"event_id {args.event_id} not found", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
