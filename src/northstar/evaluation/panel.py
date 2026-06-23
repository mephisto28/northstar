"""FactorPanel: factor values + forward-return labels aligned to one TimeAxis."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from northstar.core.panel import PanelBlockDense


@dataclass(frozen=True, slots=True)
class FactorPanel:
    name: str
    version: str
    panel: PanelBlockDense  # (1, N, T) factor values
    label: PanelBlockDense  # (1, N, T) forward returns
    mask: PanelBlockDense | None = None
    meta: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.panel.shape != self.label.shape:
            raise ValueError(
                f"panel/label shape mismatch: {self.panel.shape} vs {self.label.shape}"
            )
        if self.panel.n_fields != 1 or self.label.n_fields != 1:
            raise ValueError("FactorPanel requires single-field panel and label")


def build_factor_panel(
    *,
    name: str,
    version: str,
    factor_panel: PanelBlockDense,
    price_panel: PanelBlockDense,
    horizon: int = 1,
) -> FactorPanel:
    """Build forward-return labels from ``price_panel`` and attach to ``factor_panel``.

    ``price_panel`` is a single-field daily panel of close prices and *must*
    cover at least ``factor_panel`` timestamps plus ``horizon`` extra sessions
    after the last factor date. The label is sliced to the factor's axis so the
    output is shape-aligned for ``FactorPanel``'s contract.
    """
    if price_panel.n_fields != 1:
        raise ValueError("price_panel must have exactly one field (close)")
    if factor_panel.n_fields != 1:
        raise ValueError("factor_panel must have exactly one field")
    if factor_panel.instruments != price_panel.instruments:
        raise ValueError("factor and price panels must share instruments")
    close = price_panel.field(price_panel.fields[0])  # (N, T_price)
    n, t_price = close.shape
    t_factor = factor_panel.n_timestamps
    if t_price < t_factor + horizon:
        # Not enough price history for forward labels — fill with NaN.
        forward_full = np.full((n, t_factor), np.nan, dtype=np.float64)
        if t_price > horizon and t_factor > 0:
            valid = min(t_factor, t_price - horizon)
            denom = np.where(close[:, :valid] > 0, close[:, :valid], np.nan)
            forward_full[:, :valid] = close[:, horizon : horizon + valid] / denom - 1.0
    else:
        denom = np.where(close[:, :t_factor] > 0, close[:, :t_factor], np.nan)
        forward_full = close[:, horizon : horizon + t_factor] / denom - 1.0
    label = PanelBlockDense.from_arrays(
        forward_full[np.newaxis, :, :],
        fields=(f"forward_return_{horizon}",),
        instruments=factor_panel.instruments,
        axis=factor_panel.axis,
        metadata=dict(price_panel.metadata),
    )
    return FactorPanel(
        name=name,
        version=version,
        panel=factor_panel,
        label=label,
        meta={"horizon": horizon},
    )
