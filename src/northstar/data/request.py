"""DataRequest: declarative load specification."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from northstar.core.domain import DatasetKey


@dataclass(frozen=True, slots=True)
class DataRequest:
    key: DatasetKey
    fields: tuple[str, ...] | None = None
    date: date | None = None
    start_date: date | None = None
    end_date: date | None = None
    instruments: tuple[str, ...] | None = None
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        single = self.date is not None
        ranged = self.start_date is not None or self.end_date is not None
        if single and ranged:
            raise ValueError("DataRequest accepts either date OR (start_date, end_date)")
        if not single and not ranged:
            raise ValueError("DataRequest requires either date or (start_date, end_date)")
        if ranged:
            if self.start_date is None or self.end_date is None:
                raise ValueError("DataRequest requires both start_date and end_date")
            if self.start_date > self.end_date:
                raise ValueError(
                    f"start_date {self.start_date} after end_date {self.end_date}"
                )
        if self.key.field_name is not None:
            raise ValueError(
                f"DataRequest.key must be namespace-level, got {self.key.name}"
            )

    @property
    def is_single_day(self) -> bool:
        return self.date is not None

    @property
    def date_range(self) -> tuple[date, date]:
        if self.is_single_day:
            assert self.date is not None
            return (self.date, self.date)
        assert self.start_date is not None and self.end_date is not None
        return (self.start_date, self.end_date)
