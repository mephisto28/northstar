"""Computation manifests: stable identity of derived / factor / model."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from northstar.core.domain import DatasetKey


@dataclass(frozen=True, slots=True)
class DepRef:
    """A single dependency edge with version + binding metadata."""

    kind: str  # "intraday" | "daily" | "factor"
    key: str  # DatasetKey.name (with field) or "factor:<name>"
    version: str
    window: int = 1
    binding: str | None = None

    def signature(self) -> str:
        return f"{self.kind}:{self.key}@{self.version}:w={self.window}"


@dataclass(frozen=True, slots=True)
class FieldRef:
    key: DatasetKey
    field: str
    dtype: str

    def signature(self) -> str:
        return f"{self.key.namespace}.{self.field}:{self.dtype}"


@dataclass(frozen=True, slots=True)
class ComputationManifest:
    """Common manifest base shared by derived / factor / model."""

    kind: str  # "derived" | "factor" | "model"
    name: str
    version: str
    content_hash: str
    deps: tuple[DepRef, ...]
    inputs_schema: tuple[FieldRef, ...]
    outputs_schema: tuple[FieldRef, ...]
    deterministic: bool
    author: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    notes: str = ""

    # The Python callable is *not* part of the manifest identity; we store it as
    # a non-hashed attribute so runners can invoke it without re-resolving.
    compute: Callable[..., Any] | None = None

    @property
    def fully_qualified(self) -> str:
        return f"{self.kind}:{self.name}@{self.version}"


@dataclass(frozen=True, slots=True)
class DerivedManifest(ComputationManifest):
    """Derived job manifest; ``kind`` fixed to ``"derived"``."""

    fields: tuple[str, ...] = ()

    @property
    def output_key(self) -> DatasetKey:
        return DatasetKey(self.name)


@dataclass(frozen=True, slots=True)
class IntradayDerivedManifest(ComputationManifest):
    """Intraday derived job manifest (tick -> bar); ``kind`` == ``"intraday_derived"``.

    Output is a ``(F, N, T)`` ``PanelBlockDense`` on a bar grid, distinct from
    ``DerivedManifest`` which outputs a daily ``DailyRow (F, N)``.
    """

    fields: tuple[str, ...] = ()
    out_frequency: str = "1m"

    @property
    def output_key(self) -> DatasetKey:
        return DatasetKey(self.name)


@dataclass(frozen=True, slots=True)
class FactorManifest(ComputationManifest):
    """Factor manifest; ``kind`` fixed to ``"factor"``."""

    output_key: DatasetKey | None = None
    output_shape: str = "(T, N)"

    @property
    def daily_deps(self) -> tuple[DepRef, ...]:
        return tuple(d for d in self.deps if d.kind == "daily")

    @property
    def intraday_deps(self) -> tuple[DepRef, ...]:
        return tuple(d for d in self.deps if d.kind == "intraday")

    @property
    def factor_deps(self) -> tuple[DepRef, ...]:
        return tuple(d for d in self.deps if d.kind == "factor")


@dataclass(frozen=True, slots=True)
class StyleFactorManifest(ComputationManifest):
    """Style factor manifest; ``kind`` fixed to ``"style_factor"``.

    Unlike ``FactorManifest`` (single ``value`` field, ``(T, N)`` output), a
    style factor emits a multi-field daily ``DailyRow (F, N)`` — the same shape
    a ``@derived`` job produces — so it writes through a ``DerivedSink`` into a
    per-family daily table. ``category`` groups style factors so they can be
    filtered out of the general factor set.
    """

    output_key: DatasetKey | None = None
    fields: tuple[str, ...] = ()
    family: str = ""
    category: str = "style"

    @property
    def daily_deps(self) -> tuple[DepRef, ...]:
        return tuple(d for d in self.deps if d.kind == "daily")

    @property
    def intraday_deps(self) -> tuple[DepRef, ...]:
        return tuple(d for d in self.deps if d.kind == "intraday")

    @property
    def factor_deps(self) -> tuple[DepRef, ...]:
        return tuple(d for d in self.deps if d.kind == "factor")
