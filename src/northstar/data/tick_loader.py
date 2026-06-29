"""``TickLoader`` Protocol + ``TickRequest``.

Tick reading is a separate Protocol from ``DataLoader`` because it returns a
``TickBlock`` (irregular event stream), not a dense panel. Implementations live
in ``adapters/storage/``. See ``docs/core-design/tick.md``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date as date_t
from typing import Protocol

from northstar.core.domain import DatasetKey
from northstar.core.tick import TickBlock


@dataclass(frozen=True, slots=True)
class TickRequest:
    """Declarative single-day tick load spec.

    ``columns=None`` loads all registered tick fields; ``instruments=None``
    loads the whole market. ``session_only`` drops pre-open / call-auction rows
    when the aggregation only wants continuous-session events.
    """

    key: DatasetKey
    date: date_t
    instruments: tuple[str, ...] | None = None
    columns: tuple[str, ...] | None = None
    session_only: bool = False

    def __post_init__(self) -> None:
        if self.key.field_name is not None:
            raise ValueError(
                f"TickRequest.key must be namespace-level, got {self.key.name}"
            )


class TickLoader(Protocol):
    """Backend-agnostic tick loader."""

    def load_tick(self, request: TickRequest) -> TickBlock:
        """Load one day of tick into a single ``TickBlock``."""
        ...

    def iter_instruments(self, request: TickRequest) -> Iterator[TickBlock]:
        """Stream the day grouped by instrument to bound peak memory.

        Each yielded block holds one (or a small batch of) instrument's events.
        Aggregation jobs that process per instrument should prefer this over
        ``load_tick`` for whole-market days.
        """
        ...

    def list_available_dates(self, key: DatasetKey) -> tuple[date_t, ...]: ...
