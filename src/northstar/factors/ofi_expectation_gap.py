"""``ofi_expectation_gap`` factor — OFI predicted vs realized gap.

Output: ``stock.1m.ofi_gap`` with field ``value``, shape ``(T, N)``. For each
minute bar today, broadcast ``mean(expected_20d - realized_20d)`` to each
instrument. Simple by design — exercises the daily-window + intraday-axis
combination end to end.
"""

from __future__ import annotations

import numpy as np

from northstar.core.domain import DatasetKey
from northstar.core.panel import DailyWindow, PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.factors.decorator import factor
from northstar.factors.deps import DailyDep, IntradayDep
from northstar.factors.output import FactorOutput


@factor(
    name="ofi_expectation_gap",
    version="1.0",
    output=FactorOutput(
        key=DatasetKey("stock.1m.ofi_gap"),
        dtype="float64",
        shape="(T, N)",
    ),
    needs_intraday=[IntradayDep(DatasetKey("stock.1m.quotation"))],
    needs_daily=[
        DailyDep(DatasetKey("stock.1d.ofi_impact.expected"), window=20),
        DailyDep(DatasetKey("stock.1d.ofi_impact.realized"), window=20),
    ],
    deterministic=True,
    notes="20d mean OFI expectation gap, broadcast across the day",
)
def ofi_expectation_gap(
    quotation: PanelBlockDense,
    expected: DailyWindow,
    realized: DailyWindow,
    *,
    axis: TimeAxis,
    universe: Universe,
) -> np.ndarray:
    gap = np.nanmean(expected.values - realized.values, axis=0)  # (N,)
    # Modulate by intraday close return so the signal isn't constant across T.
    close = quotation.field("close").T  # (T, N)
    safe_first = np.where(close[0] > 0, close[0], np.nan)
    intraday_ret = close / safe_first - 1.0
    return (gap[np.newaxis, :] + intraday_ret).astype(np.float64)
