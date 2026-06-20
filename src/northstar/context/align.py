"""Alignment helpers used by ``ContextBuilder.build``."""

from __future__ import annotations

import numpy as np


def as_of_align(
    daily_values: np.ndarray,
    *,
    daily_dates: np.ndarray,
    target_dates: np.ndarray,
) -> np.ndarray:
    """Return ``daily_values`` aligned to ``target_dates`` via last-known carry.

    Parameters
    ----------
    daily_values : (W, N) ndarray
        Daily window values; ``W = len(daily_dates)``.
    daily_dates : (W,) ndarray[datetime64[D]]
        Calendar dates corresponding to rows of ``daily_values``.
    target_dates : (T,) ndarray[datetime64[D]]
        Dates we want to lookup; for each ``t`` we pick the last ``daily_dates``
        row strictly less than ``t``.

    Returns
    -------
    out : (T, N) ndarray
        The aligned panel; entries where no row precedes the target are NaN.
    """
    if daily_values.ndim != 2:
        raise ValueError(f"daily_values must be 2D, got {daily_values.shape}")
    if daily_dates.shape[0] != daily_values.shape[0]:
        raise ValueError("daily_dates rows must equal daily_values rows")
    if daily_dates.dtype.kind != "M" or target_dates.dtype.kind != "M":
        raise ValueError("dates must be datetime64")
    # ``searchsorted side='right'`` puts each target one past the last row <= t-1.
    # We want strictly less-than-target, so 'left' on the target date itself.
    idx = np.searchsorted(daily_dates, target_dates, side="left") - 1
    valid = idx >= 0
    n = daily_values.shape[1]
    out = np.full((target_dates.size, n), np.nan, dtype=np.float64)
    if valid.any():
        out[valid] = daily_values[idx[valid]]
    return out
