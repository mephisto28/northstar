"""ClickHouse pandas ``DataLoader``.

The adapter keeps ClickHouse details at the storage edge. It accepts a client
object with ``query_df`` and ``insert_df`` methods, which matches
``clickhouse-connect`` while keeping this module easy to test with fakes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

import numpy as np
import pandas as pd

from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import DataContractError
from northstar.core.panel import DailyRow, PanelBlockDense, PanelBlockIndexed
from northstar.core.timeaxis import TimeAxis
from northstar.data.request import DataRequest
from northstar.data.schemas import SchemaRegistry
from northstar.data.write_meta import WriteMeta


class ClickHousePandasClient(Protocol):
    def query_df(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame: ...

    def insert_df(self, table: str, df: pd.DataFrame, **kwargs: Any) -> Any: ...


@dataclass(frozen=True, slots=True)
class ClickHouseTables:
    daily_panel: str = "daily_panel"
    intraday_bar: str = "intraday_bar"


def family_table(key: DatasetKey) -> str:
    """Per-family table name for a style-factor namespace.

    The table equals the dataset segment of the namespace, so
    ``stock.1d.style_momentum`` → ``style_momentum``. One family, one table;
    parameterisations of the same family live as ``field`` values within it.
    """
    return key.dataset


def _is_family(schema: Any) -> bool:
    """A daily dataset routed to its own per-family table (style factors)."""
    return getattr(schema, "category", None) == "style"


def _dedup_latest(df: pd.DataFrame) -> pd.DataFrame:
    """Collapse re-materialised rows to the newest per ``(datetime, instrument, field)``.

    Long ``*_panel`` / per-family tables are append-only with a
    ``ReplacingMergeTree(generated_at)`` engine, so before a background merge a
    re-run leaves duplicate keys on disk. We reproduce the replacement at read
    time — keep the row with the largest ``generated_at`` — rather than trusting
    that the merge already ran (or paying for ``FINAL``). Falls back to
    last-writer when ``generated_at`` is absent.
    """
    keys = ["datetime", "instrument", "field"]
    if not df.duplicated(keys).any():
        return df
    if "generated_at" in df.columns:
        df = df.sort_values("generated_at")
    return df.drop_duplicates(subset=keys, keep="last")


class ClickHouseDataLoader:
    """ClickHouse implementation of the backend-agnostic ``DataLoader``."""

    def __init__(
        self,
        *,
        client: ClickHousePandasClient,
        calendar: Calendar,
        registry: SchemaRegistry,
        database: str | None = None,
        tables: ClickHouseTables | None = None,
        derived_versions: Mapping[str, str] | None = None,
    ) -> None:
        self.client = client
        self.calendar = calendar
        self.registry = registry
        self.database = database
        self.tables = tables or ClickHouseTables()
        self._derived_versions: dict[str, str] = dict(derived_versions or {})

    def configure_derived_version(self, namespace: str, version: str) -> None:
        self._derived_versions[namespace] = version

    def artifact_version(self, key: DatasetKey) -> str | None:
        """Version a dataset's rows carry (None for raw inputs).

        Database backends don't expose per-date file paths, so this is used for
        lineage/version bookkeeping rather than path resolution.
        """
        schema = self.registry.require(key)
        if schema.source == "derived" or _is_family(schema):
            return self._version_for(key)
        return None

    def load(self, request: DataRequest) -> PanelBlockDense:
        frame = self.load_frame(request)
        dates = self._dates_for(request)
        axis = TimeAxis(
            tz=self.calendar.tz,
            session=self.calendar.session_def,
            freq=request.key.frequency,
            timestamps=self._build_timestamps(request.key, dates),
        )
        instruments = request.instruments
        if instruments is None:
            instruments = tuple(sorted(frame.instruments.astype(str).unique().tolist()))
        try:
            return frame.to_dense(
                axis=axis,
                fields=request.fields,
                instruments=instruments,
                metadata={"source": "clickhouse"},
            )
        except (KeyError, ValueError) as exc:
            raise DataContractError(str(exc)) from exc

    def load_frame(self, request: DataRequest) -> PanelBlockIndexed:
        schema = self.registry.require(request.key)
        fields = request.fields or tuple(schema.field_names)
        if request.key.frequency is Frequency.D1:
            if _is_family(schema):
                df = self._load_family_frame(request, fields)
            else:
                df = self._load_daily_frame(request, fields)
        elif request.key.frequency.is_intraday:
            df = self._load_intraday_frame(request, fields)
        else:
            raise DataContractError("ClickHouseDataLoader does not load tick datasets")
        return PanelBlockIndexed.from_dataframe(df, src=request.key.name)

    def save(
        self,
        panel: PanelBlockDense,
        *,
        key: DatasetKey,
        date: date,
        overwrite: bool = False,
    ) -> None:
        self.save_frame(panel.to_indexed(drop_all_nan=True), key=key, date=date, overwrite=overwrite)

    def save_frame(
        self,
        frame: PanelBlockIndexed,
        *,
        key: DatasetKey,
        date: date,
        overwrite: bool = False,
    ) -> None:
        if overwrite:
            raise DataContractError("ClickHouse overwrite is not implemented; publish a new version")
        schema = self.registry.require(key)
        for field in frame.fields:
            if not schema.has_field(field):
                raise DataContractError(f"frame field {field!r} not in schema {schema.key.name}")
        if key.frequency is Frequency.D1:
            self._insert_daily_frame(frame, key=key, version=self._version_for(key), date=date)
        elif key.frequency.is_intraday:
            self._insert_intraday_frame(frame, key=key, date=date)
        else:
            raise DataContractError("ClickHouseDataLoader does not save tick datasets")

    def list_available_dates(self, request: DataRequest) -> tuple[date, ...]:
        if request.key.frequency is Frequency.D1:
            schema = self.registry.require(request.key)
            if _is_family(schema):
                query = f"""
                    SELECT DISTINCT trade_date
                    FROM {self._table(family_table(request.key))}
                    WHERE version = {{version:String}}
                    ORDER BY trade_date
                """
                params = {"version": self._version_for(request.key)}
            else:
                query = f"""
                    SELECT DISTINCT trade_date
                    FROM {self._table(self.tables.daily_panel)}
                    WHERE dataset = {{dataset:String}}
                      AND version = {{version:String}}
                    ORDER BY trade_date
                """
                params = {"dataset": request.key.namespace, "version": self._version_for(request.key)}
        elif request.key.frequency.is_intraday:
            query = f"""
                SELECT DISTINCT trade_date
                FROM {self._table(self.tables.intraday_bar)}
                WHERE dataset = {{dataset:String}}
                  AND freq = {{freq:String}}
                ORDER BY trade_date
            """
            params = {"dataset": request.key.namespace, "freq": request.key.frequency.value}
        else:
            return ()
        df = self._query_df(query, params)
        return tuple(pd.to_datetime(df["trade_date"]).dt.date.tolist())

    # ---- read helpers -------------------------------------------------------

    def _load_daily_frame(self, request: DataRequest, fields: tuple[str, ...]) -> pd.DataFrame:
        start, end = request.date_range
        clauses = [
            "dataset = {dataset:String}",
            "version = {version:String}",
            "trade_date BETWEEN {start:Date} AND {end:Date}",
            "field IN {fields:Array(String)}",
        ]
        params: dict[str, Any] = {
            "dataset": request.key.namespace,
            "version": self._version_for(request.key),
            "start": start,
            "end": end,
            "fields": list(fields),
        }
        if request.instruments is not None:
            clauses.append("instrument IN {instruments:Array(String)}")
            params["instruments"] = list(request.instruments)
        query = f"""
            SELECT
                toDateTime64(trade_date, 9) AS datetime,
                instrument,
                field,
                value,
                generated_at
            FROM {self._table(self.tables.daily_panel)}
            WHERE {" AND ".join(clauses)}
        """
        df = self._query_df(query, params)
        if df.empty:
            return pd.DataFrame(columns=["datetime", "instrument", *fields])
        df = _dedup_latest(df)
        wide = df.pivot(index=["datetime", "instrument"], columns="field", values="value")
        wide = wide.reset_index().rename_axis(columns=None)
        for f in fields:
            if f not in wide.columns:
                wide[f] = np.nan
        return wide

    def _load_family_frame(self, request: DataRequest, fields: tuple[str, ...]) -> pd.DataFrame:
        start, end = request.date_range
        clauses = [
            "version = {version:String}",
            "trade_date BETWEEN {start:Date} AND {end:Date}",
            "field IN {fields:Array(String)}",
        ]
        params: dict[str, Any] = {
            "version": self._version_for(request.key),
            "start": start,
            "end": end,
            "fields": list(fields),
        }
        if request.instruments is not None:
            clauses.append("instrument IN {instruments:Array(String)}")
            params["instruments"] = list(request.instruments)
        query = f"""
            SELECT
                toDateTime64(trade_date, 9) AS datetime,
                instrument,
                field,
                value,
                generated_at
            FROM {self._table(family_table(request.key))}
            WHERE {" AND ".join(clauses)}
        """
        df = self._query_df(query, params)
        if df.empty:
            return pd.DataFrame(columns=["datetime", "instrument", *fields])
        df = _dedup_latest(df)
        wide = df.pivot(index=["datetime", "instrument"], columns="field", values="value")
        wide = wide.reset_index().rename_axis(columns=None)
        # Keep the requested field set stable even when a field was all-NaN (and
        # therefore absent) on every returned day — fill with NaN, don't drop.
        for f in fields:
            if f not in wide.columns:
                wide[f] = np.nan
        return wide

    def _load_intraday_frame(self, request: DataRequest, fields: tuple[str, ...]) -> pd.DataFrame:
        dates = self._dates_for(request)
        if not dates:
            return pd.DataFrame(columns=["datetime", "instrument", *fields])
        clauses = [
            "dataset = {dataset:String}",
            "freq = {freq:String}",
            "trade_date BETWEEN {start:Date} AND {end:Date}",
        ]
        params: dict[str, Any] = {
            "dataset": request.key.namespace,
            "freq": request.key.frequency.value,
            "start": dates[0],
            "end": dates[-1],
        }
        if request.instruments is not None:
            clauses.append("instrument IN {instruments:Array(String)}")
            params["instruments"] = list(request.instruments)
        columns = ", ".join(fields)
        query = f"""
            SELECT
                ts AS datetime,
                instrument,
                {columns}
            FROM {self._table(self.tables.intraday_bar)}
            WHERE {" AND ".join(clauses)}
        """
        df = self._query_df(query, params)
        if df.duplicated(["datetime", "instrument"]).any():
            raise DataContractError("duplicate ClickHouse intraday rows")
        return df.loc[:, ["datetime", "instrument", *fields]]

    # ---- write helpers ------------------------------------------------------

    def _insert_daily_frame(
        self,
        frame: PanelBlockIndexed,
        *,
        key: DatasetKey,
        version: str,
        date: date,
    ) -> None:
        wide = frame.data.reset_index()
        long = wide.melt(
            id_vars=["datetime", "instrument"],
            value_vars=list(frame.fields),
            var_name="field",
            value_name="value",
        ).dropna(subset=["value"])
        out = pd.DataFrame(
            {
                "dataset": key.namespace,
                "version": version,
                "trade_date": date,
                "instrument": long["instrument"].astype(str),
                "field": long["field"].astype(str),
                "value": long["value"].astype(np.float64),
                "generated_at": pd.Timestamp.utcnow(),
                "runner_id": "",
                "content_hash": "",
                "input_hashes": [[] for _ in range(len(long))],
            }
        )
        self._insert_df(self.tables.daily_panel, out)

    def _insert_intraday_frame(
        self,
        frame: PanelBlockIndexed,
        *,
        key: DatasetKey,
        date: date,
    ) -> None:
        out = frame.data.reset_index()
        out.insert(0, "dataset", key.namespace)
        out.insert(1, "freq", key.frequency.value)
        out.insert(2, "trade_date", date)
        out["source_version"] = ""
        out["generated_at"] = pd.Timestamp.utcnow()
        self._insert_df(self.tables.intraday_bar, out)

    # ---- general helpers ----------------------------------------------------

    def _version_for(self, key: DatasetKey) -> str:
        schema = self.registry.require(key)
        # Versioned computation outputs (derived jobs + per-family style factors)
        # can be pinned to a specific version at load time.
        if schema.source == "derived" or _is_family(schema):
            return self._derived_versions.get(key.namespace, schema.version)
        return schema.version

    def _dates_for(self, request: DataRequest) -> tuple[date, ...]:
        if request.is_single_day:
            assert request.date is not None
            return (request.date,)
        start, end = request.date_range
        return self.calendar.sessions_between(start, end)

    def _build_timestamps(self, key: DatasetKey, dates: tuple[date, ...]) -> np.ndarray:
        if key.frequency is Frequency.D1:
            return np.array([np.datetime64(d, "ns") for d in dates], dtype="datetime64[ns]")
        parts = [self.calendar.intraday_grid(d, key.frequency) for d in dates]
        return np.concatenate(parts) if parts else np.array([], dtype="datetime64[ns]")

    def _table(self, table: str) -> str:
        if self.database is None:
            return table
        return f"{self.database}.{table}"

    def _query_df(self, query: str, params: Mapping[str, Any]) -> pd.DataFrame:
        return self.client.query_df(query, parameters=params)

    def _insert_df(self, table: str, df: pd.DataFrame) -> None:
        kwargs = {"database": self.database} if self.database is not None else {}
        self.client.insert_df(table, df, **kwargs)


class ClickHouseFamilySink:
    """DerivedSink over a per-family daily table (style factor outputs).

    ``write`` melts a ``DailyRow (F, N)`` into long rows and inserts them into
    the family table (``<dataset>``); ``read`` queries that table and pivots
    back to a ``PanelBlockDense``. Same protocol shape as ``DerivedSink`` so the
    runner and ``ContextBuilder`` stay backend-agnostic.
    """

    def __init__(
        self,
        *,
        client: ClickHousePandasClient,
        calendar: Calendar,
        registry: SchemaRegistry,
        database: str | None = None,
    ) -> None:
        self.client = client
        self.calendar = calendar
        self.registry = registry
        self.database = database

    def write(
        self,
        row: DailyRow,
        *,
        namespace: DatasetKey,
        version: str,
        meta: WriteMeta | None = None,
    ) -> str:
        schema = self.registry.require(namespace)
        for f in row.fields:
            if not schema.has_field(f):
                raise DataContractError(
                    f"row field {f!r} not in schema {schema.key.name}"
                )
        wide = pd.DataFrame(
            {"instrument": [str(i) for i in row.instruments]},
        )
        for fi, fname in enumerate(row.fields):
            wide[fname] = row.values[fi].astype(np.float64, copy=False)
        long = wide.melt(
            id_vars=["instrument"],
            value_vars=list(row.fields),
            var_name="field",
            value_name="value",
        ).dropna(subset=["value"])
        content_hash = meta.content_hash if meta else ""
        runner_id = meta.runner_id if meta else ""
        input_hashes = list(meta.input_hashes) if meta else []
        generated_at = meta.generated_at if meta else pd.Timestamp.now("UTC")
        out = pd.DataFrame(
            {
                "version": version,
                "trade_date": row.date,
                "instrument": long["instrument"].astype(str),
                "field": long["field"].astype(str),
                "value": long["value"].astype(np.float64),
                "generated_at": generated_at,
                "runner_id": runner_id,
                "content_hash": content_hash,
                "input_hashes": [list(input_hashes) for _ in range(len(long))],
            }
        )
        table = family_table(namespace)
        self._insert_df(table, out)
        db = self.database or "default"
        return (
            f"clickhouse://{db}/{table}?dataset={namespace.namespace}"
            f"&version={version}&date={row.date.isoformat()}"
        )

    def read(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> PanelBlockDense:
        schema = self.registry.require(namespace)
        fields = tuple(schema.field_names)
        clauses = [
            "version = {version:String}",
            "trade_date BETWEEN {start:Date} AND {end:Date}",
        ]
        params: dict[str, Any] = {"version": version, "start": start, "end": end}
        query = f"""
            SELECT
                toDateTime64(trade_date, 9) AS datetime,
                instrument,
                field,
                value,
                generated_at
            FROM {self._table(family_table(namespace))}
            WHERE {" AND ".join(clauses)}
        """
        df = self._query_df(query, params)
        dates = self.calendar.sessions_between(start, end)
        timestamps = np.array([np.datetime64(d, "ns") for d in dates], dtype="datetime64[ns]")
        axis = TimeAxis(
            tz=self.calendar.tz,
            session=self.calendar.session_def,
            freq=Frequency.D1,
            timestamps=timestamps,
        )
        if df.empty:
            wide = pd.DataFrame(columns=["datetime", "instrument", *fields])
            instruments: tuple[str, ...] = ()
        else:
            df = _dedup_latest(df)
            wide = (
                df.pivot(index=["datetime", "instrument"], columns="field", values="value")
                .reset_index()
                .rename_axis(columns=None)
            )
            instruments = tuple(sorted(wide["instrument"].astype(str).unique().tolist()))
        # Always surface the full schema field set — a field that was all-NaN on
        # a given day is absent from the long store, but the panel's field axis
        # must stay stable (matches the parquet backend, which writes the NaN
        # column). Missing columns are filled with NaN.
        for f in fields:
            if f not in wide.columns:
                wide[f] = np.nan
        try:
            return PanelBlockDense.from_dataframe(
                wide.loc[:, ["datetime", "instrument", *fields]],
                axis=axis,
                fields=fields,
                instruments=instruments,
                metadata={"source": "clickhouse"},
            )
        except (KeyError, ValueError) as exc:
            raise DataContractError(str(exc)) from exc

    def existing_dates(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> frozenset[date]:
        query = f"""
            SELECT DISTINCT trade_date
            FROM {self._table(family_table(namespace))}
            WHERE version = {{version:String}}
              AND trade_date BETWEEN {{start:Date}} AND {{end:Date}}
        """
        params: dict[str, Any] = {"version": version, "start": start, "end": end}
        df = self._query_df(query, params)
        if df.empty:
            return frozenset()
        return frozenset(pd.to_datetime(df["trade_date"]).dt.date.tolist())

    def _table(self, table: str) -> str:
        if self.database is None:
            return table
        return f"{self.database}.{table}"

    def _query_df(self, query: str, params: Mapping[str, Any]) -> pd.DataFrame:
        return self.client.query_df(query, parameters=params)

    def _insert_df(self, table: str, df: pd.DataFrame) -> None:
        kwargs = {"database": self.database} if self.database is not None else {}
        self.client.insert_df(table, df, **kwargs)


__all__ = [
    "ClickHouseDataLoader",
    "ClickHouseFamilySink",
    "ClickHousePandasClient",
    "ClickHouseTables",
    "family_table",
]
