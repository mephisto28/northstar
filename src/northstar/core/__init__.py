"""Core domain: pure dataclasses, panels, calendar and time axis.

This package is the foundation of the entire system. It has zero side effects,
no I/O, no logging, and only depends on numpy. Everything is frozen / immutable.
"""

from __future__ import annotations

from northstar.core.calendar import Calendar, Session, SessionDef
from northstar.core.domain import DatasetKey, EntityType, Frequency
from northstar.core.errors import (
    DataContractError,
    InsufficientLookbackError,
    NorthstarError,
    SchemaViolationError,
    ShapeViolationError,
    VersionResolutionError,
)
from northstar.core.panel import (
    DailyRow,
    DailyWindow,
    IntradayPanel,
    PanelBlockDense,
    PanelBlockIndexed,
    PanelSeriesIndexed,
)
from northstar.core.tick import TickBlock
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe

__all__ = [
    "Calendar",
    "DailyRow",
    "DailyWindow",
    "DataContractError",
    "DatasetKey",
    "EntityType",
    "Frequency",
    "InsufficientLookbackError",
    "IntradayPanel",
    "NorthstarError",
    "PanelBlockDense",
    "PanelBlockIndexed",
    "PanelSeriesIndexed",
    "SchemaViolationError",
    "Session",
    "SessionDef",
    "ShapeViolationError",
    "TickBlock",
    "TimeAxis",
    "Universe",
    "VersionResolutionError",
]
