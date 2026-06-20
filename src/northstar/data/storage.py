"""Storage path interface — implementations live in adapters.

Inner core defines the *shape* of an on-disk layout; adapters implement it.
This keeps ``src/northstar`` free of any path/IO concerns.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Protocol

from northstar.core.domain import DatasetKey


class StoragePaths(Protocol):
    """Resolve disk paths for every dataset family."""

    @property
    def root(self) -> Path: ...

    def raw_tick(self, key: DatasetKey, d: date) -> Path: ...

    def raw_intraday(self, key: DatasetKey, d: date) -> Path: ...

    def raw_daily(self, key: DatasetKey, d: date) -> Path: ...

    def derived_dir(self, key: DatasetKey, version: str) -> Path: ...

    def derived_file(self, key: DatasetKey, version: str, d: date) -> Path: ...

    def factor_dir(self, name: str, version: str, *, shadow: bool) -> Path: ...

    def factor_file(self, name: str, version: str, d: date, *, shadow: bool) -> Path: ...

    def evaluation_file(self, factor_name: str, report_type: str, d: date) -> Path: ...

    def registry_dir(self) -> Path: ...

    def registry_events_root(self) -> Path: ...
