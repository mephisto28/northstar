"""Domain errors. Common base + typed subclasses.

All runner / loader / context errors derive from ``NorthstarError`` so callers
can install a single handler and still discriminate by type.
"""

from __future__ import annotations


class NorthstarError(Exception):
    """Base class for all northstar typed errors."""


class DataContractError(NorthstarError):
    """Dataset / schema / dtype contract was violated by data."""


class SchemaViolationError(NorthstarError):
    """Schema registry rejected a definition (duplicate, conflict, dtype)."""


class ShapeViolationError(NorthstarError):
    """Computation output shape did not match declared shape."""


class InsufficientLookbackError(NorthstarError):
    """Lookback window cannot be satisfied by available derived/factor data."""


class VersionResolutionError(NorthstarError):
    """Version constraint could not be resolved at registration or run time."""


class EmptyUniverseError(NorthstarError):
    """Universe intersection collapsed to zero instruments."""
