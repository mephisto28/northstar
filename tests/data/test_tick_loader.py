"""Tests for ParquetTickLoader + ParquetIntradaySink + IntradayDerivedRunner."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from adapters.storage.pathing import DataRoot
from adapters.storage.tick_parquet import (
    ParquetIntradaySink,
    ParquetTickLoader,
    TickPathing,
)
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey
from northstar.core.errors import DataContractError
from northstar.data.schemas import global_registry
from northstar.data.tick_loader import TickRequest
from northstar.data.tick_schemas import register_tick_schemas

_D = date(2024, 8, 9)
_KEY = DatasetKey("stock.tick.quotation")
_FIELDS = (
    "now",
    "open",
    "high",
    "low",
    "volume",
    "turnover",
    *[f"{side}{lvl}" for side in ("bid", "ask") for lvl in range(1, 6)],
    *[f"{side}{lvl}Volume" for side in ("bid", "ask") for lvl in range(1, 6)],
)


def _write_legacy_tick(root: Path, rows: list[dict]) -> Path:
    import pandas as pd

    d = root / "01_Raw" / "01_Tick"
    d.mkdir(parents=True, exist_ok=True)
    cols: dict[str, pa.Array] = {}
    ts = pa.array(
        pd.to_datetime([r["timestamp"] for r in rows]).tz_localize("Asia/Shanghai"),
        type=pa.timestamp("ns", tz="Asia/Shanghai"),
    )
    cols["timestamp"] = ts
    cols["instrument"] = pa.array([r["instrument"] for r in rows], type=pa.string())
    for f in _FIELDS:
        if f.endswith("Volume") or f == "volume":
            cols[f] = pa.array([int(r.get(f, 0)) for r in rows], type=pa.int64())
        else:
            cols[f] = pa.array([float(r.get(f, 0.0)) for r in rows], type=pa.float64())
    table = pa.table(cols)
    path = d / f"{_D.strftime('%Y%m%d')}.parquet"
    pq.write_table(table, path)
    return path


def _row(h: int, m: int, s: int, inst: str, now: float, vol: int, turn: float) -> dict:
    return {
        "timestamp": np.datetime64(f"{_D.isoformat()}T{h:02d}:{m:02d}:{s:02d}", "ns"),
        "instrument": inst,
        "now": now,
        "open": now,
        "high": now,
        "low": now,
        "volume": vol,
        "turnover": turn,
        "bid1": now - 0.01,
        "ask1": now + 0.01,
        "bid1Volume": 100,
        "ask1Volume": 120,
    }


@pytest.fixture()
def registry():
    reg = global_registry()
    reg.clear()
    register_tick_schemas(reg)
    yield reg
    reg.clear()


class TestParquetTickLoader:
    def test_load_legacy_layout(self, tmp_path: Path, registry) -> None:
        _write_legacy_tick(
            tmp_path,
            [
                _row(9, 30, 0, "sz000001", 10.0, 100, 1000.0),
                _row(9, 30, 5, "sz000001", 10.1, 200, 2010.0),
                _row(9, 30, 0, "sh600519", 100.0, 50, 5000.0),
            ],
        )
        root = DataRoot.from_env(tmp_path)
        loader = ParquetTickLoader(
            registry=registry, pathing=TickPathing(root=root, legacy=True)
        )
        block = loader.load_tick(TickRequest(key=_KEY, date=_D))
        assert block.instruments == ("sh600519", "sz000001")
        assert block.n_rows == 3
        # Sorted by (inst_code, timestamp): sh600519 first.
        assert block.inst_code[0] == 0
        # Timestamp converted to naive local wall-clock 09:30.
        assert block.timestamp[0] == np.datetime64(f"{_D.isoformat()}T09:30:00", "ns")

    def test_column_projection(self, tmp_path: Path, registry) -> None:
        _write_legacy_tick(tmp_path, [_row(9, 30, 0, "sz000001", 10.0, 100, 1000.0)])
        root = DataRoot.from_env(tmp_path)
        loader = ParquetTickLoader(
            registry=registry, pathing=TickPathing(root=root, legacy=True)
        )
        block = loader.load_tick(
            TickRequest(key=_KEY, date=_D, columns=("now", "volume", "turnover", "bid1", "ask1", "bid1Volume", "ask1Volume"))
        )
        assert "now" in block.fields
        assert "bid2" not in block.fields

    def test_instrument_pushdown(self, tmp_path: Path, registry) -> None:
        _write_legacy_tick(
            tmp_path,
            [
                _row(9, 30, 0, "sz000001", 10.0, 100, 1000.0),
                _row(9, 30, 0, "sh600519", 100.0, 50, 5000.0),
            ],
        )
        root = DataRoot.from_env(tmp_path)
        loader = ParquetTickLoader(
            registry=registry, pathing=TickPathing(root=root, legacy=True)
        )
        block = loader.load_tick(
            TickRequest(key=_KEY, date=_D, instruments=("sz000001",))
        )
        assert block.instruments == ("sz000001",)
        assert block.n_rows == 1

    def test_missing_file_raises(self, tmp_path: Path, registry) -> None:
        root = DataRoot.from_env(tmp_path)
        loader = ParquetTickLoader(
            registry=registry, pathing=TickPathing(root=root, legacy=True)
        )
        with pytest.raises(DataContractError):
            loader.load_tick(TickRequest(key=_KEY, date=_D))

    def test_iter_instruments(self, tmp_path: Path, registry) -> None:
        _write_legacy_tick(
            tmp_path,
            [
                _row(9, 30, 0, "sz000001", 10.0, 100, 1000.0),
                _row(9, 30, 0, "sh600519", 100.0, 50, 5000.0),
            ],
        )
        root = DataRoot.from_env(tmp_path)
        loader = ParquetTickLoader(
            registry=registry, pathing=TickPathing(root=root, legacy=True)
        )
        blocks = list(loader.iter_instruments(TickRequest(key=_KEY, date=_D)))
        assert len(blocks) == 2
        assert all(b.n_rows == 1 for b in blocks)


class TestIntradaySink:
    def test_write_intraday_roundtrip(self, tmp_path: Path, registry) -> None:
        from northstar.core.domain import Frequency
        from northstar.core.panel import PanelBlockDense
        from northstar.core.timeaxis import TimeAxis

        cal = Calendar.a_share()
        grid = cal.intraday_grid(_D, Frequency.M1)
        axis = TimeAxis(tz=cal.tz, session=cal.session_def, freq=Frequency.M1, timestamps=grid)
        data = np.zeros((2, 1, grid.size), dtype=np.float64)
        data[0, 0, 0] = 10.0
        panel = PanelBlockDense.from_arrays(
            data, fields=("close", "volume"), instruments=("sz000001",), axis=axis
        )
        root = DataRoot.from_env(tmp_path)
        sink = ParquetIntradaySink(root=root)
        uri = sink.write_intraday(panel, key=DatasetKey("stock.1m.quotation"), date=_D)
        out_path = root.raw_intraday(DatasetKey("stock.1m.quotation"), _D)
        assert out_path.exists()
        assert uri.startswith("file://")
        table = pq.read_table(out_path)
        assert "close" in table.column_names
