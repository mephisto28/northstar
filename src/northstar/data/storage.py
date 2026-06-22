"""Storage artifact interfaces — implementations live in adapters.

The inner core names logical data artifacts and records lineage; adapters
decide whether an artifact is a local parquet file, a ClickHouse partition, a
MySQL table range, or another backend. Local file paths are optional metadata,
not part of the core storage contract.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol

from northstar.core.domain import DatasetKey


@dataclass(frozen=True, slots=True)
class StorageArtifact:
    """A materialized logical artifact."""

    uri: str
    local_path: Path | None = None
    metadata: Mapping[str, str] = field(default_factory=dict)


class DataArtifactResolver(Protocol):
    """Resolve a logical dataset/date/version to a materialized artifact."""

    def artifact_for(
        self,
        key: DatasetKey,
        d: date,
        *,
        version: str | None = None,
    ) -> StorageArtifact | None: ...


class StoragePaths(DataArtifactResolver, Protocol):
    """Compatibility interface for the current local parquet adapter.

    New core code should prefer ``DataArtifactResolver``. These path methods
    remain adapter-facing until file-only CLI utilities have backend-neutral
    sinks/loaders.
    """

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
