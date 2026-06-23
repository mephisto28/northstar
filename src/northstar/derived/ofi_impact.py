"""``stock.1d.ofi_impact`` derived job.

Aggregates one day's intraday quotation (minute bars) into two daily fields:
* ``expected``: volume-weighted intraday log-return.
* ``realized``: simple close/open return.

The kernel is intentionally minimal for the MVP — the goal is exercising the
full pipeline (registration → compute → sink → registry) with deterministic
output, not financial correctness.
"""

from __future__ import annotations

from datetime import date as date_t

import numpy as np

from northstar.core.domain import DatasetKey
from northstar.core.panel import DailyRow, PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.derived.decorator import derived
from northstar.derived.numba_kernels import ofi_impact_kernel
from northstar.factors.deps import IntradayDep


@derived(
    name="stock.1d.ofi_impact",
    version="1.0",
    inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
    fields=("expected", "realized"),
    deterministic=True,
    notes="MVP OFI impact: vw log return vs realized close/open return.",
)
def compute_ofi_impact(
    quotation: PanelBlockDense,
    *,
    axis: TimeAxis,
    universe: Universe,
    date: date_t,
) -> DailyRow:
    close = quotation.field("close").T  # (T, N)
    volume = quotation.field("volume").T  # (T, N)
    expected, realized = ofi_impact_kernel(close, volume)
    values = np.stack([expected, realized], axis=0)  # (2, N)
    return DailyRow(
        date=date,
        fields=("expected", "realized"),
        instruments=universe.instruments,
        values=values,
    )
