"""Clock implementations."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol

from northstar.core.calendar import Calendar


class Clock(Protocol):
    def now(self) -> datetime: ...

    def steps(self) -> Iterator[datetime]: ...


@dataclass(frozen=True, slots=True)
class HistoricalClock:
    """Advance through a list of historical session dates."""

    calendar: Calendar
    start: date
    end: date

    def now(self) -> datetime:
        return datetime.combine(self.start, datetime.min.time())

    def steps(self) -> Iterator[datetime]:
        for d in self.calendar.sessions_between(self.start, self.end):
            yield datetime.combine(d, datetime.min.time())

    def session_dates(self) -> tuple[date, ...]:
        return self.calendar.sessions_between(self.start, self.end)


@dataclass(frozen=True, slots=True)
class WallClock:
    def now(self) -> datetime:
        return datetime.now(tz=UTC)

    def steps(self) -> Iterator[datetime]:  # pragma: no cover — live tier
        raise NotImplementedError("WallClock has no historical iterator")
