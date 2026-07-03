"""Local parquet ``DataLoader`` + ``FactorSink`` + ``DerivedSink``.

Long-table on disk: ``(datetime, instrument, <field>...)``. We pivot to a
``(F, N, T)`` numpy panel inside the inner core. Atomic writes: every save
goes through ``<file>.tmp`` then rename.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from adapters.storage.pathing import DataRoot
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import DataContractError
from northstar.core.panel import DailyRow, PanelBlockDense, PanelBlockIndexed
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.data.request import DataRequest
from northstar.data.schemas import SchemaRegistry
from northstar.data.write_meta import FileHasher, WriteMeta
from northstar.derived.sink import DerivedSink
from northstar.registry.hashing import file_content_hash

_TS_COL = "datetime"
_INST_COL = "instrument"


def _atomic_write_parquet(
    table: pa.Table,
    target: Path,
    *,
    meta: Mapping[str, str] | None = None,
) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if meta:
        existing = table.schema.metadata or {}
        merged: dict[bytes, bytes] = {bytes(k): bytes(v) for k, v in existing.items()}
        for k, v in meta.items():
            merged[k.encode("utf-8")] = v.encode("utf-8")
        table = table.replace_schema_metadata(merged)
    tmp = target.with_suffix(target.suffix + ".tmp")
    pq.write_table(table, tmp, compression="zstd")  # type: ignore[no-untyped-call]
    os.replace(tmp, target)


def _atomic_write_parquet_frame(
    df: pd.DataFrame,
    target: Path,
    *,
    meta: Mapping[str, str] | None = None,
) -> None:
    table = pa.Table.from_pandas(df, preserve_index=False)
    _atomic_write_parquet(table, target, meta=meta)


# ---- panel <-> table conversion --------------------------------------------


def _panel_to_dataframe(panel: PanelBlockDense, *, drop_all_nan: bool = False) -> pd.DataFrame:
    return panel.to_dataframe(drop_all_nan=drop_all_nan).reset_index()


def _dataframe_to_panel(
    df: pd.DataFrame,
    *,
    axis: TimeAxis,
    expected_fields: tuple[str, ...] | None,
    instruments: tuple[str, ...] | None,
    metadata: Mapping[str, Any],
) -> PanelBlockDense:
    available = [c for c in df.columns if c not in {_TS_COL, _INST_COL}]
    fields = tuple(expected_fields) if expected_fields else tuple(available)
    for f in fields:
        if f not in available:
            raise DataContractError(f"field {f!r} missing from parquet data")
    if instruments is None:
        instruments = tuple(sorted(df[_INST_COL].astype(str).unique().tolist()))
    try:
        return PanelBlockDense.from_dataframe(
            df.loc[:, [_TS_COL, _INST_COL, *fields]],
            axis=axis,
            fields=fields,
            instruments=instruments,
            metadata=dict(metadata),
        )
    except (KeyError, ValueError) as exc:
        raise DataContractError(str(exc)) from exc


def _read_parquet_frame(path: Path, *, columns: list[str]) -> pd.DataFrame:
    try:
        return pd.read_parquet(
            str(path),
            engine="pyarrow",
            columns=columns,
            to_pandas_kwargs={},
        )
    except Exception as exc:
        raise DataContractError(f"failed reading {path}: {exc}") from exc


def _daily_row_to_dataframe(row: DailyRow) -> pd.DataFrame:
    df = pd.DataFrame(
        {
            _TS_COL: np.array(
                [np.datetime64(row.date, "ns")] * len(row.instruments),
                dtype="datetime64[ns]",
            ),
            _INST_COL: list(row.instruments),
        }
    )
    for fi, fname in enumerate(row.fields):
        df[fname] = row.values[fi].astype(np.float64, copy=False)
    return df


# ---- loader ----------------------------------------------------------------


class ParquetDataLoader:
    """Local parquet implementation of ``DataLoader``."""

    def __init__(
        self,
        *,
        root: DataRoot,
        calendar: Calendar,
        registry: SchemaRegistry,
        derived_versions: Mapping[str, str] | None = None,
    ) -> None:
        self.root = root
        self.calendar = calendar
        self.registry = registry
        self._derived_versions: dict[str, str] = dict(derived_versions or {})

    def configure_derived_version(self, namespace: str, version: str) -> None:
        self._derived_versions[namespace] = version

    def artifact_version(self, key: DatasetKey) -> str | None:
        """Version to resolve a dataset's artifact with (None for raw inputs).

        Mirrors ``_resolve_path``: derived jobs and per-family style factors are
        versioned; raw daily/intraday/tick are not. Lets lineage code stamp the
        correct ``input_hashes`` instead of guessing the consumer's version.
        """
        schema = self.registry.require(key)
        if schema.source == "derived" or getattr(schema, "category", None) == "style":
            return self._derived_versions.get(key.namespace)
        return None

    def _resolve_path(self, key: DatasetKey, d: date) -> Path:
        schema = self.registry.require(key)
        ns = key.namespace
        # Derived jobs and per-family style factors both materialise daily rows
        # into the versioned derived directory.
        if schema.source == "derived" or getattr(schema, "category", None) == "style":
            version = self._derived_versions.get(ns)
            if version is None:
                raise DataContractError(
                    f"no derived version configured for {ns!r}"
                )
            return self.root.derived_file(key.namespace_key, version, d)
        if key.frequency is Frequency.TICK:
            return self.root.raw_tick(key, d)
        if key.frequency.is_intraday:
            return self.root.raw_intraday(key, d)
        return self.root.raw_daily(key, d)

    def load(self, request: DataRequest) -> PanelBlockDense:
        schema = self.registry.require(request.key)
        fields = request.fields or tuple(schema.field_names)
        dates: tuple[date, ...]
        if request.is_single_day:
            assert request.date is not None
            dates = (request.date,)
        else:
            start, end = request.date_range
            dates = self.calendar.sessions_between(start, end)
        if not dates:
            return self._empty_panel(request, fields)

        timestamps = self._build_timestamps(request.key, dates)
        axis = TimeAxis(
            tz=self.calendar.tz,
            session=self.calendar.session_def,
            freq=request.key.frequency,
            timestamps=timestamps,
        )
        frames: list[pd.DataFrame] = []
        for d in dates:
            path = self._resolve_path(request.key, d)
            if not path.exists():
                raise DataContractError(f"missing data file: {path}")
            frame = _read_parquet_frame(path, columns=[_TS_COL, _INST_COL, *fields])
            if request.instruments is not None:
                frame = frame[frame[_INST_COL].isin(request.instruments)]
            frames.append(frame)
        merged = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]

        instruments = request.instruments
        if instruments is None:
            instruments = tuple(sorted(merged[_INST_COL].astype(str).unique().tolist()))
        return _dataframe_to_panel(
            merged,
            axis=axis,
            expected_fields=fields,
            instruments=instruments,
            metadata={
                "source_paths": [str(self._resolve_path(request.key, d)) for d in dates]
            },
        )

    def load_frame(self, request: DataRequest) -> PanelBlockIndexed:
        """Load parquet data as pandas indexed panel without dense conversion."""
        schema = self.registry.require(request.key)
        fields = request.fields or tuple(schema.field_names)
        dates: tuple[date, ...]
        if request.is_single_day:
            assert request.date is not None
            dates = (request.date,)
        else:
            start, end = request.date_range
            dates = self.calendar.sessions_between(start, end)
        if not dates:
            empty_index = pd.MultiIndex.from_arrays([[], []], names=[_TS_COL, _INST_COL])
            return PanelBlockIndexed(pd.DataFrame(index=empty_index, columns=list(fields)))

        frames: list[pd.DataFrame] = []
        for d in dates:
            path = self._resolve_path(request.key, d)
            if not path.exists():
                raise DataContractError(f"missing data file: {path}")
            frame = _read_parquet_frame(path, columns=[_TS_COL, _INST_COL, *fields])
            if request.instruments is not None:
                frame = frame[frame[_INST_COL].isin(request.instruments)]
            frames.append(frame)
        merged = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
        return PanelBlockIndexed.from_dataframe(merged, src=request.key.name)

    def save(
        self,
        panel: PanelBlockDense,
        *,
        key: DatasetKey,
        date: date,
        overwrite: bool = False,
    ) -> None:
        schema = self.registry.require(key)
        for f in panel.fields:
            if not schema.has_field(f):
                raise DataContractError(
                    f"panel field {f!r} not in schema {schema.key.name}"
                )
        path = self._resolve_path(key, date)
        if path.exists() and not overwrite:
            raise DataContractError(f"file exists and overwrite=False: {path}")
        _atomic_write_parquet_frame(_panel_to_dataframe(panel), path)

    def save_frame(
        self,
        frame: PanelBlockIndexed,
        *,
        key: DatasetKey,
        date: date,
        overwrite: bool = False,
    ) -> None:
        schema = self.registry.require(key)
        for f in frame.fields:
            if not schema.has_field(f):
                raise DataContractError(
                    f"frame field {f!r} not in schema {schema.key.name}"
                )
        path = self._resolve_path(key, date)
        if path.exists() and not overwrite:
            raise DataContractError(f"file exists and overwrite=False: {path}")
        _atomic_write_parquet_frame(frame.data.reset_index(), path)

    def list_available_dates(self, request: DataRequest) -> tuple[date, ...]:
        key = request.key
        schema = self.registry.require(key)
        if schema.source == "derived" or getattr(schema, "category", None) == "style":
            version = self._derived_versions.get(key.namespace)
            if version is None:
                return ()
            root = self.root.derived_dir(key.namespace_key, version)
        elif key.frequency is Frequency.TICK:
            root = self.root.raw_tick(key, date(1970, 1, 1)).parent
        elif key.frequency.is_intraday:
            root = self.root.raw_intraday(key, date(1970, 1, 1)).parent
        else:
            root = self.root.raw_daily(key, date(1970, 1, 1)).parent
        if not root.exists():
            return ()
        out: list[date] = []
        for f in sorted(root.iterdir()):
            if f.suffix != ".parquet":
                continue
            try:
                out.append(date.fromisoformat(f.stem))
            except ValueError:
                continue
        return tuple(out)

    # ---- helpers ------------------------------------------------------------

    def _build_timestamps(self, key: DatasetKey, dates: tuple[date, ...]) -> np.ndarray:
        if key.frequency is Frequency.D1:
            # Daily anchor at midnight in the calendar tz; derived files use the
            # same convention so axis ↔ row timestamps line up exactly.
            ts = np.array(
                [np.datetime64(d, "ns") for d in dates],
                dtype="datetime64[ns]",
            )
            return ts
        if key.frequency is Frequency.TICK:
            return np.array([], dtype="datetime64[ns]")
        parts = [self.calendar.intraday_grid(d, key.frequency) for d in dates]
        return np.concatenate(parts) if parts else np.array([], dtype="datetime64[ns]")

    def _empty_panel(self, request: DataRequest, fields: tuple[str, ...]) -> PanelBlockDense:
        axis = TimeAxis(
            tz=self.calendar.tz,
            session=self.calendar.session_def,
            freq=request.key.frequency,
            timestamps=np.array([], dtype="datetime64[ns]"),
        )
        return PanelBlockDense.from_arrays(
            np.empty((len(fields), 0, 0), dtype=np.float64),
            fields=fields,
            instruments=(),
            axis=axis,
            metadata={},
        )


# ---- factor / derived sinks ------------------------------------------------


class ParquetFactorSink:
    """Write factor outputs as ``(timestamp, instrument, value)`` long parquet."""

    def __init__(self, *, root: DataRoot) -> None:
        self.root = root

    def write_factor(
        self,
        *,
        name: str,
        version: str,
        date: date,
        axis: TimeAxis,
        universe: Universe,
        values: np.ndarray,
        meta: WriteMeta,
        shadow: bool,
    ) -> str:
        n_t = axis.size
        n_i = len(universe)
        if values.shape == (n_i,):
            values = np.broadcast_to(values, (n_t, n_i)).copy()
        if values.shape != (n_t, n_i):
            raise DataContractError(
                f"factor {name}: expected (T,N)=({n_t},{n_i}), got {values.shape}"
            )
        df = pd.DataFrame(
            {
                "datetime": np.repeat(axis.timestamps, n_i),
                "instrument": np.tile(np.asarray(universe.instruments, dtype=object), n_t),
                "value": values.reshape(-1).astype(np.float64, copy=False),
            }
        )
        path = self.root.factor_file(name, version, date, shadow=shadow)
        _atomic_write_parquet_frame(df, path, meta=meta.to_dict())
        return path.as_uri()


class ParquetDerivedSink(DerivedSink):
    """Write a ``DailyRow`` to one parquet per date."""

    def __init__(
        self,
        *,
        root: DataRoot,
        calendar: Calendar,
        loader: ParquetDataLoader,
    ) -> None:
        self.root = root
        self.calendar = calendar
        self.loader = loader

    def write(
        self,
        row: DailyRow,
        *,
        namespace: DatasetKey,
        version: str,
        meta: WriteMeta | None = None,
    ) -> str:
        path = self.root.derived_file(namespace, version, row.date)
        _atomic_write_parquet_frame(
            _daily_row_to_dataframe(row),
            path,
            meta=meta.to_dict() if meta else None,
        )
        return path.as_uri()

    def read(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> PanelBlockDense:
        self.loader.configure_derived_version(namespace.namespace, version)
        req = DataRequest(key=namespace, start_date=start, end_date=end)
        return self.loader.load(req)

    def existing_dates(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> frozenset[date]:
        directory = self.root.derived_dir(namespace.namespace_key, version)
        if not directory.exists():
            return frozenset()
        out: set[date] = set()
        for f in directory.iterdir():
            if f.suffix != ".parquet":
                continue
            try:
                d = date.fromisoformat(f.stem)
            except ValueError:
                continue
            if start <= d <= end:
                out.add(d)
        return frozenset(out)


# ---- file hasher ------------------------------------------------------------


class Sha256FileHasher(FileHasher):
    def hash_file(self, path: Path) -> str:
        return file_content_hash(path)


__all__ = [
    "ParquetDataLoader",
    "ParquetDerivedSink",
    "ParquetFactorSink",
    "Sha256FileHasher",
    "_atomic_write_parquet",
]
