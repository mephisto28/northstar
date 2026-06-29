"""Tests for the ``TickBlock`` container."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from northstar.core.tick import TickBlock


def _ts(*hms: tuple[int, int, int], d: date = date(2024, 8, 9)) -> np.ndarray:
    base = np.datetime64(d, "ns")
    return np.array(
        [base + np.timedelta64(h * 3600 + m * 60 + s, "s") for h, m, s in hms],
        dtype="datetime64[ns]",
    )


class TestTickBlockConstruction:
    def test_basic_block(self) -> None:
        ts = _ts((9, 30, 0), (9, 30, 5), (9, 31, 0))
        block = TickBlock.from_columns(
            date=date(2024, 8, 9),
            instruments=("sz000001",),
            timestamp=ts,
            inst_code=np.array([0, 0, 0], dtype=np.int32),
            columns={"now": np.array([10.0, 10.1, 10.2])},
        )
        assert block.n_rows == 3
        assert block.fields == ("now",)
        assert block.column("now")[1] == 10.1

    def test_immutability(self) -> None:
        ts = _ts((9, 30, 0))
        block = TickBlock.from_columns(
            date=date(2024, 8, 9),
            instruments=("sz000001",),
            timestamp=ts,
            inst_code=np.array([0], dtype=np.int32),
            columns={"now": np.array([10.0])},
        )
        with pytest.raises(ValueError):
            block.timestamp[0] = np.datetime64("2024-08-09T10:00:00", "ns")
        with pytest.raises(ValueError):
            block.column("now")[0] = 1.0

    def test_rejects_unsorted_instruments(self) -> None:
        ts = _ts((9, 30, 0), (9, 30, 1))
        with pytest.raises(ValueError):
            TickBlock.from_columns(
                date=date(2024, 8, 9),
                instruments=("sz000002", "sz000001"),  # not sorted
                timestamp=ts,
                inst_code=np.array([0, 1], dtype=np.int32),
                columns={"now": np.array([1.0, 2.0])},
            )

    def test_rejects_column_length_mismatch(self) -> None:
        ts = _ts((9, 30, 0), (9, 30, 1))
        with pytest.raises(ValueError):
            TickBlock.from_columns(
                date=date(2024, 8, 9),
                instruments=("sz000001",),
                timestamp=ts,
                inst_code=np.array([0, 0], dtype=np.int32),
                columns={"now": np.array([1.0])},  # wrong length
            )

    def test_rejects_unsorted_rows(self) -> None:
        ts = _ts((9, 31, 0), (9, 30, 0))  # descending within instrument
        with pytest.raises(ValueError):
            TickBlock.from_columns(
                date=date(2024, 8, 9),
                instruments=("sz000001",),
                timestamp=ts,
                inst_code=np.array([0, 0], dtype=np.int32),
                columns={"now": np.array([1.0, 2.0])},
            )


class TestGroupSlices:
    def test_slices_per_instrument(self) -> None:
        ts = _ts((9, 30, 0), (9, 30, 1), (9, 30, 0), (9, 30, 0))
        block = TickBlock.from_columns(
            date=date(2024, 8, 9),
            instruments=("sz000001", "sz000002", "sz000003"),
            timestamp=ts,
            inst_code=np.array([0, 0, 1, 2], dtype=np.int32),
            columns={"now": np.array([1.0, 2.0, 3.0, 4.0])},
        )
        slices = list(block.group_slices())
        assert slices == [(0, 0, 2), (1, 2, 3), (2, 3, 4)]

    def test_empty_block(self) -> None:
        block = TickBlock.from_columns(
            date=date(2024, 8, 9),
            instruments=(),
            timestamp=np.array([], dtype="datetime64[ns]"),
            inst_code=np.array([], dtype=np.int32),
            columns={"now": np.array([], dtype=np.float64)},
        )
        assert list(block.group_slices()) == []
        assert block.n_rows == 0
