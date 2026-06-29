"""``stock.1m.quotation`` aggregation job: real tick -> 1m bars.

The compute receives a single-day ``TickBlock`` (whole market) and the target
1m ``TimeAxis``, bins each tick to its bar, filters pre-open / call-auction rows
(``now <= 0``), and runs the sequential reduction kernel. Call-auction volume is
naturally folded into the 09:30 open bar because cumulative volume is diffed
from a zero baseline. See ``docs/core-design/tick.md``.
"""

from __future__ import annotations

from datetime import date as date_t

import numpy as np

from northstar.core.domain import DatasetKey
from northstar.core.panel import PanelBlockDense
from northstar.core.tick import TickBlock
from northstar.core.timeaxis import TimeAxis
from northstar.derived.intraday import intraday_derived
from northstar.derived.numba_kernels.tick_to_bar import (
    OUTPUT_FIELDS,
    aggregate_ticks_to_bars,
)
from northstar.factors.deps import TickDep


@intraday_derived(
    name="stock.1m.quotation",
    version="1.1",
    inputs=[TickDep(DatasetKey("stock.tick.quotation"), binding="tick")],
    fields=OUTPUT_FIELDS,
    out_frequency="1m",
    deterministic=True,
    notes="Aggregate raw L2 tick into 1m OHLCV + cumulative + top-of-book bars.",
)
def compute_tick_to_1m(
    tick: TickBlock,
    *,
    axis: TimeAxis,
    date: date_t,
) -> PanelBlockDense:
    instruments = tick.instruments
    n_inst = len(instruments)
    n_bars = axis.size

    # Filter pre-open / call-auction quote rows that have no trade yet.
    now = tick.column("now").astype(np.float64, copy=False)
    valid = now > 0.0
    if not np.any(valid):
        data = np.full((len(OUTPUT_FIELDS), n_inst, n_bars), np.nan, dtype=np.float64)
        return PanelBlockDense.from_arrays(
            data,
            fields=OUTPUT_FIELDS,
            instruments=instruments,
            axis=axis,
            metadata={"source": "tick", "date": date.isoformat(), "n_ticks": 0},
        )

    ts = tick.timestamp.view("int64")[valid]
    inst_idx = tick.inst_code.astype(np.int64, copy=False)[valid]
    bar_idx = _assign_bar(ts, axis.timestamps.view("int64"))

    panel_data = aggregate_ticks_to_bars(
        bar_idx=bar_idx,
        inst_idx=inst_idx,
        now=now[valid],
        cum_volume=tick.column("volume").astype(np.float64, copy=False)[valid],
        cum_turnover=tick.column("turnover").astype(np.float64, copy=False)[valid],
        bid1=tick.column("bid1").astype(np.float64, copy=False)[valid],
        ask1=tick.column("ask1").astype(np.float64, copy=False)[valid],
        bid1v=tick.column("bid1Volume").astype(np.float64, copy=False)[valid],
        ask1v=tick.column("ask1Volume").astype(np.float64, copy=False)[valid],
        n_instruments=n_inst,
        n_bars=n_bars,
    )
    return PanelBlockDense.from_arrays(
        panel_data,
        fields=OUTPUT_FIELDS,
        instruments=instruments,
        axis=axis,
        metadata={"source": "tick", "date": date.isoformat()},
    )


def _assign_bar(tick_ns: np.ndarray, bar_ns: np.ndarray) -> np.ndarray:
    """Map each tick timestamp to its bar index.

    Bars are labelled by their *end* (close) time, half-open ``(prev, label]``:
    a tick at exactly the bar label belongs to that bar; otherwise it belongs to
    the first bar whose label is strictly greater. Ticks past the last label
    clamp into the final bar (covers the 15:00:00 close auction print).
    """
    idx = np.searchsorted(bar_ns, tick_ns, side="left")
    np.clip(idx, 0, bar_ns.size - 1, out=idx)
    return idx
