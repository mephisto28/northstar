"""``stock.1d.style_momentum`` — daily→daily multi-parameter momentum family.

Reads a 252-day close-price window and emits four fields in one pass:
three price-momentum parameterisations (lookback / skip) plus an equal-weight
fusion. Exercises the style-factor path end to end: ``DailyDep`` window input →
``DailyRow (F, N)`` output → per-family daily table.
"""

from __future__ import annotations

import numpy as np

from northstar.core.domain import DatasetKey
from northstar.core.panel import DailyWindow
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.factors.deps import DailyDep
from northstar.factors.output import StyleFactorOutput
from northstar.factors.style.decorator import style_factor

_FIELDS = ("mom252_30", "mom126_20", "mom63_10", "mom_fusion_v1")


def _momentum(close: np.ndarray, lookback: int, skip: int) -> np.ndarray:
    """Total return from ``t-lookback`` to ``t-skip``, per instrument.

    ``close`` is ``(W, N)`` ordered oldest→newest (row -1 is t-1). Uses the
    price ``skip`` days back as the numerator and ``lookback`` days back as the
    denominator, so the most recent ``skip`` days are excluded (reversal guard).
    """
    w = close.shape[0]
    if w < lookback:
        return np.full(close.shape[1], np.nan, dtype=np.float64)
    recent = close[w - skip]
    base = close[w - lookback]
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(base > 0, recent / base - 1.0, np.nan)


@style_factor(
    name="stock.1d.style_momentum",
    version="1.0",
    output=StyleFactorOutput(
        key=DatasetKey("stock.1d.style_momentum"),
        fields=_FIELDS,
    ),
    needs_daily=[DailyDep(DatasetKey("stock.1d.quotation.close"), window=252)],
    notes="price momentum family: 252/30, 126/20, 63/10, equal-weight fusion",
)
def style_momentum(
    close: DailyWindow,
    *,
    axis: TimeAxis,
    universe: Universe,
) -> np.ndarray:
    prices = close.values  # (W, N)
    mom252 = _momentum(prices, 252, 30)
    mom126 = _momentum(prices, 126, 20)
    mom63 = _momentum(prices, 63, 10)
    fusion = np.nanmean(np.stack([mom252, mom126, mom63], axis=0), axis=0)
    return np.stack([mom252, mom126, mom63, fusion], axis=0).astype(np.float64)
