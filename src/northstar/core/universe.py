"""Universe: sorted, deduped tuple of instrument codes."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Universe:
    instruments: tuple[str, ...]
    label: str = ""

    def __post_init__(self) -> None:
        # Enforce sorted + unique invariant. We don't auto-sort because that hides
        # caller bugs; instead require the caller to use ``from_iterable``.
        if list(self.instruments) != sorted(set(self.instruments)):
            raise ValueError("Universe.instruments must be sorted and unique")

    @classmethod
    def from_iterable(cls, codes: Iterable[str], *, label: str = "") -> Universe:
        return cls(instruments=tuple(sorted(set(codes))), label=label)

    def __len__(self) -> int:
        return len(self.instruments)

    def __contains__(self, code: object) -> bool:
        if not isinstance(code, str):
            return False
        # Binary search is fine for the small universes the MVP supports.
        lo, hi = 0, len(self.instruments)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.instruments[mid] < code:
                lo = mid + 1
            else:
                hi = mid
        return lo < len(self.instruments) and self.instruments[lo] == code

    def index_of(self, code: str) -> int:
        lo, hi = 0, len(self.instruments)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.instruments[mid] < code:
                lo = mid + 1
            else:
                hi = mid
        if lo >= len(self.instruments) or self.instruments[lo] != code:
            raise KeyError(f"instrument {code!r} not in universe")
        return lo

    def intersect(self, other: Universe) -> Universe:
        return Universe.from_iterable(
            set(self.instruments) & set(other.instruments),
            label=f"{self.label}&{other.label}" if self.label and other.label else "",
        )
