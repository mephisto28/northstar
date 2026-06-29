"""Tests for the tick->1m aggregation: kernel + job."""

from __future__ import annotations

from datetime import date

import numpy as np

from northstar.core.calendar import Calendar
from northstar.core.domain import Frequency
from northstar.core.tick import TickBlock
from northstar.core.timeaxis import TimeAxis
from northstar.derived.numba_kernels.tick_to_bar import (
    F_AMOUNT,
    F_CLOSE,
    F_CUM_VOLUME,
    F_HIGH,
    F_LOW,
    F_OPEN,
    F_VOLUME,
    OUTPUT_FIELDS,
)
from northstar.derived.tick_to_1m import compute_tick_to_1m

_D = date(2024, 8, 9)

# The decorator returns a manifest; the raw compute fn is stashed on .compute.
_compute = compute_tick_to_1m.compute


def _bar_axis(cal: Calendar) -> TimeAxis:
    grid = cal.intraday_grid(_D, Frequency.M1)
    return TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=grid)


def _tick(rows: list[tuple[int, int, int, float, float, float, float, float, float, float]]) -> TickBlock:
    """rows: (h, m, s, now, cum_vol, cum_turn, bid1, ask1, bid1v, ask1v)."""
    base = np.datetime64(_D, "ns")
    ts = np.array(
        [base + np.timedelta64(h * 3600 + m * 60 + s, "s") for h, m, s, *_ in rows],
        dtype="datetime64[ns]",
    )
    cols = {
        "now": np.array([r[3] for r in rows]),
        "volume": np.array([r[4] for r in rows]),
        "turnover": np.array([r[5] for r in rows]),
        "bid1": np.array([r[6] for r in rows]),
        "ask1": np.array([r[7] for r in rows]),
        "bid1Volume": np.array([r[8] for r in rows]),
        "ask1Volume": np.array([r[9] for r in rows]),
    }
    return TickBlock.from_columns(
        date=_D,
        instruments=("sz000001",),
        timestamp=ts,
        inst_code=np.zeros(len(rows), dtype=np.int32),
        columns=cols,
    )


class TestTickToBar:
    def setup_method(self) -> None:
        self.cal = Calendar.a_share()
        self.axis = _bar_axis(self.cal)
        # bar index helper
        self.grid = self.cal.intraday_grid(_D, Frequency.M1)

    def _bar_for(self, h: int, m: int) -> int:
        target = np.datetime64(
            f"{_D.isoformat()}T{h:02d}:{m:02d}:00", "ns"
        )
        return int(np.searchsorted(self.grid, target, side="left"))

    def test_ohlc_recomputed_from_now(self) -> None:
        # Three ticks inside the 09:30 bar (labelled 09:30), with a price swing.
        tick = _tick(
            [
                (9, 29, 30, 10.0, 100, 1000.0, 9.99, 10.01, 50, 60),
                (9, 29, 45, 10.5, 200, 2000.0, 10.49, 10.51, 50, 60),
                (9, 30, 0, 9.8, 300, 2900.0, 9.79, 9.81, 50, 60),
            ]
        )
        panel = _compute(tick, axis=self.axis, date=_D)
        b = self._bar_for(9, 30)
        assert panel.data[F_OPEN, 0, b] == 10.0
        assert panel.data[F_HIGH, 0, b] == 10.5
        assert panel.data[F_LOW, 0, b] == 9.8
        assert panel.data[F_CLOSE, 0, b] == 9.8
        # Bar volume == cumulative at bar end (first bar, baseline 0).
        assert panel.data[F_VOLUME, 0, b] == 300
        assert panel.data[F_AMOUNT, 0, b] == 2900.0
        assert panel.data[F_CUM_VOLUME, 0, b] == 300

    def test_cross_bar_volume_diff(self) -> None:
        tick = _tick(
            [
                (9, 30, 0, 10.0, 300, 3000.0, 9.99, 10.01, 50, 60),
                (9, 31, 0, 10.2, 500, 5040.0, 10.19, 10.21, 50, 60),
            ]
        )
        panel = _compute(tick, axis=self.axis, date=_D)
        b1 = self._bar_for(9, 31)
        # Second bar volume is the diff 500-300=200, amount 5040-3000=2040.
        assert panel.data[F_VOLUME, 0, b1] == 200
        assert abs(panel.data[F_AMOUNT, 0, b1] - 2040.0) < 1e-9
        assert panel.data[F_CUM_VOLUME, 0, b1] == 500

    def test_empty_bar_forward_fill(self) -> None:
        # Tick only in 09:30 and 09:33; 09:31/09:32 are empty.
        tick = _tick(
            [
                (9, 30, 0, 10.0, 300, 3000.0, 9.99, 10.01, 50, 60),
                (9, 33, 0, 10.5, 600, 6150.0, 10.49, 10.51, 50, 60),
            ]
        )
        panel = _compute(tick, axis=self.axis, date=_D)
        b_empty = self._bar_for(9, 31)
        assert panel.data[F_CLOSE, 0, b_empty] == 10.0  # forward-filled
        assert panel.data[F_OPEN, 0, b_empty] == 10.0
        assert panel.data[F_VOLUME, 0, b_empty] == 0.0
        assert panel.data[F_CUM_VOLUME, 0, b_empty] == 300  # carried

    def test_total_volume_conservation(self) -> None:
        tick = _tick(
            [
                (9, 30, 0, 10.0, 300, 3000.0, 9.99, 10.01, 50, 60),
                (9, 35, 0, 10.2, 500, 5040.0, 10.19, 10.21, 50, 60),
                (14, 57, 0, 10.8, 1200, 12960.0, 10.79, 10.81, 50, 60),
            ]
        )
        panel = _compute(tick, axis=self.axis, date=_D)
        # Sum of per-bar volume equals the final cumulative volume.
        vol_idx = OUTPUT_FIELDS.index("volume")
        total = np.nansum(panel.data[vol_idx, 0, :])
        assert abs(total - 1200) < 1e-9

    def test_determinism(self) -> None:
        tick = _tick(
            [
                (9, 30, 0, 10.0, 300, 3000.0, 9.99, 10.01, 50, 60),
                (9, 31, 0, 10.2, 500, 5040.0, 10.19, 10.21, 50, 60),
            ]
        )
        p1 = _compute(tick, axis=self.axis, date=_D)
        p2 = _compute(tick, axis=self.axis, date=_D)
        assert np.array_equal(p1.data, p2.data, equal_nan=True)

    def test_output_panel_shape_and_fields(self) -> None:
        tick = _tick([(9, 30, 0, 10.0, 300, 3000.0, 9.99, 10.01, 50, 60)])
        panel = _compute(tick, axis=self.axis, date=_D)
        assert panel.fields == OUTPUT_FIELDS
        assert panel.shape == (len(OUTPUT_FIELDS), 1, self.axis.size)
        assert panel.instruments == ("sz000001",)
