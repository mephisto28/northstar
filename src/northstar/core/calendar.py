"""Trading calendar and intraday grid construction.

The MVP ships a minimal A-share calendar implementation: weekdays minus a
configurable holiday set. Other markets / holiday data are deferred to
``002+``. Calendar is the **only** authority for trading-day math; downstream
modules must not implement their own.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import cast

import numpy as np

from northstar.core.domain import Frequency

_FREQ_MINUTES: dict[Frequency, int] = {
    Frequency.M1: 1,
    Frequency.M5: 5,
    Frequency.M15: 15,
    Frequency.M30: 30,
    Frequency.H1: 60,
}


@dataclass(frozen=True, slots=True)
class Session:
    """Continuous intraday session window (inclusive open, inclusive close)."""

    open: time
    close: time

    def contains(self, t: time) -> bool:
        return self.open <= t <= self.close


@dataclass(frozen=True, slots=True)
class SessionDef:
    """Named session definition attached to a TimeAxis.

    A market may have multiple non-contiguous sessions per day (morning + afternoon).
    ``label`` is opaque to the system; downstream modules just compare equality.
    """

    label: str
    sessions: tuple[Session, ...]


@dataclass(frozen=True, slots=True)
class Calendar:
    """Trading calendar.

    Holidays are explicit dates removed from the weekday baseline. ``tz`` is the
    IANA zone the session times live in.
    """

    market: str
    tz: str
    sessions: tuple[Session, ...]
    holidays: frozenset[date] = field(default_factory=frozenset)

    @property
    def session_def(self) -> SessionDef:
        return SessionDef(label=self.market, sessions=self.sessions)

    # ---- session membership -------------------------------------------------

    def is_session(self, d: date) -> bool:
        if d.weekday() >= 5:
            return False
        return d not in self.holidays

    def next_session(self, d: date) -> date:
        cur = d + timedelta(days=1)
        for _ in range(31):
            if self.is_session(cur):
                return cur
            cur += timedelta(days=1)
        raise ValueError(f"no trading day in 31 days after {d!r}")

    def prev_session(self, d: date) -> date:
        cur = d - timedelta(days=1)
        for _ in range(31):
            if self.is_session(cur):
                return cur
            cur -= timedelta(days=1)
        raise ValueError(f"no trading day in 31 days before {d!r}")

    def sessions_between(self, start: date, end: date) -> tuple[date, ...]:
        if start > end:
            raise ValueError(f"start {start!r} after end {end!r}")
        out: list[date] = []
        cur = start
        one = timedelta(days=1)
        while cur <= end:
            if self.is_session(cur):
                out.append(cur)
            cur += one
        return tuple(out)

    def lookback_window(self, d: date, window: int) -> tuple[date, ...]:
        """Return the window of sessions strictly before ``d``: ``[d-window, d-1]``."""
        if window <= 0:
            raise ValueError(f"window must be positive, got {window}")
        out: list[date] = []
        cur = self.prev_session(d)
        for _ in range(window):
            out.append(cur)
            cur = self.prev_session(cur)
        return tuple(reversed(out))

    # ---- intraday grids -----------------------------------------------------

    def intraday_grid(self, d: date, freq: Frequency) -> np.ndarray:
        """Build the intraday timestamps for date ``d`` at frequency ``freq``.

        Output is ``datetime64[ns]`` localized to the calendar tz (stored as
        naive UTC for portability; the TimeAxis records tz separately).
        """
        if not freq.is_intraday or freq is Frequency.TICK:
            raise ValueError(f"intraday_grid requires bar frequency, got {freq}")
        step_minutes = _FREQ_MINUTES.get(freq)
        if step_minutes is None:
            raise ValueError(f"unsupported intraday frequency: {freq}")
        out: list[np.datetime64] = []
        for session in self.sessions:
            t = datetime.combine(d, session.open)
            end = datetime.combine(d, session.close)
            step = timedelta(minutes=step_minutes)
            while t <= end:
                out.append(cast(np.datetime64, np.datetime64(t, "ns")))
                t += step
        return np.array(out, dtype="datetime64[ns]")

    @classmethod
    def a_share(cls, holidays: Iterable[date] = ()) -> Calendar:
        """Convenience factory: A-share calendar with morning + afternoon sessions."""
        return cls(
            market="cn",
            tz="Asia/Shanghai",
            sessions=(
                Session(open=time(9, 30), close=time(11, 30)),
                Session(open=time(13, 0), close=time(15, 0)),
            ),
            holidays=frozenset(holidays),
        )
