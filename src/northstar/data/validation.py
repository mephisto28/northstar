"""Panel-vs-schema validation utilities."""

from __future__ import annotations

import numpy as np

from northstar.core.errors import DataContractError
from northstar.core.panel import PanelBlockDense
from northstar.data.schemas import DatasetSchema

_NUMPY_DTYPE_BY_SCHEMA: dict[str, np.dtype] = {
    "float64": np.dtype("float64"),
    "float32": np.dtype("float32"),
    "int64": np.dtype("int64"),
    "int32": np.dtype("int32"),
    "bool": np.dtype("bool"),
}


def validate_dtype(arr: np.ndarray, *, expected: str, field_name: str) -> None:
    if expected == "string":
        if arr.dtype.kind not in {"U", "O"}:
            raise DataContractError(
                f"field {field_name!r}: expected string dtype, got {arr.dtype}"
            )
        return
    want = _NUMPY_DTYPE_BY_SCHEMA.get(expected)
    if want is None:
        raise DataContractError(f"unknown schema dtype {expected!r}")
    if arr.dtype != want:
        raise DataContractError(
            f"field {field_name!r}: expected dtype {want}, got {arr.dtype}"
        )


def validate_unique_index(timestamps: np.ndarray, instruments: tuple[str, ...]) -> None:
    if len(set(instruments)) != len(instruments):
        raise DataContractError("instruments are not unique")
    if timestamps.size and np.any(np.diff(timestamps.view("int64")) <= 0):
        raise DataContractError("timestamps are not strictly increasing or unique")


def validate_panel_against_schema(panel: PanelBlockDense, schema: DatasetSchema) -> None:
    """Check fields exist in schema, dtype matches, index is unique."""
    for f in panel.fields:
        if not schema.has_field(f):
            raise DataContractError(
                f"panel has field {f!r} not declared in schema {schema.key.name}"
            )
    # Validate dtype on the field axis (panel.data is uniform across fields).
    if panel.data.size:
        # Use first field as canonical for numeric panels.
        first = schema.field(panel.fields[0])
        validate_dtype(panel.data[0], expected=first.dtype, field_name=first.name)
    validate_unique_index(panel.axis.timestamps, panel.instruments)
