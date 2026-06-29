"""Integration test: IntradayDerivedRunner tick -> 1m -> reload."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from adapters.storage.parquet import ParquetDataLoader
from adapters.storage.pathing import DataRoot
from adapters.storage.tick_parquet import (
    ParquetIntradaySink,
    ParquetTickLoader,
    TickPathing,
)
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey
from northstar.data.demo_schemas import register_demo_schemas
from northstar.data.request import DataRequest
from northstar.data.schemas import global_registry
from northstar.data.tick_schemas import register_tick_schemas
from northstar.derived.intraday_runner import IntradayDerivedRunner
from northstar.derived.numba_kernels.tick_to_bar import OUTPUT_FIELDS
from northstar.derived.tick_to_1m import compute_tick_to_1m
from northstar.registry.writer import ParquetRegistryWriter

_D = date(2024, 8, 9)
_TICK_FIELDS = (
    "now",
    "open",
    "high",
    "low",
    "volume",
    "turnover",
    *[f"{side}{lvl}" for side in ("bid", "ask") for lvl in range(1, 6)],
    *[f"{side}{lvl}Volume" for side in ("bid", "ask") for lvl in range(1, 6)],
)


@pytest.fixture()
def registry():
    reg = global_registry()
    reg.clear()
    register_demo_schemas(reg)
    register_tick_schemas(reg)
    yield reg
    reg.clear()


def _seed_tick_file(root: Path, instruments: tuple[str, ...]) -> None:
    """Two instruments, a handful of ticks each across a few minutes."""
    d = root / "01_Raw" / "01_Tick"
    d.mkdir(parents=True, exist_ok=True)
    rows = []
    for inst in instruments:
        base_price = 10.0 if inst.startswith("sz") else 100.0
        cum_v = 0
        cum_t = 0.0
        for i, (h, m, s) in enumerate(
            [(9, 25, 0), (9, 30, 0), (9, 30, 30), (9, 31, 0), (14, 57, 0)]
        ):
            cum_v += 100 * (i + 1)
            price = base_price + i * 0.1
            cum_t += 100 * (i + 1) * price
            rows.append(
                {
                    "timestamp": np.datetime64(
                        f"{_D.isoformat()}T{h:02d}:{m:02d}:{s:02d}", "ns"
                    ),
                    "instrument": inst,
                    "now": price,
                    "volume": cum_v,
                    "turnover": cum_t,
                    "bid1": price - 0.01,
                    "ask1": price + 0.01,
                    "bid1Volume": 100,
                    "ask1Volume": 120,
                }
            )
    cols: dict[str, pa.Array] = {
        "timestamp": pa.array(
            pd.to_datetime([r["timestamp"] for r in rows]).tz_localize("Asia/Shanghai"),
            type=pa.timestamp("ns", tz="Asia/Shanghai"),
        ),
        "instrument": pa.array([r["instrument"] for r in rows], type=pa.string()),
    }
    for f in _TICK_FIELDS:
        if f.endswith("Volume") or f == "volume":
            cols[f] = pa.array([int(r.get(f, 0)) for r in rows], type=pa.int64())
        else:
            cols[f] = pa.array([float(r.get(f, 0.0)) for r in rows], type=pa.float64())
    pq.write_table(pa.table(cols), d / f"{_D.strftime('%Y%m%d')}.parquet")


class TestIntradayRunnerE2E:
    def test_tick_to_1m_run_and_reload(self, tmp_path: Path, registry) -> None:
        instruments = ("sh600519", "sz000001")
        _seed_tick_file(tmp_path, instruments)
        root = DataRoot.from_env(tmp_path)
        calendar = Calendar.a_share()
        tick_loader = ParquetTickLoader(
            registry=registry, pathing=TickPathing(root=root, legacy=True)
        )
        sink = ParquetIntradaySink(root=root)
        writer = ParquetRegistryWriter(events_dir=root.registry_events_root(), run_id="testrun")
        runner = IntradayDerivedRunner(
            tick_loader=tick_loader,
            sink=sink,
            calendar=calendar,
            registry=writer,
            artifacts=root,
            run_id="testrun",
        )
        results = runner.run(compute_tick_to_1m, start=_D, end=_D)
        writer.flush()
        assert len(results) == 1
        assert results[0].status == "ok"

        # Output file exists at the standard intraday path.
        out = root.raw_intraday(DatasetKey("stock.1m.quotation"), _D)
        assert out.exists()

        # Reload through the normal dense loader (the factor chain's entry point).
        loader = ParquetDataLoader(root=root, calendar=calendar, registry=registry)
        panel = loader.load(
            DataRequest(key=DatasetKey("stock.1m.quotation"), date=_D)
        )
        assert panel.instruments == instruments
        assert set(OUTPUT_FIELDS).issubset(set(panel.fields))

        # Conservation: per-instrument sum of bar volume == final cumulative.
        vol = panel.field("volume")  # (N, T)
        for i in range(len(instruments)):
            total = np.nansum(vol[i])
            assert total == 1500  # 100*(1+2+3+4+5)

    def test_idempotent_skip(self, tmp_path: Path, registry) -> None:
        _seed_tick_file(tmp_path, ("sz000001",))
        root = DataRoot.from_env(tmp_path)
        calendar = Calendar.a_share()
        runner = IntradayDerivedRunner(
            tick_loader=ParquetTickLoader(
                registry=registry, pathing=TickPathing(root=root, legacy=True)
            ),
            sink=ParquetIntradaySink(root=root),
            calendar=calendar,
            registry=ParquetRegistryWriter(events_dir=root.registry_events_root()),
            artifacts=root,
        )
        runner.run(compute_tick_to_1m, start=_D, end=_D)
        second = runner.run(compute_tick_to_1m, start=_D, end=_D)
        assert second[0].status == "skipped"
