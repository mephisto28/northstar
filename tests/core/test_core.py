"""Tests for the core domain types."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from northstar.core import (
    Calendar,
    DatasetKey,
    EntityType,
    Frequency,
    PanelBlockDense,
    PanelBlockIndexed,
    TimeAxis,
    Universe,
)

# ---- DatasetKey -------------------------------------------------------------

class TestDatasetKey:
    def test_namespace_level(self) -> None:
        k = DatasetKey("stock.1d.ofi_impact")
        assert k.entity is EntityType.STOCK
        assert k.frequency is Frequency.D1
        assert k.dataset == "ofi_impact"
        assert k.namespace == "stock.1d.ofi_impact"
        assert k.field_name is None
        assert k.path_segment == "stock__1d__ofi_impact"

    def test_field_level(self) -> None:
        k = DatasetKey("stock.1d.ofi_impact.expected")
        assert k.field_name == "expected"
        assert k.namespace == "stock.1d.ofi_impact"
        assert k.with_field("realized").field_name == "realized"

    def test_rejects_invalid_segment_count(self) -> None:
        with pytest.raises(ValueError):
            DatasetKey("stock.1d")
        with pytest.raises(ValueError):
            DatasetKey("stock.1d.a.b.c")

    def test_rejects_wildcard(self) -> None:
        with pytest.raises(ValueError):
            DatasetKey("stock.1d.*")

    def test_rejects_unknown_entity(self) -> None:
        with pytest.raises(ValueError):
            DatasetKey("foo.1d.ds")


# ---- Calendar ---------------------------------------------------------------

class TestCalendar:
    def test_a_share_session_membership(self) -> None:
        cal = Calendar.a_share()
        assert cal.is_session(date(2024, 1, 2))  # Tuesday
        assert not cal.is_session(date(2024, 1, 6))  # Saturday

    def test_next_and_prev_session(self) -> None:
        cal = Calendar.a_share(holidays={date(2024, 1, 3)})
        assert cal.next_session(date(2024, 1, 2)) == date(2024, 1, 4)
        assert cal.prev_session(date(2024, 1, 4)) == date(2024, 1, 2)

    def test_sessions_between(self) -> None:
        cal = Calendar.a_share()
        out = cal.sessions_between(date(2024, 1, 1), date(2024, 1, 7))
        # 2024-01-01 is Monday but a holiday by convention; here we keep it
        # unless caller passes it. With no holidays we get all weekdays.
        assert all(d.weekday() < 5 for d in out)
        assert date(2024, 1, 6) not in out  # Saturday

    def test_intraday_grid_size_for_1m(self) -> None:
        cal = Calendar.a_share()
        grid = cal.intraday_grid(date(2024, 1, 2), Frequency.M1)
        # Morning: 9:30..11:30 inclusive = 121 bars. Afternoon: 13:00..15:00 = 121.
        assert grid.size == 121 + 121

    def test_lookback_window_strict_before(self) -> None:
        cal = Calendar.a_share()
        out = cal.lookback_window(date(2024, 1, 10), window=3)
        assert len(out) == 3
        assert all(d < date(2024, 1, 10) for d in out)


# ---- Universe ---------------------------------------------------------------

class TestUniverse:
    def test_sorted_unique(self) -> None:
        u = Universe.from_iterable(["b", "a", "a"], label="t")
        assert u.instruments == ("a", "b")
        assert "a" in u
        assert "c" not in u
        assert u.index_of("b") == 1

    def test_intersect(self) -> None:
        a = Universe.from_iterable(["a", "b", "c"])
        b = Universe.from_iterable(["b", "c", "d"])
        assert a.intersect(b).instruments == ("b", "c")


# ---- TimeAxis ---------------------------------------------------------------

class TestTimeAxis:
    def _axis(self, n: int) -> TimeAxis:
        ts = np.array(
            [np.datetime64(f"2024-01-02T09:{30+i:02d}", "ns") for i in range(n)],
            dtype="datetime64[ns]",
        )
        cal = Calendar.a_share()
        return TimeAxis(
            tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=ts
        )

    def test_strictly_increasing(self) -> None:
        ts = np.array(["2024-01-02T00:00", "2024-01-02T00:00"], dtype="datetime64[ns]")
        cal = Calendar.a_share()
        with pytest.raises(ValueError):
            TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=ts)

    def test_slice_half_open(self) -> None:
        axis = self._axis(5)
        sub = axis.slice(axis.timestamps[1], axis.timestamps[3])
        assert sub.size == 2
        assert sub.timestamps[0] == axis.timestamps[1]


# ---- PanelBlockDense -------------------------------------------------------

class TestPanelBlockDense:
    def _panel(self) -> PanelBlockDense:
        cal = Calendar.a_share()
        ts = cal.intraday_grid(date(2024, 1, 2), Frequency.M1)
        axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=ts)
        data = np.arange(2 * 3 * axis.size, dtype=np.float64).reshape(2, 3, axis.size)
        return PanelBlockDense.from_arrays(
            data,
            fields=("close", "volume"),
            instruments=("a", "b", "c"),
            axis=axis,
        )

    def test_shape_and_views(self) -> None:
        p = self._panel()
        assert p.shape == (2, 3, p.axis.size)
        assert p.field("close").shape == (3, p.axis.size)

    def test_read_only(self) -> None:
        p = self._panel()
        with pytest.raises(ValueError):
            p.data[0, 0, 0] = 1.0

    def test_select_fields_and_slice_time(self) -> None:
        p = self._panel()
        only_close = p.select_fields(("close",))
        assert only_close.fields == ("close",)
        sub = p.slice_time(p.axis.timestamps[1], p.axis.timestamps[3])
        assert sub.shape[2] == 2

    def test_duplicate_field_rejected(self) -> None:
        cal = Calendar.a_share()
        ts = cal.intraday_grid(date(2024, 1, 2), Frequency.M1)
        axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=ts)
        with pytest.raises(ValueError):
            PanelBlockDense.from_arrays(
                np.zeros((2, 1, axis.size)),
                fields=("x", "x"),
                instruments=("a",),
                axis=axis,
            )

    def test_from_indexed_roundtrip(self) -> None:
        cal = Calendar.a_share()
        ts = cal.intraday_grid(date(2024, 1, 2), Frequency.M1)[:2]
        axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=ts)
        df = pd.DataFrame(
            {
                "datetime": [ts[0], ts[0], ts[1], ts[1]],
                "instrument": ["b", "a", "b", "a"],
                "close": [2.0, 1.0, 4.0, 3.0],
                "volume": [20.0, 10.0, 40.0, 30.0],
            }
        )
        panel = PanelBlockDense.from_dataframe(
            df,
            axis=axis,
            fields=("close", "volume"),
            instruments=("a", "b"),
        )
        assert panel.field("close").tolist() == [[1.0, 3.0], [2.0, 4.0]]

        out = panel.to_dataframe()
        assert out.loc[(ts[1], "a"), "volume"] == 30.0

    def test_indexed_duplicate_rows_rejected(self) -> None:
        cal = Calendar.a_share()
        ts = cal.intraday_grid(date(2024, 1, 2), Frequency.M1)[:1]
        axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=ts)
        df = pd.DataFrame(
            {
                "datetime": [ts[0], ts[0]],
                "instrument": ["a", "a"],
                "close": [1.0, 2.0],
            }
        )
        block = PanelBlockIndexed.from_dataframe(df)
        with pytest.raises(ValueError):
            PanelBlockDense.from_indexed(block, axis=axis, fields=("close",), instruments=("a",))
