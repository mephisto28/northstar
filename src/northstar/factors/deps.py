"""Shared dependency dataclasses used by both derived and factor decorators."""

from __future__ import annotations

from dataclasses import dataclass

from northstar.core.domain import DatasetKey


@dataclass(frozen=True, slots=True)
class IntradayDep:
    key: DatasetKey
    fields: tuple[str, ...] | None = None
    binding: str | None = None

    def binding_name(self) -> str:
        return self.binding or self.key.dataset


@dataclass(frozen=True, slots=True)
class TickDep:
    """Reference to a tick dataset consumed by an intraday-derived job."""

    key: DatasetKey
    columns: tuple[str, ...] | None = None
    binding: str | None = None
    session_only: bool = False

    def binding_name(self) -> str:
        return self.binding or self.key.dataset


@dataclass(frozen=True, slots=True)
class DailyDep:
    """Reference to a field of a derived daily dataset, with lookback window."""

    key: DatasetKey  # must carry .field_name
    window: int
    binding: str | None = None

    def __post_init__(self) -> None:
        if self.window < 1:
            raise ValueError(f"DailyDep.window must be >= 1, got {self.window}")
        if self.key.field_name is None:
            raise ValueError(
                f"DailyDep.key must include a field, got namespace-only {self.key.name}"
            )

    def binding_name(self) -> str:
        # Default to the field name so the factor signature reads naturally.
        return self.binding or (self.key.field_name or "value")


@dataclass(frozen=True, slots=True)
class FactorDep:
    name: str
    version: str
    window: int = 1
    binding: str | None = None

    def binding_name(self) -> str:
        return self.binding or self.name
