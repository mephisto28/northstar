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
import pyarrow as pa
import pyarrow.parquet as pq

from adapters.storage.pathing import DataRoot
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import DataContractError
from northstar.core.panel import DailyRow, DensePanel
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
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, target)


# ---- panel <-> table conversion --------------------------------------------


def _panel_to_table(panel: DensePanel) -> pa.Table:
    n_t = panel.n_timestamps
    n_i = panel.n_instruments
    if n_t == 0 or n_i == 0:
        cols: dict[str, pa.Array] = {
            _TS_COL: pa.array([], type=pa.timestamp("ns")),
            _INST_COL: pa.array([], type=pa.string()),
        }
        for f in panel.fields:
            cols[f] = pa.array([], type=pa.float64())
        return pa.table(cols)
    ts_repeated = np.repeat(panel.axis.timestamps, n_i)
    inst_tiled = np.tile(np.asarray(panel.instruments, dtype=object), n_t)
    cols = {
        _TS_COL: pa.array(ts_repeated),
        _INST_COL: pa.array(inst_tiled.tolist(), type=pa.string()),
    }
    for fi, fname in enumerate(panel.fields):
        flat = panel.data[fi].T.reshape(-1)
        cols[fname] = pa.array(flat, type=pa.float64())
    return pa.table(cols)


def _table_to_panel(
    table: pa.Table,
    *,
    axis: TimeAxis,
    expected_fields: tuple[str, ...] | None,
    instruments: tuple[str, ...] | None,
    metadata: Mapping[str, Any],
) -> DensePanel:
    available = [c for c in table.column_names if c not in {_TS_COL, _INST_COL}]
    fields = tuple(expected_fields) if expected_fields else tuple(available)
    for f in fields:
        if f not in available:
            raise DataContractError(f"field {f!r} missing from parquet table")
    df = {col: table[col].to_numpy(zero_copy_only=False) for col in table.column_names}
    timestamps = df[_TS_COL]
    inst_arr = np.asarray(df[_INST_COL])
    if instruments is None:
        uniq = sorted(set(inst_arr.tolist()))
        instruments = tuple(uniq)
    inst_index = {code: i for i, code in enumerate(instruments)}
    n = len(instruments)
    t = axis.size
    data = np.full((len(fields), n, t), np.nan, dtype=np.float64)
    ts_idx = np.searchsorted(axis.timestamps, timestamps)
    valid_rows = ts_idx < axis.size
    valid_rows &= np.asarray(axis.timestamps[np.clip(ts_idx, 0, axis.size - 1)] == timestamps)
    for fi, fname in enumerate(fields):
        col = df[fname].astype(np.float64, copy=False)
        for r in np.flatnonzero(valid_rows):
            inst = inst_arr[r]
            j = inst_index.get(inst)
            if j is None:
                continue
            data[fi, j, ts_idx[r]] = col[r]
    return DensePanel.from_arrays(
        data,
        fields=fields,
        instruments=tuple(instruments),
        axis=axis,
        metadata=dict(metadata),
    )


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

    def _resolve_path(self, key: DatasetKey, d: date) -> Path:
        schema = self.registry.require(key)
        ns = key.namespace
        if schema.source == "derived":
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

    def load(self, request: DataRequest) -> DensePanel:
        schema = self.registry.require(request.key)
        fields = request.fields or tuple(schema.field_names)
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
        tables: list[pa.Table] = []
        for d in dates:
            path = self._resolve_path(request.key, d)
            if not path.exists():
                raise DataContractError(f"missing data file: {path}")
            t = pq.read_table(path)
            cols = [_TS_COL, _INST_COL] + [c for c in fields if c in t.column_names]
            tables.append(t.select(cols))
        merged = pa.concat_tables(tables) if len(tables) > 1 else tables[0]

        instruments = request.instruments
        if instruments is None:
            inst_arr = merged[_INST_COL].to_numpy(zero_copy_only=False)
            instruments = tuple(sorted(set(inst_arr.tolist())))
        return _table_to_panel(
            merged,
            axis=axis,
            expected_fields=fields,
            instruments=instruments,
            metadata={
                "source_paths": [str(self._resolve_path(request.key, d)) for d in dates]
            },
        )

    def save(
        self,
        panel: DensePanel,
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
        table = _panel_to_table(panel)
        _atomic_write_parquet(table, path)

    def list_available_dates(self, request: DataRequest) -> tuple[date, ...]:
        key = request.key
        schema = self.registry.require(key)
        if schema.source == "derived":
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

    def _empty_panel(self, request: DataRequest, fields: tuple[str, ...]) -> DensePanel:
        axis = TimeAxis(
            tz=self.calendar.tz,
            session=self.calendar.session_def,
            freq=request.key.frequency,
            timestamps=np.array([], dtype="datetime64[ns]"),
        )
        return DensePanel.from_arrays(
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
        ts_repeated = np.repeat(axis.timestamps, n_i)
        inst_tiled = np.tile(np.asarray(universe.instruments, dtype=object), n_t)
        table = pa.table(
            {
                "datetime": pa.array(ts_repeated),
                "instrument": pa.array(inst_tiled.tolist(), type=pa.string()),
                "value": pa.array(values.reshape(-1), type=pa.float64()),
            }
        )
        path = self.root.factor_file(name, version, date, shadow=shadow)
        _atomic_write_parquet(table, path, meta=meta.to_dict())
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
        ts = np.array(
            [np.datetime64(row.date, "ns")] * len(row.instruments),
            dtype="datetime64[ns]",
        )
        cols: dict[str, pa.Array] = {
            "datetime": pa.array(ts),
            "instrument": pa.array(list(row.instruments), type=pa.string()),
        }
        for fi, fname in enumerate(row.fields):
            cols[fname] = pa.array(row.values[fi], type=pa.float64())
        table = pa.table(cols)
        _atomic_write_parquet(table, path, meta=meta.to_dict() if meta else None)
        return path.as_uri()

    def read(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> DensePanel:
        self.loader.configure_derived_version(namespace.namespace, version)
        req = DataRequest(key=namespace, start_date=start, end_date=end)
        return self.loader.load(req)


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
