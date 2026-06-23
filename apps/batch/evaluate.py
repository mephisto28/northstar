#!/usr/bin/env python
"""Evaluate a factor over a date range.

Reads the factor's shadow parquet output + the daily close panel, builds a
``FactorPanel`` with horizon-1 forward returns, computes per-day IC summaries,
and writes them under ``04_Evaluation/{name}/summary/{date}.parquet``.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

_HERE = __file__
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(_HERE), "..", ".."))
_SRC = os.path.join(_PROJECT_ROOT, "src")
for p in (_PROJECT_ROOT, _SRC):
    if p not in sys.path:
        sys.path.insert(0, p)

from adapters.storage.parquet import _atomic_write_parquet
from apps._bootstrap import bootstrap
from northstar.core.domain import DatasetKey
from northstar.data.request import DataRequest
from northstar.evaluation.panel import build_factor_panel
from northstar.evaluation.summary import summarize_factor


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--factor", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--start", required=True, type=date.fromisoformat)
    p.add_argument("--end", required=True, type=date.fromisoformat)
    p.add_argument("--data-root", default=None)
    p.add_argument("--shadow", action="store_true", default=True)
    return p.parse_args(argv)


def _load_factor_panel(ctx, name: str, version: str, start: date, end: date, shadow: bool):
    from northstar.core.domain import Frequency
    from northstar.core.panel import PanelBlockDense
    from northstar.core.timeaxis import TimeAxis

    dates = ctx.calendar.sessions_between(start, end)
    tables: list[pa.Table] = []
    for d in dates:
        path = ctx.data_root.factor_file(name, version, d, shadow=shadow)
        if not path.exists():
            continue
        tables.append(pq.read_table(path))
    if not tables:
        raise FileNotFoundError(f"no factor files for {name}@{version} in [{start},{end}]")
    merged = pa.concat_tables(tables)
    ts = merged["datetime"].to_numpy(zero_copy_only=False).astype("datetime64[ns]")
    inst = np.asarray(merged["instrument"].to_pylist())
    value = merged["value"].to_numpy(zero_copy_only=False).astype(np.float64)
    instruments = tuple(sorted(set(inst.tolist())))
    inst_to_i = {c: i for i, c in enumerate(instruments)}
    unique_ts = np.unique(ts)
    n_t = unique_ts.size
    n_i = len(instruments)
    arr = np.full((1, n_i, n_t), np.nan, dtype=np.float64)
    ts_to_t = {t: i for i, t in enumerate(unique_ts.tolist())}
    for k in range(ts.size):
        ti = ts_to_t.get(ts[k].astype("datetime64[ns]").item())
        ii = inst_to_i.get(inst[k])
        if ti is None or ii is None:
            continue
        arr[0, ii, ti] = value[k]
    axis = TimeAxis(
        tz=ctx.calendar.tz,
        session=ctx.calendar.session_def,
        freq=Frequency.M1,
        timestamps=unique_ts,
    )
    return PanelBlockDense.from_arrays(
        arr,
        fields=("value",),
        instruments=instruments,
        axis=axis,
        metadata={},
    )


def _load_daily_close(ctx, start: date, end: date, instruments: tuple[str, ...]):
    req = DataRequest(
        key=DatasetKey("stock.1d.quotation"),
        fields=("close",),
        start_date=start,
        end_date=end,
        instruments=instruments,
    )
    return ctx.loader.load(req)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    ctx = bootstrap(data_root=args.data_root)
    factor_panel = _load_factor_panel(
        ctx, args.factor, args.version, args.start, args.end, args.shadow
    )
    # Build a daily close panel covering [start, end + 1d] so horizon=1 has labels.
    daily_end = ctx.calendar.next_session(args.end)
    price_panel = _load_daily_close(ctx, args.start, daily_end, factor_panel.instruments)
    # Resample factor to daily by averaging across the day so labels align.
    daily_factor = _daily_average(factor_panel)
    fp = build_factor_panel(
        name=args.factor,
        version=args.version,
        factor_panel=daily_factor,
        price_panel=price_panel.select_fields(("close",)),
        horizon=1,
    )
    summary = summarize_factor(fp)
    out_path = ctx.data_root.evaluation_file(args.factor, "summary", args.end)
    table = pa.table(
        {
            "datetime": pa.array(
                [np.datetime64(d, "ns") for d in summary.dates], type=pa.timestamp("ns")
            ),
            "instrument": pa.array(["ALL"] * len(summary.dates), type=pa.string()),
            "ic_pearson": pa.array(summary.ic_pearson, type=pa.float64()),
            "ic_spearman": pa.array(summary.ic_spearman, type=pa.float64()),
            "coverage": pa.array(summary.coverage, type=pa.float64()),
            "n_obs": pa.array(summary.n_obs, type=pa.float64()),
            "return_horizon_1": pa.array(
                np.full(len(summary.dates), summary.return_horizon, dtype=np.float64),
                type=pa.float64(),
            ),
        }
    )
    _atomic_write_parquet(table, out_path)
    print(
        f"evaluation {args.factor}@{args.version}: "
        f"days={len(summary.dates)} mean_ic={np.nanmean(summary.ic_pearson):.4f} "
        f"path={out_path}"
    )
    return 0


def _daily_average(factor_panel):
    """Collapse intraday-minute panel to a daily mean per instrument."""
    import numpy as np

    from northstar.core.domain import Frequency
    from northstar.core.panel import PanelBlockDense
    from northstar.core.timeaxis import TimeAxis

    ts = factor_panel.axis.timestamps
    days = ts.astype("datetime64[D]")
    unique_days = np.unique(days)
    arr = factor_panel.data[0]  # (N, T)
    out = np.full((1, arr.shape[0], unique_days.size), np.nan, dtype=np.float64)
    for di, day in enumerate(unique_days):
        mask = days == day
        if not mask.any():
            continue
        out[0, :, di] = np.nanmean(arr[:, mask], axis=1)
    axis = TimeAxis(
        tz=factor_panel.axis.tz,
        session=factor_panel.axis.session,
        freq=Frequency.D1,
        timestamps=unique_days.astype("datetime64[ns]"),
    )
    return PanelBlockDense.from_arrays(
        out,
        fields=("value",),
        instruments=factor_panel.instruments,
        axis=axis,
        metadata={},
    )


if __name__ == "__main__":
    raise SystemExit(main())
