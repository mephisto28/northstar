"""Tests for evaluation: IC math + summary."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from northstar.core.calendar import Calendar
from northstar.core.domain import Frequency
from northstar.core.panel import PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.evaluation.ic import compute_ic, pearson_ic, spearman_ic
from northstar.evaluation.panel import build_factor_panel
from northstar.evaluation.summary import summarize_factor


class TestIC:
    def test_pearson_perfectly_correlated(self) -> None:
        x = np.array([1.0, 2.0, 3.0, 4.0])
        y = 2 * x + 1
        assert pearson_ic(x, y) == pytest.approx(1.0)

    def test_pearson_anti_correlated(self) -> None:
        x = np.array([1.0, 2.0, 3.0, 4.0])
        y = -x
        assert pearson_ic(x, y) == pytest.approx(-1.0)

    def test_pearson_handles_nan(self) -> None:
        x = np.array([1.0, np.nan, 3.0, 4.0])
        y = np.array([2.0, 4.0, 6.0, 8.0])
        assert pearson_ic(x, y) == pytest.approx(1.0)

    def test_spearman_monotone(self) -> None:
        x = np.array([1.0, 2.0, 3.0, 4.0])
        y = np.array([10.0, 20.0, 30.0, 40.0])
        assert spearman_ic(x, y) == pytest.approx(1.0)

    def test_constant_factor_returns_nan(self) -> None:
        x = np.ones(5, dtype=np.float64)
        y = np.arange(5, dtype=np.float64)
        result = compute_ic(x, y)
        assert np.isnan(result.pearson)
        assert result.n_obs == 5
        assert result.coverage == 1.0

    def test_all_nan_factor(self) -> None:
        x = np.full(5, np.nan, dtype=np.float64)
        y = np.arange(5, dtype=np.float64)
        result = compute_ic(x, y)
        assert np.isnan(result.pearson)
        assert result.n_obs == 0
        assert result.coverage == 0.0


class TestFactorPanelLabel:
    def test_horizon_1_forward_return(self) -> None:
        cal = Calendar.a_share()
        dates = cal.sessions_between(date(2024, 1, 2), date(2024, 1, 6))
        ts = np.array([np.datetime64(d, "ns") for d in dates], dtype="datetime64[ns]")
        axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.D1, timestamps=ts)
        # Factor: arbitrary, same shape (1,N,T) as panel.
        f_values = np.zeros((1, 2, len(dates)))
        factor_panel = PanelBlockDense.from_arrays(
            f_values,
            fields=("value",),
            instruments=("a", "b"),
            axis=axis,
        )
        # Prices: 100, 110, 121, 133, ... (10% returns each step).
        closes = np.array([[100.0 * (1.1**i) for i in range(len(dates))],
                           [50.0 * (1.05**i) for i in range(len(dates))]])
        price_panel = PanelBlockDense.from_arrays(
            closes[np.newaxis, :, :],
            fields=("close",),
            instruments=("a", "b"),
            axis=axis,
        )
        fp = build_factor_panel(
            name="t",
            version="1.0",
            factor_panel=factor_panel,
            price_panel=price_panel,
            horizon=1,
        )
        label = fp.label.data[0]
        # First valid forward return for instrument "a" is (110/100)-1=0.1.
        assert label[0, 0] == pytest.approx(0.1)
        # Last column should be NaN (no horizon-1 forward available).
        assert np.isnan(label[0, -1])


class TestSummary:
    def test_per_day_rows(self) -> None:
        cal = Calendar.a_share()
        # 2 trading days, 1 bar per day for simplicity.
        dates = cal.sessions_between(date(2024, 1, 2), date(2024, 1, 3))
        ts = np.array(
            [np.datetime64(f"{d.isoformat()}T14:57:00", "ns") for d in dates],
            dtype="datetime64[ns]",
        )
        axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=ts)
        # Factor 1d × 3 instruments × 2 dates.
        f = np.array([[[1.0, 2.0], [2.0, 4.0], [3.0, 6.0]]])
        l = np.array([[[1.0, 2.0], [2.0, 4.0], [3.0, 6.0]]])
        fpanel = PanelBlockDense.from_arrays(f, fields=("value",), instruments=("a", "b", "c"), axis=axis)
        lpanel = PanelBlockDense.from_arrays(l, fields=("forward_return_1",), instruments=("a", "b", "c"), axis=axis)
        from northstar.evaluation.panel import FactorPanel

        fp = FactorPanel(name="x", version="1.0", panel=fpanel, label=lpanel, meta={"horizon": 1})
        s = summarize_factor(fp)
        assert len(s.dates) == 2
        # IC of identity vector is 1.0
        np.testing.assert_allclose(s.ic_pearson, 1.0)
