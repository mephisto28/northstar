"""Append-only registry event writer."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

import pyarrow as pa
import pyarrow.parquet as pq

from northstar.registry.manifest import ComputationManifest

_EVENT_SCHEMA = pa.schema(
    [
        pa.field("event_id", pa.string()),
        pa.field("event_type", pa.string()),
        pa.field("timestamp", pa.timestamp("ns", tz="UTC")),
        pa.field("kind", pa.string()),
        pa.field("name", pa.string()),
        pa.field("version", pa.string()),
        pa.field("content_hash", pa.string()),
        pa.field("date", pa.string()),
        pa.field("input_hashes", pa.string()),
        pa.field("output_path", pa.string()),
        pa.field("duration_ms", pa.int64()),
        pa.field("status", pa.string()),
        pa.field("metadata", pa.string()),
    ]
)


@dataclass(frozen=True, slots=True)
class EventRecord:
    event_id: str
    event_type: str
    timestamp: datetime
    kind: str
    name: str
    version: str
    content_hash: str
    date: str = ""
    input_hashes: tuple[str, ...] = ()
    output_path: str = ""
    duration_ms: int = 0
    status: str = "shadow"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["input_hashes"] = json.dumps(list(self.input_hashes))
        d["metadata"] = json.dumps(dict(self.metadata))
        return d


class RegistryWriter(Protocol):
    def register(self, manifest: ComputationManifest) -> None: ...

    def record_run(
        self,
        manifest: ComputationManifest,
        *,
        date: date,
        status: str,
        output_path: str,
        input_hashes: tuple[str, ...],
        duration_ms: int,
        error: BaseException | None = None,
        event_type: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> EventRecord: ...


class ParquetRegistryWriter:
    """Append-only writer backed by per-run parquet files in ``99_Registry/events/``."""

    def __init__(self, *, events_dir: Path, run_id: str | None = None) -> None:
        self._events_dir = events_dir
        self._events_dir.mkdir(parents=True, exist_ok=True)
        self._run_id = run_id or uuid.uuid4().hex
        self._buffer: list[EventRecord] = []
        # Each writer instance writes to a single file; flush appends a new row.

    @property
    def run_id(self) -> str:
        return self._run_id

    def register(self, manifest: ComputationManifest) -> None:
        ev = EventRecord(
            event_id=uuid.uuid4().hex,
            event_type="registered",
            timestamp=datetime.now(tz=UTC),
            kind=manifest.kind,
            name=manifest.name,
            version=manifest.version,
            content_hash=manifest.content_hash,
            status="shadow",
            metadata={"author": manifest.author, "notes": manifest.notes},
        )
        self._append(ev)

    def record_run(
        self,
        manifest: ComputationManifest,
        *,
        date: date,
        status: str,
        output_path: str,
        input_hashes: tuple[str, ...],
        duration_ms: int,
        error: BaseException | None = None,
        event_type: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> EventRecord:
        if event_type is None:
            event_type = "run_failed" if error else "run_ok"
        meta = dict(metadata or {})
        if error is not None:
            meta.setdefault("error_type", type(error).__name__)
            meta.setdefault("error_message", str(error))
        ev = EventRecord(
            event_id=uuid.uuid4().hex,
            event_type=event_type,
            timestamp=datetime.now(tz=UTC),
            kind=manifest.kind,
            name=manifest.name,
            version=manifest.version,
            content_hash=manifest.content_hash,
            date=date.isoformat(),
            input_hashes=tuple(input_hashes),
            output_path=output_path,
            duration_ms=duration_ms,
            status=status,
            metadata=meta,
        )
        self._append(ev)
        return ev

    def flush(self) -> Path | None:
        """Persist buffered events as a single parquet file. Returns path or None."""
        if not self._buffer:
            return None
        out = self._events_dir / f"{self._run_id}.parquet"
        rows = [e.to_dict() for e in self._buffer]
        table = pa.Table.from_pylist(rows, schema=_EVENT_SCHEMA)
        tmp = out.with_suffix(out.suffix + ".tmp")
        pq.write_table(table, tmp, compression="zstd")
        os.replace(tmp, out)
        self._buffer.clear()
        return out

    def __enter__(self) -> ParquetRegistryWriter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.flush()

    def _append(self, event: EventRecord) -> None:
        self._buffer.append(event)
