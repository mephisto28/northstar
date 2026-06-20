"""Domain types: DatasetKey, Frequency, EntityType.

DatasetKey is the global naming for everything that can be loaded or written.
``<entity>.<frequency>.<dataset>[.<field>]``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class EntityType(str, Enum):
    """Coarse entity classification, controls partitioning of namespaces."""

    STOCK = "stock"
    INDEX = "index"
    FUTURE = "future"
    OPTION = "option"
    FUND = "fund"
    IND = "ind"
    MARKET = "market"

    @classmethod
    def from_value(cls, value: str) -> EntityType:
        try:
            return cls(value)
        except ValueError as exc:
            raise ValueError(f"unknown entity type: {value!r}") from exc


class Frequency(str, Enum):
    """Sampling frequency.

    Intraday frequencies are those strictly finer than ``1d``.
    """

    TICK = "tick"
    S1 = "1s"
    S3 = "3s"
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    D1 = "1d"

    @classmethod
    def from_value(cls, value: str) -> Frequency:
        try:
            return cls(value)
        except ValueError as exc:
            raise ValueError(f"unknown frequency: {value!r}") from exc

    @property
    def is_intraday(self) -> bool:
        return self is not Frequency.D1

    @property
    def is_tick(self) -> bool:
        return self is Frequency.TICK


_FREQUENCY_VALUES = {f.value for f in Frequency}
_ENTITY_VALUES = {e.value for e in EntityType}


@dataclass(frozen=True, slots=True)
class DatasetKey:
    """Global dataset namespace.

    ``name`` is the canonical string. ``entity`` / ``frequency`` / ``dataset`` /
    ``field`` are derived properties parsed from the string. Field is optional;
    when omitted, the key represents the namespace level (``namespace`` == ``name``).
    """

    name: str

    def __post_init__(self) -> None:
        parts = self.name.split(".")
        if len(parts) < 3 or len(parts) > 4:
            raise ValueError(
                f"DatasetKey must have 3 or 4 segments, got: {self.name!r}"
            )
        entity, freq, _, *_field = parts
        if entity not in _ENTITY_VALUES:
            raise ValueError(f"invalid entity in {self.name!r}: {entity!r}")
        if freq not in _FREQUENCY_VALUES:
            raise ValueError(f"invalid frequency in {self.name!r}: {freq!r}")
        for segment in parts:
            if not segment:
                raise ValueError(f"empty segment in {self.name!r}")
            if "*" in segment or "?" in segment:
                raise ValueError(f"wildcards not allowed in {self.name!r}")

    @property
    def entity(self) -> EntityType:
        return EntityType.from_value(self.name.split(".")[0])

    @property
    def frequency(self) -> Frequency:
        return Frequency.from_value(self.name.split(".")[1])

    @property
    def dataset(self) -> str:
        return self.name.split(".")[2]

    @property
    def namespace(self) -> str:
        return ".".join(self.name.split(".")[:3])

    @property
    def field_name(self) -> str | None:
        parts = self.name.split(".")
        return parts[3] if len(parts) == 4 else None

    @property
    def namespace_key(self) -> DatasetKey:
        return DatasetKey(self.namespace)

    @property
    def path_segment(self) -> str:
        """Disk-safe namespace segment: dots replaced with ``__``."""
        return self.namespace.replace(".", "__")

    def with_field(self, field: str) -> DatasetKey:
        return DatasetKey(f"{self.namespace}.{field}")
