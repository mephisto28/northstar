"""Panel containers.

``PanelBlockIndexed`` is the pandas-facing representation used by fast storage
adapters. ``PanelBlockDense`` is the compute representation: contiguous numpy data
in ``(F, N, T)`` layout. Conversion between the two is intentionally explicit
and uses a numba kernel when numba is installed.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, cast

import numpy as np
import pandas as pd

from northstar.core.timeaxis import TimeAxis

try:  # pragma: no cover - exercised through the compiled function when present
    from numba import njit as _numba_njit
except ImportError:  # pragma: no cover
    _numba_njit = None


_TS_COL = "datetime"
_INST_COL = "instrument"
_DensifyFn = Callable[[np.ndarray, np.ndarray, np.ndarray, np.ndarray], None]


def _densify_numeric_python(
    out: np.ndarray,
    values: np.ndarray,
    inst_codes: np.ndarray,
    time_codes: np.ndarray,
) -> None:
    for r in range(values.shape[0]):
        inst = inst_codes[r]
        ts = time_codes[r]
        if inst < 0 or ts < 0:
            continue
        for f in range(values.shape[1]):
            out[f, inst, ts] = values[r, f]


if _numba_njit is not None:
    _densify_numeric_impl = cast(
        _DensifyFn,
        _numba_njit(cache=True)(_densify_numeric_python),
    )
else:
    _densify_numeric_impl = _densify_numeric_python


def _as_datetime64_ns(values: pd.Index | pd.Series | np.ndarray) -> np.ndarray:
    return pd.to_datetime(values).to_numpy(dtype="datetime64[ns]", copy=False)


def _validate_indexed_frame(data: pd.DataFrame | pd.Series) -> None:
    if not isinstance(data.index, pd.MultiIndex):
        raise ValueError("panel dataframe must use a MultiIndex")
    if list(data.index.names[:2]) != [_TS_COL, _INST_COL]:
        raise ValueError(
            f"panel index levels must be ({_TS_COL!r}, {_INST_COL!r}), "
            f"got {data.index.names}"
        )


@dataclass(slots=True)
class PanelSeriesIndexed:
    """One pandas-indexed panel field.

    The index is always ``(datetime, instrument)``. This class is deliberately
    lightweight; adapters use it for field-level joins and filters before
    materialising a dense compute panel.
    """

    data: pd.Series
    field: str
    order: str = "none"

    def __post_init__(self) -> None:
        _validate_indexed_frame(self.data)

    @property
    def datetimes(self) -> pd.Index:
        return self.data.index.get_level_values(_TS_COL)

    @property
    def instruments(self) -> pd.Index:
        return self.data.index.get_level_values(_INST_COL)


@dataclass(slots=True)
class PanelBlockIndexed:
    """Pandas long panel: rows indexed by ``(datetime, instrument)``, columns fields."""

    data: pd.DataFrame
    order: str = "none"

    def __post_init__(self) -> None:
        _validate_indexed_frame(self.data)
        if len(set(self.data.columns)) != len(self.data.columns):
            raise ValueError(f"duplicate fields: {tuple(self.data.columns)}")

    @property
    def fields(self) -> tuple[str, ...]:
        return tuple(str(c) for c in self.data.columns)

    @property
    def datetimes(self) -> pd.Index:
        return self.data.index.get_level_values(_TS_COL)

    @property
    def instruments(self) -> pd.Index:
        return self.data.index.get_level_values(_INST_COL)

    def __len__(self) -> int:
        return len(self.data)

    def ensure_order(self, order: str) -> None:
        if order == "datetime-first":
            self.data = self.data.sort_index(level=[0, 1])
        elif order == "instrument-first":
            self.data = self.data.reorder_levels([_INST_COL, _TS_COL]).sort_index()
            self.data = self.data.reorder_levels([_TS_COL, _INST_COL])
        elif order != "none":
            raise ValueError(f"invalid panel order: {order!r}")
        self.order = order

    def between(
        self,
        start_date: date | str | None = None,
        end_date: date | str | None = None,
    ) -> PanelBlockIndexed:
        self.ensure_order("datetime-first")
        return type(self)(self.data.loc[start_date:end_date], order="datetime-first")

    def get_field(self, field_name: str) -> PanelSeriesIndexed:
        if field_name not in self.data.columns:
            raise KeyError(f"field {field_name!r} not in panel fields {self.fields}")
        return PanelSeriesIndexed(self.data[field_name], field=field_name, order=self.order)

    def select_fields(self, fields: tuple[str, ...] | list[str]) -> PanelBlockIndexed:
        return type(self)(self.data.loc[:, list(fields)], order=self.order)

    def filter_instruments(self, instruments: tuple[str, ...] | list[str]) -> PanelBlockIndexed:
        allowed = set(instruments)
        mask = self.instruments.map(allowed.__contains__).to_numpy(dtype=bool, copy=False)
        return type(self)(self.data.loc[mask], order=self.order)

    def merge(
        self,
        other: PanelBlockIndexed | PanelSeriesIndexed,
        *,
        how: Literal["left", "right", "outer", "inner"] = "left",
    ) -> PanelBlockIndexed:
        return type(self)(self.data.join(other.data, how=how), order=self.order)

    def to_dense(
        self,
        *,
        axis: TimeAxis,
        fields: tuple[str, ...] | None = None,
        instruments: tuple[str, ...] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> PanelBlockDense:
        return PanelBlockDense.from_indexed(
            self,
            axis=axis,
            fields=fields,
            instruments=instruments,
            metadata=metadata,
        )

    @classmethod
    def from_dataframe(cls, df: pd.DataFrame, *, src: str = "dataframe") -> PanelBlockIndexed:
        if isinstance(df.index, pd.MultiIndex):
            if list(df.index.names[:2]) != [_TS_COL, _INST_COL]:
                raise ValueError(
                    f"{src}: MultiIndex must be ({_TS_COL!r}, {_INST_COL!r}), "
                    f"got {df.index.names}"
                )
            out = df.copy(deep=False)
        else:
            datetime_col = _TS_COL if _TS_COL in df.columns else None
            if datetime_col is None and "timestamp" in df.columns:
                datetime_col = "timestamp"
            if datetime_col is None:
                raise ValueError(f"{src}: missing datetime/timestamp column")
            instrument_col = _INST_COL if _INST_COL in df.columns else None
            if instrument_col is None and "stock_code" in df.columns:
                instrument_col = "stock_code"
            if instrument_col is None:
                raise ValueError(f"{src}: missing instrument/stock_code column")
            out = df.set_index([datetime_col, instrument_col], drop=True)
            out.index.names = [_TS_COL, _INST_COL]

        dt_values = _as_datetime64_ns(out.index.get_level_values(_TS_COL))
        inst_values = out.index.get_level_values(_INST_COL).astype(str).to_numpy(
            dtype=object,
            copy=False,
        )
        out.index = pd.MultiIndex.from_arrays(
            [dt_values, inst_values],
            names=[_TS_COL, _INST_COL],
        )
        return cls(out, order="datetime-first")


@dataclass(frozen=True, slots=True)
class PanelBlockDense:
    """3-dimensional panel of shape ``(F, N, T)``.

    Axes:
      - F : fields
      - N : instruments (sorted)
      - T : timestamps (TimeAxis)

    Storage is owned; callers must not mutate ``data`` in place. Use
    ``PanelBlockDense.from_arrays`` for typed construction.
    """

    data: np.ndarray
    fields: tuple[str, ...]
    instruments: tuple[str, ...]
    axis: TimeAxis
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.data.ndim != 3:
            raise ValueError(
                f"PanelBlockDense.data must be 3D (F,N,T), got shape {self.data.shape}"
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
    ) -> PanelBlockDense:
        return cls(
            data=np.ascontiguousarray(data),
            fields=tuple(fields),
            instruments=tuple(instruments),
            axis=axis,
            metadata=dict(metadata or {}),
        )

    @classmethod
    def from_indexed(
        cls,
        block: PanelBlockIndexed,
        *,
        axis: TimeAxis,
        fields: tuple[str, ...] | None = None,
        instruments: tuple[str, ...] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> PanelBlockDense:
        chosen_fields = fields or block.fields
        for name in chosen_fields:
            if name not in block.data.columns:
                raise KeyError(f"field {name!r} not in indexed panel fields {block.fields}")

        if instruments is None:
            inst_values = block.instruments.astype(str)
            instruments = tuple(sorted(set(inst_values.tolist())))
        elif tuple(instruments) != tuple(sorted(set(instruments))):
            raise ValueError("instruments must be sorted and unique")

        inst_cat = pd.Categorical(
            block.instruments.astype(str),
            categories=list(instruments),
            ordered=True,
        )
        inst_codes = inst_cat.codes.astype(np.int64, copy=False)

        row_ts = _as_datetime64_ns(block.datetimes)
        axis_ns = axis.timestamps.astype("datetime64[ns]").view("int64")
        row_ns = row_ts.view("int64")
        time_codes = np.searchsorted(axis_ns, row_ns).astype(np.int64, copy=False)
        valid_time = time_codes < axis_ns.size
        if axis_ns.size:
            valid_time &= axis_ns[np.clip(time_codes, 0, axis_ns.size - 1)] == row_ns
        elif row_ns.size:
            valid_time &= False
        if not np.all(valid_time):
            bad = row_ts[~valid_time][:3]
            raise ValueError(f"indexed panel contains timestamps outside axis: {bad}")

        valid_inst = inst_codes >= 0
        valid = valid_time & valid_inst
        if np.any(valid):
            linear = inst_codes[valid] * max(axis.size, 1) + time_codes[valid]
            if np.unique(linear).size != linear.size:
                raise ValueError("indexed panel has duplicate (datetime, instrument) rows")

        values = block.data.loc[:, list(chosen_fields)].to_numpy(
            dtype=np.float64,
            copy=False,
        )
        out = np.full(
            (len(chosen_fields), len(instruments), axis.size),
            np.nan,
            dtype=np.float64,
        )
        _densify_numeric_impl(out, values, inst_codes, time_codes)
        return cls.from_arrays(
            out,
            fields=tuple(chosen_fields),
            instruments=tuple(instruments),
            axis=axis,
            metadata=metadata,
        )

    @classmethod
    def from_dataframe(
        cls,
        df: pd.DataFrame,
        *,
        axis: TimeAxis,
        fields: tuple[str, ...] | None = None,
        instruments: tuple[str, ...] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> PanelBlockDense:
        return cls.from_indexed(
            PanelBlockIndexed.from_dataframe(df),
            axis=axis,
            fields=fields,
            instruments=instruments,
            metadata=metadata,
        )

    # ---- shape ---------------------------------------------------------------

    @property
    def shape(self) -> tuple[int, int, int]:
        f, n, t = self.data.shape
        return (int(f), int(n), int(t))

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
        return cast(np.ndarray, view)

    def select_fields(self, fields: tuple[str, ...]) -> PanelBlockDense:
        idxs = [self.fields.index(f) for f in fields]
        return PanelBlockDense.from_arrays(
            self.data[idxs, :, :],
            fields=tuple(fields),
            instruments=self.instruments,
            axis=self.axis,
            metadata=self.metadata,
        )

    def slice_time(self, lo: np.datetime64 | None, hi: np.datetime64 | None) -> PanelBlockDense:
        new_axis = self.axis.slice(lo, hi)
        ts = self.axis.timestamps
        mask = np.ones(ts.size, dtype=bool)
        if lo is not None:
            mask &= ts >= lo
        if hi is not None:
            mask &= ts < hi
        return PanelBlockDense.from_arrays(
            self.data[:, :, mask],
            fields=self.fields,
            instruments=self.instruments,
            axis=new_axis,
            metadata=self.metadata,
        )

    def to_dataframe(self, *, drop_all_nan: bool = False) -> pd.DataFrame:
        """Materialise as a pandas ``(datetime, instrument)`` indexed frame."""
        n_t = self.n_timestamps
        n_i = self.n_instruments
        if n_t == 0 or n_i == 0:
            index = pd.MultiIndex.from_arrays([[], []], names=[_TS_COL, _INST_COL])
            return pd.DataFrame(index=index, columns=list(self.fields), dtype=np.float64)

        data_2d = np.transpose(self.data, (2, 1, 0)).reshape(n_t * n_i, self.n_fields)
        index = pd.MultiIndex.from_product(
            [self.axis.timestamps, self.instruments],
            names=[_TS_COL, _INST_COL],
        )
        df = pd.DataFrame(data_2d, index=index, columns=list(self.fields))
        if drop_all_nan:
            df = df.dropna(axis=0, how="all")
        return df

    def to_indexed(self, *, drop_all_nan: bool = False) -> PanelBlockIndexed:
        return PanelBlockIndexed(self.to_dataframe(drop_all_nan=drop_all_nan), order="datetime-first")


@dataclass(frozen=True, slots=True)
class IntradayPanel:
    """Single-day intraday panel wrapper.

    The underlying ``PanelBlockDense`` has ``axis.freq`` intraday and its timestamps
    all fall on the same calendar date.
    """

    panel: PanelBlockDense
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
