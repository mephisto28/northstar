"""Tests for ContextBuilder + DailyCache + as_of alignment."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from northstar.context.align import as_of_align
from northstar.context.cache import DailyCache
from northstar.context.builder import ContextBuilder
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import InsufficientLookbackError
from northstar.core.panel import PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.data.request import DataRequest


# ---- as_of_align ------------------------------------------------------------


class TestAsOfAlign:
    def test_carry_forward(self) -> None:
        daily_values = np.array([[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]])
        daily_dates = np.array(
            ["2024-01-02", "2024-01-03", "2024-01-04"], dtype="datetime64[D]"
        )
        targets = np.array(["2024-01-04", "2024-01-05"], dtype="datetime64[D]")
        out = as_of_align(daily_values, daily_dates=daily_dates, target_dates=targets)
        # 2024-01-04 → strictly less than -> 2024-01-03 row → [3,4]
        # 2024-01-05 → strictly less than -> 2024-01-04 row → [5,6]
        np.testing.assert_array_equal(out, [[3.0, 4.0], [5.0, 6.0]])

    def test_left_boundary_is_nan(self) -> None:
        daily_values = np.array([[1.0]])
        daily_dates = np.array(["2024-01-04"], dtype="datetime64[D]")
        targets = np.array(["2024-01-02"], dtype="datetime64[D]")  # earlier than data
        out = as_of_align(daily_values, daily_dates=daily_dates, target_dates=targets)
        assert np.all(np.isnan(out))


# ---- DailyCache -------------------------------------------------------------


class _FakeLoader:
    def __init__(self) -> None:
        self.calls: list[DataRequest] = []
        cal = Calendar.a_share()
        # Build a 50-day daily panel with field "x" = day index.
        dates = cal.sessions_between(date(2024, 1, 2), date(2024, 3, 11))
        ts = np.array([np.datetime64(d, "ns") for d in dates], dtype="datetime64[ns]")
        self._dates = dates
        self._axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.D1, timestamps=ts)
        self._values = np.arange(len(dates), dtype=np.float64).reshape(1, 1, -1)
        self._panel = PanelBlockDense.from_arrays(
            self._values,
            fields=("x",),
            instruments=("a",),
            axis=self._axis,
        )

    def load(self, req: DataRequest) -> PanelBlockDense:
        self.calls.append(req)
        start, end = req.date_range
        mask = (self._axis.timestamps.astype("datetime64[D]") >= np.datetime64(start, "D")) & (
            self._axis.timestamps.astype("datetime64[D]") <= np.datetime64(end, "D")
        )
        return PanelBlockDense.from_arrays(
            self._values[:, :, mask],
            fields=("x",),
            instruments=("a",),
            axis=TimeAxis(
                tz=self._axis.tz,
                session=self._axis.session,
                freq=self._axis.freq,
                timestamps=self._axis.timestamps[mask],
            ),
        )

    def save(self, *a, **kw):  # pragma: no cover
        raise NotImplementedError

    def list_available_dates(self, req):
        return tuple(self._dates)


class TestDailyCache:
    def test_caches_widening_request(self) -> None:
        loader = _FakeLoader()
        cache = DailyCache(loader)
        cache.get(
            key=DatasetKey("stock.1d.ds"),
            fields=("x",),
            start=date(2024, 2, 1),
            end=date(2024, 2, 10),
            instruments=("a",),
        )
        assert len(loader.calls) == 1
        # Re-request inside the cached window: no new IO.
        cache.get(
            key=DatasetKey("stock.1d.ds"),
            fields=("x",),
            start=date(2024, 2, 2),
            end=date(2024, 2, 9),
            instruments=("a",),
        )
        assert len(loader.calls) == 1
        # Widen the window: triggers another load.
        cache.get(
            key=DatasetKey("stock.1d.ds"),
            fields=("x",),
            start=date(2024, 1, 15),
            end=date(2024, 2, 20),
            instruments=("a",),
        )
        assert len(loader.calls) == 2


# ---- ContextBuilder plan() ---------------------------------------------------


class TestContextPlan:
    def _build_factor(self):
        from northstar.factors.decorator import factor
        from northstar.factors.deps import DailyDep, IntradayDep
        from northstar.factors.output import FactorOutput

        @factor(
            name="demo_gap",
            version="1.0",
            output=FactorOutput(key=DatasetKey("stock.1m.demo")),
            needs_intraday=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            needs_daily=[
                DailyDep(DatasetKey("stock.1d.ofi_impact.expected"), window=5),
                DailyDep(DatasetKey("stock.1d.ofi_impact.realized"), window=5),
            ],
        )
        def compute(quotation, expected, realized, *, axis, universe):
            return np.zeros((axis.size, len(universe)))

        return compute

    def test_plan_golden_signature(self) -> None:
        cal = Calendar.a_share()
        loader = _FakeLoader()
        builder = ContextBuilder(loader=loader, sink=None, calendar=cal)
        u = Universe.from_iterable(("a", "b"))
        plan = builder.plan(self._build_factor(), date=date(2024, 2, 5), universe=u)
        sig = plan.signature()
        # Golden invariants — exact text comparison.
        assert "factor=demo_gap@1.0" in sig
        assert "date=2024-02-05" in sig
        assert "universe=a,b" in sig
        # 5-day lookback should span 5 sessions before 2024-02-05.
        assert "daily expected,expected key=stock.1d.ofi_impact fields=expected,realized range=2024-01-29..2024-02-02" in sig

    def test_plan_rejects_non_session(self) -> None:
        cal = Calendar.a_share()
        loader = _FakeLoader()
        builder = ContextBuilder(loader=loader, sink=None, calendar=cal)
        u = Universe.from_iterable(("a",))
        with pytest.raises(InsufficientLookbackError):
            builder.plan(self._build_factor(), date=date(2024, 2, 4), universe=u)  # Sunday
