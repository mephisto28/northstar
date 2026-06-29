"""Tick -> 1m bar aggregation kernel.

The grid assignment (which 1m bar each tick belongs to) is done in numpy by the
job; this kernel is a pure sequential reduction over ``(instrument, bar)`` and
is therefore numba-friendly and deterministic (``parallel=False``). Pre-open
rows (``now <= 0``) must be filtered out by the caller before aggregation.

Output is a single ``(F, N, T)`` array with a fixed field order; ``F_*`` module
constants name the slots. Cumulative volume/turnover are diffed across bar
boundaries to recover per-bar volume/amount; empty bars forward-fill the prior
close with zero volume. See ``docs/core-design/tick.md``.
"""

from __future__ import annotations

import numpy as np

try:  # pragma: no cover - exercised through the compiled path when present
    from numba import njit as _numba_njit
except ImportError:  # pragma: no cover
    _numba_njit = None

# Fixed output field order (index into the (F, N, T) array).
F_OPEN = 0
F_HIGH = 1
F_LOW = 2
F_CLOSE = 3
F_VOLUME = 4
F_AMOUNT = 5
F_CUM_VOLUME = 6
F_CUM_AMOUNT = 7
F_MID = 8
F_BID1 = 9
F_ASK1 = 10
F_BID1V = 11
F_ASK1V = 12

OUTPUT_FIELDS: tuple[str, ...] = (
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "cum_volume",
    "cum_amount",
    "mid_price",
    "bid1",
    "ask1",
    "bid1Volume",
    "ask1Volume",
)
N_FIELDS = len(OUTPUT_FIELDS)


def _tick_to_bar_python(
    out: np.ndarray,
    bar_idx: np.ndarray,
    inst_idx: np.ndarray,
    now: np.ndarray,
    cum_volume: np.ndarray,
    cum_turnover: np.ndarray,
    bid1: np.ndarray,
    ask1: np.ndarray,
    bid1v: np.ndarray,
    ask1v: np.ndarray,
    n_instruments: int,
    n_bars: int,
) -> None:
    # Pass 1: scatter each tick into its (instrument, bar) slot.
    for r in range(bar_idx.shape[0]):
        n = inst_idx[r]
        b = bar_idx[r]
        price = now[r]
        if np.isnan(out[F_CLOSE, n, b]):
            out[F_OPEN, n, b] = price
            out[F_HIGH, n, b] = price
            out[F_LOW, n, b] = price
        else:
            if price > out[F_HIGH, n, b]:
                out[F_HIGH, n, b] = price
            if price < out[F_LOW, n, b]:
                out[F_LOW, n, b] = price
        out[F_CLOSE, n, b] = price
        out[F_CUM_VOLUME, n, b] = cum_volume[r]
        out[F_CUM_AMOUNT, n, b] = cum_turnover[r]
        b1 = bid1[r]
        a1 = ask1[r]
        out[F_BID1, n, b] = b1
        out[F_ASK1, n, b] = a1
        out[F_MID, n, b] = (b1 + a1) * 0.5
        out[F_BID1V, n, b] = bid1v[r]
        out[F_ASK1V, n, b] = ask1v[r]

    # Pass 2: diff cumulative columns into per-bar volume/amount and forward-fill
    # empty bars. ``run_*`` carries the last cumulative value seen per instrument.
    for n in range(n_instruments):
        run_v = 0.0
        run_t = 0.0
        last_close = np.nan
        for t in range(n_bars):
            if not np.isnan(out[F_CLOSE, n, t]):
                cv = out[F_CUM_VOLUME, n, t]
                ca = out[F_CUM_AMOUNT, n, t]
                out[F_VOLUME, n, t] = cv - run_v
                out[F_AMOUNT, n, t] = ca - run_t
                run_v = cv
                run_t = ca
                last_close = out[F_CLOSE, n, t]
            else:
                out[F_OPEN, n, t] = last_close
                out[F_HIGH, n, t] = last_close
                out[F_LOW, n, t] = last_close
                out[F_CLOSE, n, t] = last_close
                out[F_VOLUME, n, t] = 0.0
                out[F_AMOUNT, n, t] = 0.0
                out[F_CUM_VOLUME, n, t] = run_v
                out[F_CUM_AMOUNT, n, t] = run_t


if _numba_njit is not None:
    _tick_to_bar_impl = _numba_njit(cache=True)(_tick_to_bar_python)
else:  # pragma: no cover - numba always present in this project
    _tick_to_bar_impl = _tick_to_bar_python


def aggregate_ticks_to_bars(
    *,
    bar_idx: np.ndarray,
    inst_idx: np.ndarray,
    now: np.ndarray,
    cum_volume: np.ndarray,
    cum_turnover: np.ndarray,
    bid1: np.ndarray,
    ask1: np.ndarray,
    bid1v: np.ndarray,
    ask1v: np.ndarray,
    n_instruments: int,
    n_bars: int,
) -> np.ndarray:
    """Aggregate pre-binned ticks into a ``(N_FIELDS, n_instruments, n_bars)`` panel.

    All 1D inputs are parallel arrays over filtered tick rows (``now > 0``),
    already ordered by ``(inst_idx, bar_idx)``. Returns the dense output with the
    field order in :data:`OUTPUT_FIELDS`.
    """
    out = np.full((N_FIELDS, n_instruments, n_bars), np.nan, dtype=np.float64)
    _tick_to_bar_impl(
        out,
        bar_idx.astype(np.int64, copy=False),
        inst_idx.astype(np.int64, copy=False),
        now.astype(np.float64, copy=False),
        cum_volume.astype(np.float64, copy=False),
        cum_turnover.astype(np.float64, copy=False),
        bid1.astype(np.float64, copy=False),
        ask1.astype(np.float64, copy=False),
        bid1v.astype(np.float64, copy=False),
        ask1v.astype(np.float64, copy=False),
        int(n_instruments),
        int(n_bars),
    )
    return out
