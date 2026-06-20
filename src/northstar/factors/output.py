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
