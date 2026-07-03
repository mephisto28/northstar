"""Tests for the @style_factor decorator + StyleFactorManifest invariants."""

from __future__ import annotations

import numpy as np
import pytest

from northstar.core.domain import DatasetKey
from northstar.core.errors import SchemaViolationError
from northstar.factors.deps import DailyDep
from northstar.factors.output import StyleFactorOutput
from northstar.factors.style.decorator import style_factor
from northstar.registry.manifest import StyleFactorManifest

_FIELDS = ("mom252_30", "mom126_20", "mom_fusion_v1")


def _build():
    @style_factor(
        name="stock.1d.style_momentum",
        version="1.0",
        output=StyleFactorOutput(
            key=DatasetKey("stock.1d.style_momentum"),
            fields=_FIELDS,
        ),
        needs_daily=[DailyDep(DatasetKey("stock.1d.quotation.close"), window=252)],
    )
    def compute(close, *, axis, universe):
        return np.zeros((len(_FIELDS), len(universe)))

    return compute


class TestStyleFactorDecorator:
    def test_builds_manifest(self) -> None:
        m = _build()
        assert isinstance(m, StyleFactorManifest)
        assert m.kind == "style_factor"
        assert m.output_key == DatasetKey("stock.1d.style_momentum")
        assert m.fields == _FIELDS
        assert m.family == "style_momentum"
        assert m.category == "style"
        assert len(m.daily_deps) == 1
        # One FieldRef per field (not a single hardcoded "value").
        assert tuple(fr.field for fr in m.outputs_schema) == _FIELDS

    def test_missing_binding_rejected(self) -> None:
        with pytest.raises(SchemaViolationError):
            @style_factor(
                name="stock.1d.style_momentum",
                version="1.0",
                output=StyleFactorOutput(
                    key=DatasetKey("stock.1d.style_momentum"), fields=_FIELDS
                ),
                needs_daily=[DailyDep(DatasetKey("stock.1d.quotation.close"), window=5)],
            )
            def compute(*, axis, universe):  # missing "close"
                return np.zeros((len(_FIELDS), len(universe)))

    def test_no_deps_rejected(self) -> None:
        with pytest.raises(SchemaViolationError):
            @style_factor(
                name="stock.1d.style_momentum",
                version="1.0",
                output=StyleFactorOutput(
                    key=DatasetKey("stock.1d.style_momentum"), fields=_FIELDS
                ),
            )
            def compute(*, axis, universe):
                return np.zeros((len(_FIELDS), len(universe)))

    def test_name_output_mismatch_rejected(self) -> None:
        with pytest.raises(SchemaViolationError):
            @style_factor(
                name="stock.1d.style_momentum",
                version="1.0",
                output=StyleFactorOutput(
                    key=DatasetKey("stock.1d.style_value"), fields=_FIELDS
                ),
                needs_daily=[DailyDep(DatasetKey("stock.1d.quotation.close"), window=5)],
            )
            def compute(close, *, axis, universe):
                return np.zeros((len(_FIELDS), len(universe)))

    def test_content_hash_stable_and_field_sensitive(self) -> None:
        m1 = _build()
        m2 = _build()
        assert m1.content_hash == m2.content_hash
        assert len(m1.content_hash) == 64

        @style_factor(
            name="stock.1d.style_momentum",
            version="1.0",
            output=StyleFactorOutput(
                key=DatasetKey("stock.1d.style_momentum"),
                fields=("mom252_30", "mom126_20"),  # different field set
            ),
            needs_daily=[DailyDep(DatasetKey("stock.1d.quotation.close"), window=252)],
        )
        def compute(close, *, axis, universe):
            return np.zeros((2, len(universe)))

        assert compute.content_hash != m1.content_hash


class TestStyleFactorOutput:
    def test_namespace_level_required(self) -> None:
        with pytest.raises(ValueError):
            StyleFactorOutput(key=DatasetKey("stock.1d.style_momentum.mom"), fields=_FIELDS)

    def test_fields_non_empty(self) -> None:
        with pytest.raises(ValueError):
            StyleFactorOutput(key=DatasetKey("stock.1d.style_momentum"), fields=())

    def test_duplicate_fields_rejected(self) -> None:
        with pytest.raises(ValueError):
            StyleFactorOutput(
                key=DatasetKey("stock.1d.style_momentum"), fields=("a", "a")
            )
