"""Panel containers.

A single ``DensePanel(data, fields, instruments, axis, metadata)`` is the
process-wide container. ``IntradayPanel`` / ``DailyWindow`` / ``DailyRow``
are semantic wrappers — they reuse DensePanel's storage and add shape
constraints.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from northstar.core.timeaxis import TimeAxis


@dataclass(frozen=True, slots=True)
class DensePanel:
    """3-dimensional panel of shape ``(F, N, T)``.

    Axes:
      - F : fields
      - N : instruments (sorted)
      - T : timestamps (TimeAxis)

    Storage is owned; callers must not mutate ``data`` in place. Use
    ``DensePanel.from_arrays`` for typed construction.
    """

    data: np.ndarray
    fields: tuple[str, ...]
    instruments: tuple[str, ...]
    axis: TimeAxis
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.data.ndim != 3:
            raise ValueError(
                f"DensePanel.data must be 3D (F,N,T), got shape {self.data.shape}"
            )
        f, n, t = self.data.shape
        if f != len(self.fields):
            raise ValueError(
                f"fields dim mismatch: data has {f} fields but {len(self.fields)} names"
            )
        if n != len(self.instruments):
            raise ValueError(
                f"instrument dim mismatch: data has {n}, names has {len(self.instruments)}"
            )
        if t != self.axis.size:
            raise ValueError(
                f"time dim mismatch: data has {t}, axis has {self.axis.size}"
            )
        if list(self.instruments) != sorted(set(self.instruments)):
            raise ValueError("instruments must be sorted and unique")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError(f"duplicate fields: {self.fields}")
        # Make the storage non-writeable to prevent accidental in-place mutation.
        self.data.setflags(write=False)

    @classmethod
    def from_arrays(
        cls,
        data: np.ndarray,
        *,
        fields: tuple[str, ...],
        instruments: tuple[str, ...],
        axis: TimeAxis,
        metadata: Mapping[str, Any] | None = None,
    ) -> DensePanel:
        return cls(
            data=np.ascontiguousarray(data),
            fields=tuple(fields),
            instruments=tuple(instruments),
            axis=axis,
            metadata=dict(metadata or {}),
        )

    # ---- shape ---------------------------------------------------------------

    @property
    def shape(self) -> tuple[int, int, int]:
        return tuple(self.data.shape)  # type: ignore[return-value]

    @property
    def n_fields(self) -> int:
        return len(self.fields)

    @property
    def n_instruments(self) -> int:
        return len(self.instruments)

    @property
    def n_timestamps(self) -> int:
        return self.axis.size

    # ---- views ---------------------------------------------------------------

    def field(self, name: str) -> np.ndarray:
        """Return the ``(N, T)`` slice for one field. Read-only."""
        try:
            i = self.fields.index(name)
        except ValueError as exc:
            raise KeyError(f"field {name!r} not in panel fields {self.fields}") from exc
        view = self.data[i]
        view.setflags(write=False)
        return view

    def select_fields(self, fields: tuple[str, ...]) -> DensePanel:
        idxs = [self.fields.index(f) for f in fields]
        return DensePanel.from_arrays(
            self.data[idxs, :, :],
            fields=tuple(fields),
            instruments=self.instruments,
            axis=self.axis,
            metadata=self.metadata,
        )

    def slice_time(self, lo: np.datetime64 | None, hi: np.datetime64 | None) -> DensePanel:
        new_axis = self.axis.slice(lo, hi)
        ts = self.axis.timestamps
        mask = np.ones(ts.size, dtype=bool)
        if lo is not None:
            mask &= ts >= lo
        if hi is not None:
            mask &= ts < hi
        return DensePanel.from_arrays(
            self.data[:, :, mask],
            fields=self.fields,
            instruments=self.instruments,
            axis=new_axis,
            metadata=self.metadata,
        )


@dataclass(frozen=True, slots=True)
class IntradayPanel:
    """Single-day intraday panel wrapper.

    The underlying ``DensePanel`` has ``axis.freq`` intraday and its timestamps
    all fall on the same calendar date.
    """

    panel: DensePanel
    date: date

    def __post_init__(self) -> None:
        if not self.panel.axis.freq.is_intraday:
            raise ValueError(
                f"IntradayPanel requires intraday freq, got {self.panel.axis.freq}"
            )

    @property
    def data(self) -> np.ndarray:
        return self.panel.data


@dataclass(frozen=True, slots=True)
class DailyWindow:
    """Window of daily values for a single field.

    Shape ``(W, N)``: W window length, N instruments. Always immutable.
    """

    values: np.ndarray  # (W, N)
    field_name: str
    dates: tuple[date, ...]
    instruments: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.values.ndim != 2:
            raise ValueError(f"DailyWindow.values must be 2D, got {self.values.shape}")
        w, n = self.values.shape
        if w != len(self.dates):
            raise ValueError(
                f"date dim mismatch: values has {w}, dates has {len(self.dates)}"
            )
        if n != len(self.instruments):
            raise ValueError(
                f"instrument dim mismatch: values has {n}, names has {len(self.instruments)}"
            )
        self.values.setflags(write=False)

    @property
    def window(self) -> int:
        return int(self.values.shape[0])


@dataclass(frozen=True, slots=True)
class DailyRow:
    """One-day row of derived output: ``(F, N)`` values for one date."""

    date: date
    fields: tuple[str, ...]
    instruments: tuple[str, ...]
    values: np.ndarray  # (F, N)

    def __post_init__(self) -> None:
        if self.values.ndim != 2:
            raise ValueError(f"DailyRow.values must be 2D, got {self.values.shape}")
        f, n = self.values.shape
        if f != len(self.fields):
            raise ValueError(
                f"field dim mismatch: values has {f}, fields has {len(self.fields)}"
            )
        if n != len(self.instruments):
            raise ValueError(
                f"instrument dim mismatch: values has {n}, names has {len(self.instruments)}"
            )
        if list(self.instruments) != sorted(set(self.instruments)):
            raise ValueError("instruments must be sorted and unique")
        self.values.setflags(write=False)
