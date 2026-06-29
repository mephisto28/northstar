"""``TickBlock``: single-day irregular tick event stream container.

Tick is *not* a dense ``(F, N, T)`` panel and is never densified onto a shared
time axis — instrument timestamps are irregular and a single day spans millions
of rows across thousands of instruments. ``TickBlock`` is the third panel
sibling alongside ``PanelBlockDense`` (compute representation) and
``PanelBlockIndexed`` (densifiable IO-edge representation): a columnar,
``(instrument, timestamp)``-sorted block that exists only between "read tick"
and "aggregate to bars". See ``docs/core-design/tick.md``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date as date_t

import numpy as np


@dataclass(frozen=True, slots=True)
class TickBlock:
    """One day of irregular tick events for one or more instruments.

    Layout is columnar and sorted by ``(inst_code, timestamp)`` so an
    aggregation kernel can slice each instrument's contiguous event run with
    zero copies via :meth:`group_slices`.

    Fields
    ------
    date:
        The single calendar day all events fall on.
    instruments:
        Sorted, unique instrument ids present in this block. ``inst_code``
        indexes into this tuple.
    timestamp:
        ``datetime64[ns]`` array, one entry per event row.
    inst_code:
        ``int32`` array, same length as ``timestamp``; row -> instrument index.
    columns:
        Mapping field-name -> 1D array, each the same length as ``timestamp``.
    axis_tz:
        IANA zone the timestamps are localized to (stored separately, like
        ``TimeAxis.tz``).
    schema_version:
        Tick provider schema version, carried so aggregation jobs can branch on
        format evolution (depth levels, renamed fields).
    """

    date: date_t
    instruments: tuple[str, ...]
    timestamp: np.ndarray
    inst_code: np.ndarray
    columns: Mapping[str, np.ndarray]
    axis_tz: str = "Asia/Shanghai"
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        if self.timestamp.dtype != np.dtype("datetime64[ns]"):
            raise ValueError(
                f"TickBlock.timestamp must be datetime64[ns], got {self.timestamp.dtype}"
            )
        if self.timestamp.ndim != 1:
            raise ValueError(
                f"TickBlock.timestamp must be 1D, got shape {self.timestamp.shape}"
            )
        n = self.timestamp.size
        if self.inst_code.shape != (n,):
            raise ValueError(
                f"inst_code shape {self.inst_code.shape} != timestamp ({n},)"
            )
        if self.inst_code.dtype != np.dtype("int32"):
            raise ValueError(f"inst_code must be int32, got {self.inst_code.dtype}")
        if list(self.instruments) != sorted(set(self.instruments)):
            raise ValueError("TickBlock.instruments must be sorted and unique")
        for name, arr in self.columns.items():
            if arr.shape != (n,):
                raise ValueError(
                    f"column {name!r} shape {arr.shape} != timestamp ({n},)"
                )
        if n:
            if self.inst_code.min() < 0 or self.inst_code.max() >= len(self.instruments):
                raise ValueError("inst_code out of range for instruments")
            # Sorted by (inst_code, timestamp): inst_code non-decreasing, and
            # within a run of equal inst_code the timestamp non-decreasing.
            code_diff = np.diff(self.inst_code.astype(np.int64))
            if np.any(code_diff < 0):
                raise ValueError("TickBlock rows must be sorted by inst_code")
            ts_diff = np.diff(self.timestamp.view("int64"))
            same_inst = code_diff == 0
            if np.any(same_inst & (ts_diff < 0)):
                raise ValueError(
                    "TickBlock rows must be sorted by timestamp within each instrument"
                )
        # Lock storage against accidental mutation, mirroring the dense panels.
        self.timestamp.setflags(write=False)
        self.inst_code.setflags(write=False)
        for arr in self.columns.values():
            arr.setflags(write=False)

    @property
    def n_rows(self) -> int:
        return int(self.timestamp.size)

    @property
    def fields(self) -> tuple[str, ...]:
        return tuple(self.columns.keys())

    def column(self, name: str) -> np.ndarray:
        try:
            return self.columns[name]
        except KeyError as exc:
            raise KeyError(f"column {name!r} not in tick fields {self.fields}") from exc

    def group_slices(self) -> Iterator[tuple[int, int, int]]:
        """Yield ``(inst_index, lo, hi)`` for each instrument's contiguous run.

        ``lo``/``hi`` are row offsets into the columnar arrays; ``hi`` is
        exclusive. Instruments with no rows are skipped. Because rows are sorted
        by ``inst_code`` first, each instrument occupies one contiguous range.
        """
        n = self.inst_code.size
        if n == 0:
            return
        codes = self.inst_code
        # Boundaries where inst_code changes.
        change = np.nonzero(np.diff(codes))[0] + 1
        starts = np.concatenate(([0], change))
        ends = np.concatenate((change, [n]))
        for lo, hi in zip(starts.tolist(), ends.tolist(), strict=True):
            yield int(codes[lo]), int(lo), int(hi)

    @classmethod
    def from_columns(
        cls,
        *,
        date: date_t,
        instruments: tuple[str, ...],
        timestamp: np.ndarray,
        inst_code: np.ndarray,
        columns: Mapping[str, np.ndarray],
        axis_tz: str = "Asia/Shanghai",
        schema_version: str = "1.0",
    ) -> TickBlock:
        return cls(
            date=date,
            instruments=tuple(instruments),
            timestamp=np.ascontiguousarray(timestamp),
            inst_code=np.ascontiguousarray(inst_code, dtype=np.int32),
            columns={k: np.ascontiguousarray(v) for k, v in columns.items()},
            axis_tz=axis_tz,
            schema_version=schema_version,
        )
