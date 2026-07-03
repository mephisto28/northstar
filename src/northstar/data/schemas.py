"""Schema registry: FieldSchema, DatasetSchema, SchemaRegistry.

Registry is *not* a global singleton by default — tests create fresh registries.
A module-level convenience instance is exposed via ``global_registry()`` for
production use; apps load schemas into it at startup.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from northstar.core.domain import DatasetKey
from northstar.core.errors import SchemaViolationError


@dataclass(frozen=True, slots=True)
class FieldSchema:
    name: str
    dtype: str
    semantic: str
    nullable: bool = True
    description: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("FieldSchema.name must be non-empty")
        if self.dtype not in _ALLOWED_DTYPES:
            raise ValueError(
                f"FieldSchema.dtype {self.dtype!r} not in {_ALLOWED_DTYPES}"
            )


_ALLOWED_DTYPES: Final = frozenset(
    {"float64", "float32", "int64", "int32", "bool", "string"}
)


@dataclass(frozen=True, slots=True)
class DatasetSchema:
    key: DatasetKey
    fields: tuple[FieldSchema, ...]
    index_columns: tuple[str, ...] = ("datetime", "instrument")
    source: str = "raw"
    version: str = "1.0"
    category: str | None = None

    def __post_init__(self) -> None:
        # Namespace-level key — no trailing field segment.
        if self.key.field_name is not None:
            raise ValueError(
                f"DatasetSchema.key must be namespace-level, got {self.key.name}"
            )
        if self.source not in {"raw", "tick", "derived", "factor", "evaluation"}:
            raise ValueError(f"unknown source {self.source!r}")
        if not self.fields:
            raise ValueError("DatasetSchema must declare at least one field")
        seen: set[str] = set()
        for f in self.fields:
            if f.name in seen:
                raise SchemaViolationError(
                    f"duplicate field {f.name!r} in dataset {self.key.name}"
                )
            seen.add(f.name)

    @property
    def field_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)

    def field(self, name: str) -> FieldSchema:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(f"field {name!r} not in dataset {self.key.name}")

    def has_field(self, name: str) -> bool:
        return any(f.name == name for f in self.fields)


class SchemaRegistry:
    """In-memory registry of dataset schemas keyed by namespace."""

    def __init__(self) -> None:
        self._by_namespace: dict[str, DatasetSchema] = {}

    def register(self, schema: DatasetSchema, *, replace: bool = False) -> None:
        ns = schema.key.namespace
        if ns in self._by_namespace and not replace:
            raise SchemaViolationError(f"dataset {ns!r} already registered")
        self._by_namespace[ns] = schema

    def register_many(self, schemas: Iterable[DatasetSchema], *, replace: bool = False) -> None:
        for s in schemas:
            self.register(s, replace=replace)

    def require(self, key: DatasetKey | str) -> DatasetSchema:
        ns = key.namespace if isinstance(key, DatasetKey) else key.split(".")[:3]
        ns_str = ".".join(ns) if isinstance(ns, list) else ns
        if ns_str not in self._by_namespace:
            raise SchemaViolationError(f"dataset {ns_str!r} not registered")
        return self._by_namespace[ns_str]

    def get(self, key: DatasetKey | str) -> DatasetSchema | None:
        try:
            return self.require(key)
        except SchemaViolationError:
            return None

    def list(self) -> tuple[DatasetSchema, ...]:
        return tuple(self._by_namespace.values())

    def clear(self) -> None:
        self._by_namespace.clear()


_GLOBAL = SchemaRegistry()


def global_registry() -> SchemaRegistry:
    return _GLOBAL
