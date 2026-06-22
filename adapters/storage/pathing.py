"""Concrete local-file artifact resolver for the parquet adapter.

Single source of truth for paths used by current parquet adapter and apps. The
inner core consumes this through ``DataArtifactResolver`` when it only needs a
stable artifact URI or optional local path for hashing.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from northstar.core.domain import DatasetKey
from northstar.data.storage import StorageArtifact, StoragePaths

DEFAULT_DATA_ROOT = "/mnt/nvme03/northstar"


@dataclass(frozen=True, slots=True)
class DataRoot(StoragePaths):
    root: Path

    @classmethod
    def from_env(cls, override: str | os.PathLike[str] | None = None) -> DataRoot:
        if override is not None:
            return cls(Path(override).resolve())
        env = os.environ.get("NORTHSTAR_DATA_ROOT")
        return cls(Path(env or DEFAULT_DATA_ROOT).resolve())

    # ---- raw -----------------------------------------------------------------

    def raw_tick(self, key: DatasetKey, d: date) -> Path:
        ds = key.dataset
        return self.root / "01_Raw" / "02_Tick" / ds / f"{d.isoformat()}.parquet"

    def raw_intraday(self, key: DatasetKey, d: date) -> Path:
        freq = key.frequency.value
        ds = key.dataset
        return (
            self.root
            / "01_Raw"
            / "03_Intraday"
            / freq
            / ds
            / f"{d.isoformat()}.parquet"
        )

    def raw_daily(self, key: DatasetKey, d: date) -> Path:
        ds = key.dataset
        return self.root / "01_Raw" / "01_Daily" / ds / f"{d.isoformat()}.parquet"

    # ---- artifact interface -------------------------------------------------

    def artifact_for(
        self,
        key: DatasetKey,
        d: date,
        *,
        version: str | None = None,
    ) -> StorageArtifact | None:
        if version is not None:
            path = self.derived_file(key.namespace_key, version, d)
        elif key.frequency.is_tick:
            path = self.raw_tick(key, d)
        elif key.frequency.is_intraday:
            path = self.raw_intraday(key, d)
        else:
            path = self.raw_daily(key, d)
        return StorageArtifact(uri=path.as_uri(), local_path=path)

    # ---- derived -------------------------------------------------------------

    def derived_dir(self, key: DatasetKey, version: str) -> Path:
        return self.root / "02_Derived" / key.path_segment / f"v{version}"

    def derived_file(self, key: DatasetKey, version: str, d: date) -> Path:
        return self.derived_dir(key, version) / f"{d.isoformat()}.parquet"

    # ---- factors -------------------------------------------------------------

    def factor_dir(self, name: str, version: str, *, shadow: bool) -> Path:
        if shadow:
            return self.root / "03_Factors" / "01_Shadow" / name / f"v{version}"
        return self.root / "03_Factors" / "02_Production" / name / f"v{version}"

    def factor_file(self, name: str, version: str, d: date, *, shadow: bool) -> Path:
        return self.factor_dir(name, version, shadow=shadow) / f"{d.isoformat()}.parquet"

    # ---- evaluation ----------------------------------------------------------

    def evaluation_file(self, factor_name: str, report_type: str, d: date) -> Path:
        return (
            self.root
            / "04_Evaluation"
            / factor_name
            / report_type
            / f"{d.isoformat()}.parquet"
        )

    # ---- registry ------------------------------------------------------------

    def registry_dir(self) -> Path:
        return self.root / "99_Registry"

    def registry_events_root(self) -> Path:
        return self.registry_dir() / "events"


def resolve_data_root(override: str | os.PathLike[str] | None = None) -> DataRoot:
    return DataRoot.from_env(override)
