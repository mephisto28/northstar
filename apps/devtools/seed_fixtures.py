#!/usr/bin/env python
"""Seed deterministic synthetic minute-bar fixtures for the demo walkthrough.

Writes local demo parquet files under
``{data_root}/01_Raw/03_Intraday/1m/quotation/{date}.parquet`` for the demo
universe + a transitional ``01_Raw/01_Daily/quotation`` summary. Production
daily assets are database-backed; this script exists to keep the local e2e
fixture self-contained.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

_HERE = __file__
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(_HERE), "..", ".."))
_SRC = os.path.join(_PROJECT_ROOT, "src")
for p in (_PROJECT_ROOT, _SRC):
    if p not in sys.path:
        sys.path.insert(0, p)

from apps._bootstrap import DEMO_INSTRUMENTS, bootstrap
from northstar.core.domain import DatasetKey, Frequency


def _seed_for(instrument: str, d: date) -> int:
    return abs(hash((instrument, d.toordinal()))) % (2**31 - 1)


def _gen_day(instrument: str, d: date, grid: np.ndarray) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(_seed_for(instrument, d))
    n = grid.size
    log_ret = rng.normal(0.0, 0.001, size=n)
    close = 10.0 * np.exp(np.cumsum(log_ret))
    open_ = np.empty(n, dtype=np.float64)
    open_[0] = close[0] * (1.0 + rng.normal(0.0, 0.0005))
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.0005, size=n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.0005, size=n)))
    volume = rng.gamma(shape=2.0, scale=5000.0, size=n)
    amount = volume * close
    bid1 = close * (1.0 - 0.0002)
    ask1 = close * (1.0 + 0.0002)
    return {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "amount": amount,
        "cum_volume": np.cumsum(volume),
        "cum_amount": np.cumsum(amount),
        "mid_price": (bid1 + ask1) * 0.5,
        "bid1": bid1,
        "ask1": ask1,
        "bid1Volume": rng.gamma(shape=2.0, scale=1000.0, size=n),
        "ask1Volume": rng.gamma(shape=2.0, scale=1000.0, size=n),
    }


_M1_FIELDS = (
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "cum_volume",
    "cum_amount",
    "mid_price",
    "bid1",
    "ask1",
    "bid1Volume",
    "ask1Volume",
)


def seed_minute_bars(
    *,
    start: date,
    end: date,
    data_root: str | None = None,
    instruments: tuple[str, ...] = DEMO_INSTRUMENTS,
) -> list[Path]:
    ctx = bootstrap(data_root=data_root)
    out_paths: list[Path] = []
    for d in ctx.calendar.sessions_between(start, end):
        grid = ctx.calendar.intraday_grid(d, freq=Frequency.M1)
        ts_repeated = np.repeat(grid, len(instruments))
        inst_tiled = np.tile(np.asarray(instruments, dtype=object), grid.size)
        cols: dict[str, pa.Array] = {
            "datetime": pa.array(ts_repeated),
            "instrument": pa.array(inst_tiled.tolist(), type=pa.string()),
        }
        per_field: dict[str, list[np.ndarray]] = {f: [] for f in _M1_FIELDS}
        for inst in instruments:
            day = _gen_day(inst, d, grid)
            for f, arr in day.items():
                per_field[f].append(arr)
        for f, parts in per_field.items():
            stacked = np.column_stack(parts).reshape(-1)
            cols[f] = pa.array(stacked, type=pa.float64())
        table = pa.table(cols)
        path = ctx.data_root.raw_intraday(DatasetKey("stock.1m.quotation"), d)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        pq.write_table(table, tmp, compression="zstd")
        os.replace(tmp, path)
        out_paths.append(path)
        _write_daily(ctx, d, instruments, per_field)
    return out_paths


def _write_daily(
    ctx: object,
    d: date,
    instruments: tuple[str, ...],
    per_field: dict[str, list[np.ndarray]],
) -> None:
    n = len(instruments)
    ts = np.array([np.datetime64(datetime.combine(d, datetime.min.time()), "ns")] * n)
    open_ = np.array([per_field["open"][i][0] for i in range(n)])
    high = np.array([per_field["high"][i].max() for i in range(n)])
    low = np.array([per_field["low"][i].min() for i in range(n)])
    close = np.array([per_field["close"][i][-1] for i in range(n)])
    volume = np.array([per_field["volume"][i].sum() for i in range(n)])
    amount = np.array([per_field["amount"][i].sum() for i in range(n)])
    table = pa.table(
        {
            "datetime": pa.array(ts),
            "instrument": pa.array(list(instruments), type=pa.string()),
            "open": pa.array(open_, type=pa.float64()),
            "high": pa.array(high, type=pa.float64()),
            "low": pa.array(low, type=pa.float64()),
            "close": pa.array(close, type=pa.float64()),
            "volume": pa.array(volume, type=pa.float64()),
            "amount": pa.array(amount, type=pa.float64()),
        }
    )
    path = ctx.data_root.raw_daily(DatasetKey("stock.1d.quotation"), d)  # type: ignore[attr-defined]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, path)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--data-root", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    paths = seed_minute_bars(start=args.start, end=args.end, data_root=args.data_root)
    print(f"seeded {len(paths)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
