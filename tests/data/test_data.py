"""Tests for the data contract layer."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from northstar.core.domain import DatasetKey
from northstar.core.errors import DataContractError, SchemaViolationError
from northstar.data.request import DataRequest
from northstar.data.schemas import DatasetSchema, FieldSchema, SchemaRegistry
from northstar.data.validation import (
    validate_dtype,
    validate_unique_index,
)


# ---- FieldSchema / DatasetSchema -------------------------------------------

class TestFieldSchema:
    def test_dtype_must_be_allowed(self) -> None:
        with pytest.raises(ValueError):
            FieldSchema("x", "complex128", "ratio")

    def test_empty_name_rejected(self) -> None:
        with pytest.raises(ValueError):
            FieldSchema("", "float64", "ratio")


class TestDatasetSchema:
    def test_duplicate_fields_rejected(self) -> None:
        with pytest.raises(SchemaViolationError):
            DatasetSchema(
                key=DatasetKey("stock.1d.ds"),
                fields=(
                    FieldSchema("x", "float64", "ratio"),
                    FieldSchema("x", "float64", "ratio"),
                ),
            )

    def test_field_only_key_rejected(self) -> None:
        with pytest.raises(ValueError):
            DatasetSchema(
                key=DatasetKey("stock.1d.ds.x"),
                fields=(FieldSchema("x", "float64", "ratio"),),
            )

    def test_empty_fields_rejected(self) -> None:
        with pytest.raises(ValueError):
            DatasetSchema(key=DatasetKey("stock.1d.ds"), fields=())


# ---- SchemaRegistry --------------------------------------------------------

class TestSchemaRegistry:
    def _schema(self) -> DatasetSchema:
        return DatasetSchema(
            key=DatasetKey("stock.1d.ds"),
            fields=(FieldSchema("x", "float64", "ratio"),),
            source="raw",
        )

    def test_register_and_require(self) -> None:
        reg = SchemaRegistry()
        s = self._schema()
        reg.register(s)
        assert reg.require("stock.1d.ds") is s

    def test_duplicate_register_rejected(self) -> None:
        reg = SchemaRegistry()
        reg.register(self._schema())
        with pytest.raises(SchemaViolationError):
            reg.register(self._schema())

    def test_replace_allowed(self) -> None:
        reg = SchemaRegistry()
        reg.register(self._schema())
        reg.register(self._schema(), replace=True)

    def test_missing_require_raises(self) -> None:
        reg = SchemaRegistry()
        with pytest.raises(SchemaViolationError):
            reg.require("stock.1d.unknown")


# ---- DataRequest -----------------------------------------------------------

class TestDataRequest:
    def test_single_day_or_range_required(self) -> None:
        with pytest.raises(ValueError):
            DataRequest(key=DatasetKey("stock.1d.ds"))

    def test_both_date_and_range_rejected(self) -> None:
        with pytest.raises(ValueError):
            DataRequest(
                key=DatasetKey("stock.1d.ds"),
                date=date(2024, 1, 2),
                start_date=date(2024, 1, 2),
                end_date=date(2024, 1, 5),
            )

    def test_start_after_end_rejected(self) -> None:
        with pytest.raises(ValueError):
            DataRequest(
                key=DatasetKey("stock.1d.ds"),
                start_date=date(2024, 1, 5),
                end_date=date(2024, 1, 2),
            )

    def test_field_only_key_rejected(self) -> None:
        with pytest.raises(ValueError):
            DataRequest(
                key=DatasetKey("stock.1d.ds.x"),
                date=date(2024, 1, 2),
            )


# ---- validation ------------------------------------------------------------

class TestValidation:
    def test_dtype_match(self) -> None:
        validate_dtype(np.zeros(3, dtype=np.float64), expected="float64", field_name="x")

    def test_dtype_mismatch_raises(self) -> None:
        with pytest.raises(DataContractError):
            validate_dtype(np.zeros(3, dtype=np.int64), expected="float64", field_name="x")

    def test_duplicate_index(self) -> None:
        ts = np.array([np.datetime64("2024-01-02T09:30")] * 2, dtype="datetime64[ns]")
        with pytest.raises(DataContractError):
            validate_unique_index(ts, ("a",))
