"""Derived sink Protocol + in-memory implementation.

The parquet-backed implementation lives in ``adapters/storage/parquet.py``;
inner core only sees Protocol + ``InMemoryDerivedSink``.
"""

from __future__ import annotations

from datetime import date
from typing import Protocol

import numpy as np

from northstar.core.calendar import SessionDef
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import DataContractError
from northstar.core.panel import DailyRow, PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.data.write_meta import WriteMeta


class DerivedSink(Protocol):
    """Persist a ``DailyRow`` for ``(namespace, version, date)``."""

    def write(
        self,
        row: DailyRow,
        *,
        namespace: DatasetKey,
        version: str,
        meta: WriteMeta | None = None,
    ) -> str: ...

    def read(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> PanelBlockDense: ...

    def existing_dates(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> frozenset[date]:
        """Trade dates already materialised in ``[start, end]`` (inclusive).

        The authority on what exists is the backend that wrote it, so
        incremental runs ask the sink rather than guessing from a path. File
        backends list the version directory; database backends query distinct
        dates. Used to skip already-computed days.
        """
        ...


class IntradaySink(Protocol):
    """Persist a single-day intraday ``(F, N, T)`` panel (tick -> bar output)."""

    def write_intraday(
        self,
        panel: PanelBlockDense,
        *,
        key: DatasetKey,
        date: date,
        meta: WriteMeta | None = None,
    ) -> str: ...


class InMemoryDerivedSink:
    """In-process dict store; used by tests and live."""

    def __init__(self) -> None:
        self._store: dict[tuple[str, str, date], DailyRow] = {}

    def write(
        self,
        row: DailyRow,
        *,
        namespace: DatasetKey,
        version: str,
        meta: WriteMeta | None = None,
    ) -> str:
        del meta
        self._store[(namespace.namespace, version, row.date)] = row
        return f"memory://derived/{namespace.namespace}/v{version}/{row.date.isoformat()}"

    def existing_dates(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> frozenset[date]:
        return frozenset(
            d
            for (ns, ver, d) in self._store
            if ns == namespace.namespace and ver == version and start <= d <= end
        )

    def read(
        self,
        namespace: DatasetKey,
        version: str,
        *,
        start: date,
        end: date,
    ) -> PanelBlockDense:
        rows = [
            r
            for (ns, ver, d), r in sorted(self._store.items())
            if ns == namespace.namespace and ver == version and start <= d <= end
        ]
        if not rows:
            raise DataContractError(f"no in-memory data for {namespace.namespace}")
        fields = rows[0].fields
        instruments = rows[0].instruments
        timestamps = np.array(
            [np.datetime64(r.date, "ns") for r in rows], dtype="datetime64[ns]"
        )
        axis = TimeAxis(
            tz="Asia/Shanghai",
            session=SessionDef(label="mem", sessions=()),
            freq=Frequency.D1,
            timestamps=timestamps,
        )
        data = np.stack([r.values for r in rows], axis=-1)  # (F, N, T)
        return PanelBlockDense.from_arrays(
            data,
            fields=fields,
            instruments=instruments,
            axis=axis,
            metadata={},
        )
