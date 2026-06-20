"""Numba kernels placeholder.

MVP keeps real numba dependencies optional; the OFI impact demo uses a pure
numpy kernel (still vectorised). Real kernels move here in 002+.
"""

from __future__ import annotations

import numpy as np


def ofi_impact_kernel(close: np.ndarray, volume: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute (expected, realized) OFI impact for one day, vectorised.

    The MVP definition is intentionally simple — the goal is shape + determinism,
    not financial correctness. ``close`` and ``volume`` are ``(T, N)`` arrays.

    Returns
    -------
    expected, realized : (N,) arrays
    """
    if close.shape != volume.shape:
        raise ValueError(f"close/volume shape mismatch: {close.shape} vs {volume.shape}")
    # Replace NaNs with zeros so the reductions don't propagate them everywhere.
    cl = np.nan_to_num(close, nan=0.0)
    vl = np.nan_to_num(volume, nan=0.0)
    # Expected: log-return weighted by volume share within the day.
    log_ret = np.zeros_like(cl)
    log_ret[1:] = np.log(np.where(cl[:-1] > 0, cl[:-1], 1.0))
    log_ret[1:] = np.log(np.where(cl[1:] > 0, cl[1:], 1.0)) - log_ret[1:]
    total_v = vl.sum(axis=0)
    safe_v = np.where(total_v > 0, total_v, 1.0)
    expected = (log_ret * vl).sum(axis=0) / safe_v
    expected = np.where(total_v > 0, expected, np.nan)
    # Realized: end-of-day return (close[-1]/close[0] - 1).
    first = cl[0]
    last = cl[-1]
    safe_first = np.where(first > 0, first, np.nan)
    realized = last / safe_first - 1.0
    return expected.astype(np.float64), realized.astype(np.float64)
