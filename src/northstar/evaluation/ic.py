"""IC: Pearson + Spearman over cross-sections."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class ICResult:
    pearson: float
    spearman: float
    n_obs: int
    coverage: float


def _rankdata(arr: np.ndarray) -> np.ndarray:
    """Average-rank for the valid (finite) entries of ``arr``."""
    out = np.full(arr.shape, np.nan, dtype=np.float64)
    finite = np.isfinite(arr)
    if not finite.any():
        return out
    valid = arr[finite]
    order = np.argsort(valid, kind="mergesort")
    ranks = np.empty_like(order, dtype=np.float64)
    ranks[order] = np.arange(1, valid.size + 1, dtype=np.float64)
    # Resolve ties to average ranks.
    sorted_vals = valid[order]
    i = 0
    while i < sorted_vals.size:
        j = i + 1
        while j < sorted_vals.size and sorted_vals[j] == sorted_vals[i]:
            j += 1
        if j - i > 1:
            avg = ranks[order[i:j]].mean()
            ranks[order[i:j]] = avg
        i = j
    out[finite] = ranks
    return out


def pearson_ic(factor: np.ndarray, label: np.ndarray) -> float:
    """Pearson correlation over the valid (finite) overlap."""
    if factor.shape != label.shape:
        raise ValueError(f"shape mismatch: {factor.shape} vs {label.shape}")
    finite = np.isfinite(factor) & np.isfinite(label)
    if finite.sum() < 2:
        return float("nan")
    x = factor[finite] - factor[finite].mean()
    y = label[finite] - label[finite].mean()
    denom = float(np.sqrt((x * x).sum() * (y * y).sum()))
    if denom == 0.0:
        return float("nan")
    return float((x * y).sum() / denom)


def spearman_ic(factor: np.ndarray, label: np.ndarray) -> float:
    rx = _rankdata(factor)
    ry = _rankdata(label)
    return pearson_ic(rx, ry)


def compute_ic(factor: np.ndarray, label: np.ndarray) -> ICResult:
    if factor.shape != label.shape:
        raise ValueError(f"shape mismatch: {factor.shape} vs {label.shape}")
    n_total = factor.size
    finite = np.isfinite(factor) & np.isfinite(label)
    n_obs = int(finite.sum())
    coverage = float(n_obs) / float(n_total) if n_total else 0.0
    pearson = pearson_ic(factor, label)
    spearman = spearman_ic(factor, label)
    return ICResult(pearson=pearson, spearman=spearman, n_obs=n_obs, coverage=coverage)
