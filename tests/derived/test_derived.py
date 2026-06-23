"""Tests for derived decorator + InMemorySink + small e2e."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import SchemaViolationError
from northstar.core.panel import DailyRow, PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.data.demo_schemas import register_demo_schemas
from northstar.data.schemas import SchemaRegistry, global_registry
from northstar.derived.decorator import derived
from northstar.derived.sink import InMemoryDerivedSink
from northstar.factors.deps import IntradayDep
from northstar.registry.manifest import DerivedManifest


# ---- decorator -------------------------------------------------------------

class TestDerivedDecorator:
    def test_builds_manifest(self) -> None:
        @derived(
            name="stock.1d.demo",
            version="1.0",
            inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            fields=("a",),
            deterministic=True,
        )
        def compute(quotation, *, axis, universe, date):
            return DailyRow(
                date=date,
                fields=("a",),
                instruments=universe.instruments,
                values=np.zeros((1, len(universe)), dtype=np.float64),
            )

        assert isinstance(compute, DerivedManifest)
        assert compute.name == "stock.1d.demo"
        assert compute.version == "1.0"
        assert len(compute.content_hash) == 64
        assert compute.fields == ("a",)
        assert compute.deps[0].kind == "intraday"

    def test_rejects_parallel_kernel_when_deterministic(self) -> None:
        with pytest.raises(SchemaViolationError):
            @derived(
                name="stock.1d.bad",
                version="1.0",
                inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
                fields=("a",),
            )
            def compute(quotation, *, axis, universe, date):
                # numba style: parallel=True
                _ = "parallel=True"
                return np.zeros((1, len(universe)))

    def test_rejects_missing_binding(self) -> None:
        with pytest.raises(SchemaViolationError):
            @derived(
                name="stock.1d.bad",
                version="1.0",
                inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
                fields=("a",),
            )
            def compute(*, axis, universe, date):  # missing "quotation"
                return np.zeros((1, len(universe)))


# ---- content_hash invariance ----------------------------------------------

class TestContentHash:
    def test_comment_changes_dont_affect_hash(self) -> None:
        @derived(
            name="stock.1d.demo",
            version="1.0",
            inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            fields=("a",),
        )
        def compute_a(quotation, *, axis, universe, date):
            """Docstring 1."""
            return np.zeros((1, len(universe)))

        @derived(
            name="stock.1d.demo",
            version="1.0",
            inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            fields=("a",),
        )
        def compute_b(quotation, *, axis, universe, date):
            """Different docstring."""
            return np.zeros((1, len(universe)))

        assert compute_a.content_hash == compute_b.content_hash

    def test_version_bump_changes_hash(self) -> None:
        @derived(
            name="stock.1d.demo",
            version="1.0",
            inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            fields=("a",),
        )
        def compute_v1(quotation, *, axis, universe, date):
            return np.zeros((1, len(universe)))

        @derived(
            name="stock.1d.demo",
            version="1.1",
            inputs=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            fields=("a",),
        )
        def compute_v2(quotation, *, axis, universe, date):
            return np.zeros((1, len(universe)))

        assert compute_v1.content_hash != compute_v2.content_hash


# ---- InMemoryDerivedSink round-trip ---------------------------------------

class TestInMemorySink:
    def test_write_then_read(self) -> None:
        sink = InMemoryDerivedSink()
        instruments = ("a", "b")
        for d in (date(2024, 1, 2), date(2024, 1, 3)):
            row = DailyRow(
                date=d,
                fields=("x",),
                instruments=instruments,
                values=np.array([[d.day, d.day + 1]], dtype=np.float64),
            )
            sink.write(row, namespace=DatasetKey("stock.1d.demo"), version="1.0")

        panel = sink.read(
            DatasetKey("stock.1d.demo"),
            "1.0",
            start=date(2024, 1, 2),
            end=date(2024, 1, 3),
        )
        assert panel.shape == (1, 2, 2)
        # Values should reflect deterministic write order.
        assert panel.data[0, 0, 0] == 2
        assert panel.data[0, 1, 1] == 4
