"""Read-side helpers over the events.parquet store."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


@dataclass(frozen=True, slots=True)
class RegistryQuery:
    """Pyarrow-backed query layer over the per-run event parquet files."""

    events_dir: Path

    def _load(self) -> pa.Table | None:
        files = sorted(self.events_dir.glob("*.parquet"))
        if not files:
            return None
        tables = [pq.read_table(f) for f in files]
        return pa.concat_tables(tables)

    def all_events(self) -> pa.Table:
        t = self._load()
        if t is None:
            return pa.table([])
        return t

    def events_for(
        self,
        *,
        kind: str | None = None,
        name: str | None = None,
        version: str | None = None,
        event_types: Iterable[str] | None = None,
    ) -> pa.Table:
        t = self._load()
        if t is None:
            return pa.table([])
        mask = pa.array([True] * t.num_rows)
        if kind is not None:
            mask = pa.compute.and_(mask, pa.compute.equal(t["kind"], kind))
        if name is not None:
            mask = pa.compute.and_(mask, pa.compute.equal(t["name"], name))
        if version is not None:
            mask = pa.compute.and_(mask, pa.compute.equal(t["version"], version))
        if event_types is not None:
            wanted = list(event_types)
            mask = pa.compute.and_(mask, pa.compute.is_in(t["event_type"], pa.array(wanted)))
        return t.filter(mask)

    def latest_content_hash(self, *, kind: str, name: str, version: str) -> str | None:
        t = self.events_for(kind=kind, name=name, version=version, event_types=("run_ok",))
        if t.num_rows == 0:
            return None
        hashes = t["content_hash"].to_pylist()
        return hashes[-1]
