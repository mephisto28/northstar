"""Tests for the factor decorator + manifest invariants."""

from __future__ import annotations

import numpy as np
import pytest

from northstar.core.domain import DatasetKey
from northstar.core.errors import SchemaViolationError
from northstar.factors.decorator import factor
from northstar.factors.deps import DailyDep, IntradayDep
from northstar.factors.output import FactorOutput
from northstar.registry.manifest import FactorManifest


class TestFactorDecorator:
    def _build(self):
        @factor(
            name="demo_factor",
            version="1.0",
            output=FactorOutput(
                key=DatasetKey("stock.1m.demo"),
                dtype="float64",
                shape="(T, N)",
            ),
            needs_intraday=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            needs_daily=[DailyDep(DatasetKey("stock.1d.ofi_impact.expected"), window=5)],
        )
        def compute(quotation, expected, *, axis, universe):
            return np.zeros((axis.size, len(universe)))

        return compute

    def test_builds_manifest(self) -> None:
        m = self._build()
        assert isinstance(m, FactorManifest)
        assert m.output_key == DatasetKey("stock.1m.demo")
        assert len(m.intraday_deps) == 1
        assert len(m.daily_deps) == 1

    def test_missing_binding_rejected(self) -> None:
        with pytest.raises(SchemaViolationError):
            @factor(
                name="demo_factor",
                version="1.0",
                output=FactorOutput(key=DatasetKey("stock.1m.demo")),
                needs_intraday=[IntradayDep(DatasetKey("stock.1m.quotation"))],
            )
            def compute(*, axis, universe):  # missing quotation
                return np.zeros((axis.size, len(universe)))

    def test_no_deps_rejected(self) -> None:
        with pytest.raises(SchemaViolationError):
            @factor(
                name="demo_factor",
                version="1.0",
                output=FactorOutput(key=DatasetKey("stock.1m.demo")),
            )
            def compute(*, axis, universe):
                return np.zeros((axis.size, len(universe)))


class TestFactorOutput:
    def test_unsupported_shape(self) -> None:
        with pytest.raises(ValueError):
            FactorOutput(key=DatasetKey("stock.1m.demo"), shape="(X, Y, Z)")


class TestDailyDep:
    def test_window_must_be_positive(self) -> None:
        with pytest.raises(ValueError):
            DailyDep(DatasetKey("stock.1d.ofi_impact.expected"), window=0)

    def test_field_required(self) -> None:
        with pytest.raises(ValueError):
            DailyDep(DatasetKey("stock.1d.ofi_impact"), window=5)
