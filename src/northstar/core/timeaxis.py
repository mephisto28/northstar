"""TimeAxis: ``(tz, session_def, freq, timestamps)`` 4-tuple shared by all panels."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from northstar.core.calendar import SessionDef
from northstar.core.domain import Frequency


@dataclass(frozen=True, slots=True)
class TimeAxis:
    """Strictly increasing, unique datetime64[ns] axis with attached metadata."""

    tz: str
    session: SessionDef
    freq: Frequency
    timestamps: np.ndarray  # dtype=datetime64[ns]

    def __post_init__(self) -> None:
        ts = self.timestamps
        if ts.dtype != np.dtype("datetime64[ns]"):
            raise TypeError(
                f"TimeAxis.timestamps must be datetime64[ns], got {ts.dtype}"
            )
        if ts.ndim != 1:
            raise ValueError(f"TimeAxis.timestamps must be 1D, got shape {ts.shape}")
        if ts.size > 1:
            diffs = np.diff(ts.view("int64"))
            if not np.all(diffs > 0):
                raise ValueError("TimeAxis.timestamps must be strictly increasing")

    def __len__(self) -> int:
        return int(self.timestamps.size)

    @property
    def size(self) -> int:
        return int(self.timestamps.size)

    def slice(self, lo: np.datetime64 | None, hi: np.datetime64 | None) -> TimeAxis:
        """Half-open in-bounds slice: returns timestamps with ``lo <= ts < hi``."""
        ts = self.timestamps
        mask = np.ones(ts.size, dtype=bool)
        if lo is not None:
            mask &= ts >= lo
        if hi is not None:
            mask &= ts < hi
        return TimeAxis(tz=self.tz, session=self.session, freq=self.freq, timestamps=ts[mask])

    def index_of(self, ts: np.datetime64) -> int:
        idx = int(np.searchsorted(self.timestamps, ts, side="left"))
        if idx >= self.timestamps.size or self.timestamps[idx] != ts:
            raise KeyError(f"timestamp {ts!r} not on axis")
        return idx
