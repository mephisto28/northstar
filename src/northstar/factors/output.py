"""Factor output declaration."""

from __future__ import annotations

from dataclasses import dataclass

from northstar.core.domain import DatasetKey


@dataclass(frozen=True, slots=True)
class FactorOutput:
    key: DatasetKey
    dtype: str = "float64"
    shape: str = "(T, N)"

    def __post_init__(self) -> None:
        if self.shape not in {"(T, N)", "(N,)", "(N, 1)"}:
            raise ValueError(f"unsupported FactorOutput.shape: {self.shape!r}")


@dataclass(frozen=True, slots=True)
class StyleFactorOutput:
    """Multi-field daily output declaration for a style factor.

    A style factor emits one ``DailyRow`` of shape ``(F, N)``: F named fields
    (multiple parameterisations of the same family), N instruments. ``key`` is
    the namespace-level family dataset (e.g. ``stock.1d.style_momentum``);
    ``fields`` are the leaf columns written into that family's table.
    """

    key: DatasetKey
    fields: tuple[str, ...]
    dtype: str = "float64"

    def __post_init__(self) -> None:
        if self.key.field_name is not None:
            raise ValueError(
                f"StyleFactorOutput.key must be namespace-level, got {self.key.name}"
            )
        if not self.fields:
            raise ValueError("StyleFactorOutput.fields must be non-empty")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError(f"duplicate fields in StyleFactorOutput: {self.fields}")

    @property
    def family(self) -> str:
        """Family identifier = the dataset segment of the namespace."""
        return self.key.dataset
