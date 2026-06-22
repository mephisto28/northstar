"""Shared write metadata + factor-row sink Protocol.

Keeps the inner-core runners ignorant of pyarrow / parquet — they ship
``DailyRow``-equivalent objects and rely on the adapter to materialise them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

import numpy as np

from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe


@dataclass(frozen=True, slots=True)
class WriteMeta:
    """Reproducibility metadata attached to every written file."""

    content_hash: str
    input_hashes: tuple[str, ...]
    code_version: str
    runner_id: str
    generated_at: datetime

    def to_dict(self) -> dict[str, str]:
        import json

        return {
            "content_hash": self.content_hash,
            "input_hashes": json.dumps(list(self.input_hashes)),
            "code_version": self.code_version,
            "runner_id": self.runner_id,
            "generated_at": self.generated_at.isoformat(),
        }


class FactorSink(Protocol):
    """Write factor outputs as ``(T, N)`` arrays for a given date."""

    def write_factor(
        self,
        *,
        name: str,
        version: str,
        date: date,
        axis: TimeAxis,
        universe: Universe,
        values: np.ndarray,
        meta: WriteMeta,
        shadow: bool,
    ) -> str: ...


class FileHasher(Protocol):
    """Stable content hash of a local file path (sha256 by default)."""

    def hash_file(self, path: Path) -> str: ...
