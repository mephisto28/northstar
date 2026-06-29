"""Local parquet tick loader + intraday panel sink.

``ParquetTickLoader`` reads the vendor tick parquet (``01_Raw/01_Tick`` or the
standard ``01_Raw/02_Tick`` layout) into a ``TickBlock`` without ever building a
dense panel, using pyarrow column projection + instrument pushdown.
``ParquetIntradaySink`` writes a ``(F, N, T)`` panel to the standard intraday
long-table path. See ``docs/core-design/tick.md``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from adapters.storage.parquet import _atomic_write_parquet_frame, _panel_to_dataframe
from adapters.storage.pathing import DataRoot
from northstar.core.domain import DatasetKey
from northstar.core.errors import DataContractError
from northstar.core.panel import PanelBlockDense
from northstar.core.tick import TickBlock
from northstar.data.schemas import SchemaRegistry
from northstar.data.tick_loader import TickRequest
from northstar.data.write_meta import WriteMeta

_TS_COL = "timestamp"
_INST_COL = "instrument"


@dataclass(frozen=True, slots=True)
class TickPathing:
    """Resolve tick parquet paths, supporting the legacy ``YYYYmmdd`` stem.

    The real on-disk files live at ``01_Raw/01_Tick/{YYYYmmdd}.parquet``. The
    standard layout is ``01_Raw/02_Tick/{dataset}/{YYYY-MM-DD}.parquet``. Set
    ``legacy=True`` to read the flat legacy directory in place.
    """

    root: DataRoot
    legacy: bool = False
    legacy_subdir: str = "01_Tick"

    def file(self, key: DatasetKey, d: date) -> Path:
        if self.legacy:
            stem = d.strftime("%Y%m%d")
            return self.root.root / "01_Raw" / self.legacy_subdir / f"{stem}.parquet"
        return self.root.raw_tick(key, d)

    def dir(self, key: DatasetKey) -> Path:
        if self.legacy:
            return self.root.root / "01_Raw" / self.legacy_subdir
        return self.root.raw_tick(key, date(1970, 1, 1)).parent


class ParquetTickLoader:
    """Local parquet implementation of ``TickLoader``."""

    def __init__(
        self,
        *,
        registry: SchemaRegistry,
        pathing: TickPathing,
        tz: str = "Asia/Shanghai",
    ) -> None:
        self.registry = registry
        self.pathing = pathing
        self.tz = tz

    def load_tick(self, request: TickRequest) -> TickBlock:
        schema = self.registry.require(request.key)
        fields = request.columns or tuple(schema.field_names)
        for f in fields:
            if not schema.has_field(f):
                raise DataContractError(f"tick field {f!r} not in schema {schema.key.name}")
        path = self.pathing.file(request.key, request.date)
        if not path.exists():
            raise DataContractError(f"missing tick file: {path}")

        columns = [_TS_COL, _INST_COL, *fields]
        table = pq.read_table(str(path), columns=columns)
        if request.instruments is not None:
            mask = pc.is_in(
                table[_INST_COL],
                value_set=pa.array(request.instruments, type=pa.string()),
            )
            table = table.filter(mask)

        return self._table_to_block(table, request=request, fields=fields)

    def iter_instruments(self, request: TickRequest) -> Iterator[TickBlock]:
        # Single-file backend: load once, then split by instrument. Larger
        # backends can override with true streaming.
        block = self.load_tick(request)
        for inst_index, lo, hi in block.group_slices():
            inst = block.instruments[inst_index]
            yield TickBlock.from_columns(
                date=block.date,
                instruments=(inst,),
                timestamp=block.timestamp[lo:hi],
                inst_code=np.zeros(hi - lo, dtype=np.int32),
                columns={k: v[lo:hi] for k, v in block.columns.items()},
                axis_tz=block.axis_tz,
                schema_version=block.schema_version,
            )

    def list_available_dates(self, key: DatasetKey) -> tuple[date, ...]:
        root = self.pathing.dir(key)
        if not root.exists():
            return ()
        out: list[date] = []
        for f in sorted(root.iterdir()):
            if f.suffix != ".parquet":
                continue
            stem = f.stem
            try:
                if self.pathing.legacy:
                    out.append(date(int(stem[0:4]), int(stem[4:6]), int(stem[6:8])))
                else:
                    out.append(date.fromisoformat(stem))
            except (ValueError, IndexError):
                continue
        return tuple(out)

    # ---- helpers ------------------------------------------------------------

    def _table_to_block(
        self,
        table: pa.Table,
        *,
        request: TickRequest,
        fields: tuple[str, ...],
    ) -> TickBlock:
        # Timestamps: vendor data is tz-aware Asia/Shanghai. Convert to naive
        # local wall-clock datetime64[ns] so it lines up with the bar grid
        # (Calendar.intraday_grid produces naive local times).
        ts_col = table.column(_TS_COL)
        ts_np = self._to_naive_local_ns(ts_col)
        inst_np = np.asarray(table.column(_INST_COL).to_pylist(), dtype=object)

        if request.session_only:
            keep = self._session_mask(ts_np)
            ts_np = ts_np[keep]
            inst_np = inst_np[keep]
            row_filter = keep
        else:
            row_filter = None

        instruments = tuple(sorted(set(inst_np.tolist())))
        inst_to_code = {inst: i for i, inst in enumerate(instruments)}
        inst_code = np.fromiter(
            (inst_to_code[i] for i in inst_np), count=inst_np.size, dtype=np.int32
        )

        # Stable sort by (inst_code, timestamp).
        order = np.lexsort((ts_np.view("int64"), inst_code))
        ts_sorted = ts_np[order]
        inst_code_sorted = inst_code[order]

        columns: dict[str, np.ndarray] = {}
        for f in fields:
            arr = self._column_to_numpy(table.column(f))
            if row_filter is not None:
                arr = arr[row_filter]
            columns[f] = arr[order]

        return TickBlock.from_columns(
            date=request.date,
            instruments=instruments,
            timestamp=ts_sorted,
            inst_code=inst_code_sorted,
            columns=columns,
            axis_tz=self.tz,
        )

    def _to_naive_local_ns(self, ts_col: pa.Array | pa.ChunkedArray) -> np.ndarray:
        # Vendor timestamps are tz-aware; arrow stores them as UTC instants.
        # Convert to the calendar tz, then drop the zone so the values become
        # local wall-clock datetime64[ns] matching Calendar.intraday_grid.
        series = ts_col.to_pandas()
        if series.dt.tz is not None:
            series = series.dt.tz_convert(self.tz).dt.tz_localize(None)
        return series.to_numpy(dtype="datetime64[ns]", copy=False)

    @staticmethod
    def _column_to_numpy(col: pa.Array | pa.ChunkedArray) -> np.ndarray:
        return np.asarray(col.to_numpy(zero_copy_only=False))

    @staticmethod
    def _session_mask(ts_np: np.ndarray) -> np.ndarray:
        # Keep continuous-session ticks: 09:30-11:30, 13:00-15:00 local.
        minutes = (ts_np - ts_np.astype("datetime64[D]")).astype("timedelta64[m]").astype(int)
        morning = (minutes >= 9 * 60 + 30) & (minutes <= 11 * 60 + 30)
        afternoon = (minutes >= 13 * 60) & (minutes <= 15 * 60)
        return morning | afternoon


class ParquetIntradaySink:
    """Write a single-day intraday ``(F, N, T)`` panel to the standard path."""

    def __init__(self, *, root: DataRoot) -> None:
        self.root = root

    def write_intraday(
        self,
        panel: PanelBlockDense,
        *,
        key: DatasetKey,
        date: date,
        meta: WriteMeta | None = None,
    ) -> str:
        path = self.root.raw_intraday(key, date)
        df = _panel_to_dataframe(panel, drop_all_nan=True)
        _atomic_write_parquet_frame(df, path, meta=meta.to_dict() if meta else None)
        return path.as_uri()


__all__ = [
    "ParquetIntradaySink",
    "ParquetTickLoader",
    "TickPathing",
]
