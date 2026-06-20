"""Daily summary: IC values + coverage rolled into the schema's row shape."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from northstar.evaluation.ic import compute_ic
from northstar.evaluation.panel import FactorPanel


@dataclass(frozen=True, slots=True)
class DailySummary:
    name: str
    version: str
    dates: tuple[date, ...]
    ic_pearson: np.ndarray  # (D,)
    ic_spearman: np.ndarray
    coverage: np.ndarray
    n_obs: np.ndarray
    return_horizon: int


def summarize_factor(panel: FactorPanel, *, daily_sample_time: str = "14:57") -> DailySummary:
    """Roll a ``FactorPanel`` into one row per calendar date.

    The MVP rule: pick the bar closest to ``daily_sample_time`` (default 14:57)
    inside each session, then compute IC against the forward return column.
    """
    factor = panel.panel.data[0]  # (N, T)
    label = panel.label.data[0]
    timestamps = panel.panel.axis.timestamps
    # Convert to per-date buckets.
    days = timestamps.astype("datetime64[D]")
    unique_days = np.unique(days)
    target_h, target_m = _parse_hhmm(daily_sample_time)

    out_dates: list[date] = []
    out_pearson: list[float] = []
    out_spearman: list[float] = []
    out_coverage: list[float] = []
    out_n_obs: list[int] = []
    for d in unique_days:
        in_day = days == d
        idxs = np.flatnonzero(in_day)
        if idxs.size == 0:
            continue
        target_dt = np.datetime64(
            f"{d!s}T{target_h:02d}:{target_m:02d}:00", "ns"
        )
        deltas = np.abs(timestamps[idxs].astype("datetime64[ns]") - target_dt).astype(np.int64)
        chosen = idxs[int(np.argmin(deltas))]
        ic = compute_ic(factor[:, chosen], label[:, chosen])
        out_dates.append(d.astype(object))
        out_pearson.append(ic.pearson)
        out_spearman.append(ic.spearman)
        out_coverage.append(ic.coverage)
        out_n_obs.append(ic.n_obs)
    horizon = int(panel.meta.get("horizon", 1))
    return DailySummary(
        name=panel.name,
        version=panel.version,
        dates=tuple(out_dates),
        ic_pearson=np.asarray(out_pearson, dtype=np.float64),
        ic_spearman=np.asarray(out_spearman, dtype=np.float64),
        coverage=np.asarray(out_coverage, dtype=np.float64),
        n_obs=np.asarray(out_n_obs, dtype=np.float64),
        return_horizon=horizon,
    )


def _parse_hhmm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)
