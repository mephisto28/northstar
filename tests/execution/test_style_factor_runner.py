"""End-to-end: run the style_momentum family over parquet daily fixtures.

Seeds a daily close-price panel, runs the style factor through ``BatchRunner``,
and reads the multi-field ``DailyRow`` output back through the daily sink.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from adapters.storage.parquet import ParquetDataLoader, ParquetDerivedSink
from adapters.storage.pathing import DataRoot
from northstar.context.builder import ContextBuilder
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey
from northstar.core.errors import ShapeViolationError
from northstar.core.panel import DailyRow
from northstar.core.universe import Universe
from northstar.data.demo_schemas import register_demo_schemas
from northstar.data.schemas import global_registry
from northstar.execution.runner import BatchRunner
from northstar.factors.style.momentum import style_momentum
from northstar.registry.writer import ParquetRegistryWriter

_INSTRUMENTS = ("000001.SZ", "600519.SH")


@pytest.fixture()
def registry():
    reg = global_registry()
    reg.clear()
    register_demo_schemas(reg)
    yield reg
    reg.clear()


def _seed_daily_close(root: DataRoot, calendar: Calendar, start: date, end: date) -> None:
    """One parquet per session with a rising close price per instrument."""
    key = DatasetKey("stock.1d.quotation")
    for i, d in enumerate(calendar.sessions_between(start, end)):
        df = pd.DataFrame(
            {
                "datetime": [np.datetime64(d, "ns")] * len(_INSTRUMENTS),
                "instrument": list(_INSTRUMENTS),
                # Monotone increasing so momentum is well-defined and positive.
                "close": [10.0 + i + j for j in range(len(_INSTRUMENTS))],
            }
        )
        path = root.raw_daily(key, d)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path, engine="pyarrow", index=False)


class TestStyleFactorRunnerE2E:
    def test_run_and_read_back(self, tmp_path: Path, registry) -> None:
        root = DataRoot.from_env(tmp_path)
        calendar = Calendar.a_share()
        # 260 sessions of history so a 252-window factor has enough lookback.
        hist_start = date(2023, 1, 2)
        run_start = date(2024, 3, 1)
        run_end = date(2024, 3, 5)
        _seed_daily_close(root, calendar, hist_start, run_end)

        loader = ParquetDataLoader(root=root, calendar=calendar, registry=registry)
        derived_sink = ParquetDerivedSink(root=root, calendar=calendar, loader=loader)
        builder = ContextBuilder(loader=loader, sink=derived_sink, calendar=calendar)
        writer = ParquetRegistryWriter(events_dir=root.registry_events_root(), run_id="stylerun")
        universe = Universe.from_iterable(_INSTRUMENTS, label="test")

        runner = BatchRunner(
            loader=loader,
            context_builder=builder,
            calendar=calendar,
            registry=writer,
            paths=root,
            factor_sink=None,  # not used by the style path
            sink=derived_sink,
            run_id="stylerun",
            shadow=True,
        )
        results = runner.run_style_factor(
            style_momentum, start=run_start, end=run_end, universe=universe
        )
        writer.flush()

        assert all(r.status == "ok" for r in results), [r.error for r in results]

        # Read back the multi-field family output through the daily sink.
        panel = derived_sink.read(
            DatasetKey("stock.1d.style_momentum"),
            "1.0",
            start=run_start,
            end=run_end,
        )
        assert set(style_momentum.fields).issubset(set(panel.fields))
        assert panel.n_instruments == len(_INSTRUMENTS)
        # Fusion is the mean of the three momentum fields (all finite here).
        fusion = panel.field("mom_fusion_v1")
        assert np.isfinite(fusion).all()

    def test_missing_history_fails_cleanly(self, tmp_path: Path, registry) -> None:
        root = DataRoot.from_env(tmp_path)
        calendar = Calendar.a_share()
        # Only a handful of history days — the 252-session lookback points at
        # dates whose parquet files don't exist, so the step fails cleanly
        # (recorded, not crashed) rather than producing output.
        _seed_daily_close(root, calendar, date(2024, 1, 2), date(2024, 3, 5))

        loader = ParquetDataLoader(root=root, calendar=calendar, registry=registry)
        derived_sink = ParquetDerivedSink(root=root, calendar=calendar, loader=loader)
        builder = ContextBuilder(loader=loader, sink=derived_sink, calendar=calendar)
        writer = ParquetRegistryWriter(events_dir=root.registry_events_root(), run_id="stylerun2")
        universe = Universe.from_iterable(_INSTRUMENTS, label="test")

        runner = BatchRunner(
            loader=loader,
            context_builder=builder,
            calendar=calendar,
            registry=writer,
            paths=root,
            sink=derived_sink,
            run_id="stylerun2",
            shadow=True,
        )
        results = runner.run_style_factor(
            style_momentum, start=date(2024, 3, 1), end=date(2024, 3, 5), universe=universe
        )
        writer.flush()
        assert all(r.status == "failed" for r in results)
        assert results and all(r.error for r in results)

    def test_incremental_skips_existing_days(self, tmp_path: Path, registry) -> None:
        root = DataRoot.from_env(tmp_path)
        calendar = Calendar.a_share()
        _seed_daily_close(root, calendar, date(2023, 1, 2), date(2024, 3, 5))

        loader = ParquetDataLoader(root=root, calendar=calendar, registry=registry)
        derived_sink = ParquetDerivedSink(root=root, calendar=calendar, loader=loader)
        builder = ContextBuilder(loader=loader, sink=derived_sink, calendar=calendar)
        writer = ParquetRegistryWriter(events_dir=root.registry_events_root(), run_id="inc")
        universe = Universe.from_iterable(_INSTRUMENTS, label="test")
        runner = BatchRunner(
            loader=loader,
            context_builder=builder,
            calendar=calendar,
            registry=writer,
            paths=root,
            sink=derived_sink,
            run_id="inc",
            shadow=True,
        )

        # First run: materialise a two-day range.
        first = runner.run_style_factor(
            style_momentum, start=date(2024, 3, 1), end=date(2024, 3, 4), universe=universe
        )
        assert all(r.status == "ok" for r in first)

        # Second run over an overlapping+extended range: the already-written days
        # skip, only the new tail day computes.
        second = runner.run_style_factor(
            style_momentum, start=date(2024, 3, 1), end=date(2024, 3, 5), universe=universe
        )
        by_status = {r.date: r.status for r in second}
        assert by_status[date(2024, 3, 1)] == "skipped"
        assert by_status[date(2024, 3, 4)] == "skipped"
        assert by_status[date(2024, 3, 5)] == "ok"

        # --force recomputes everything.
        forced = runner.run_style_factor(
            style_momentum,
            start=date(2024, 3, 1),
            end=date(2024, 3, 5),
            universe=universe,
            force=True,
        )
        writer.flush()
        assert all(r.status == "ok" for r in forced)


class TestNormalizeStyleRow:
    """A compute returning a DailyRow with a wrong date/instrument order must
    be rejected, not silently written."""

    def _runner(self, tmp_path: Path) -> BatchRunner:
        root = DataRoot.from_env(tmp_path)
        calendar = Calendar.a_share()
        loader = ParquetDataLoader(root=root, calendar=calendar, registry=global_registry())
        derived_sink = ParquetDerivedSink(root=root, calendar=calendar, loader=loader)
        builder = ContextBuilder(loader=loader, sink=derived_sink, calendar=calendar)
        return BatchRunner(
            loader=loader,
            context_builder=builder,
            calendar=calendar,
            registry=ParquetRegistryWriter(events_dir=root.registry_events_root()),
            sink=derived_sink,
        )

    def test_wrong_date_rejected(self, tmp_path: Path, registry) -> None:
        runner = self._runner(tmp_path)
        universe = Universe.from_iterable(_INSTRUMENTS, label="test")
        bad = DailyRow(
            date=date(2024, 3, 2),  # != run date
            fields=style_momentum.fields,
            instruments=_INSTRUMENTS,
            values=np.zeros((len(style_momentum.fields), len(_INSTRUMENTS))),
        )
        with pytest.raises(ShapeViolationError):
            runner._normalize_style_row(bad, style_momentum, date(2024, 3, 1), universe)

    def test_wrong_instruments_rejected(self, tmp_path: Path, registry) -> None:
        runner = self._runner(tmp_path)
        universe = Universe.from_iterable(_INSTRUMENTS, label="test")
        bad = DailyRow(
            date=date(2024, 3, 1),
            fields=style_momentum.fields,
            instruments=("111111.SZ", "222222.SH"),  # sorted, but wrong instruments
            values=np.zeros((len(style_momentum.fields), 2)),
        )
        with pytest.raises(ShapeViolationError):
            runner._normalize_style_row(bad, style_momentum, date(2024, 3, 1), universe)
