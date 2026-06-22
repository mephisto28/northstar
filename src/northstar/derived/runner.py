"""Derived runner: orchestrate one ``DerivedManifest`` across a date range.

Pure inner-core: only Protocols + numpy. ``FileHasher`` is injected so
file-backed adapters can stamp ``input_hashes`` without making the runner
understand any concrete storage layout.
"""

from __future__ import annotations

import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import numpy as np

from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import DataContractError, NorthstarError
from northstar.core.panel import DailyRow
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.data.loader import DataLoader
from northstar.data.request import DataRequest
from northstar.data.storage import DataArtifactResolver, StoragePaths
from northstar.data.write_meta import FileHasher, WriteMeta
from northstar.derived.sink import DerivedSink
from northstar.observability.logging import bind_run_logger
from northstar.registry.manifest import DerivedManifest
from northstar.registry.writer import RegistryWriter


@dataclass(frozen=True, slots=True)
class DerivedStepResult:
    date: date
    status: str  # "ok" | "failed" | "skipped"
    output_path: str = ""
    input_hashes: tuple[str, ...] = ()
    content_hash: str = ""
    duration_ms: int = 0
    error: str | None = None


class DerivedRunner:
    def __init__(
        self,
        *,
        loader: DataLoader,
        sink: DerivedSink,
        calendar: Calendar,
        universe: Universe,
        registry: RegistryWriter,
        artifacts: DataArtifactResolver | None = None,
        paths: StoragePaths | None = None,
        file_hasher: FileHasher | None = None,
        run_id: str | None = None,
    ) -> None:
        self.loader = loader
        self.sink = sink
        self.calendar = calendar
        self.universe = universe
        self.registry = registry
        self.artifacts = artifacts or paths
        self.file_hasher = file_hasher
        self.run_id = run_id or uuid.uuid4().hex

    def run(
        self,
        manifest: DerivedManifest,
        *,
        start: date,
        end: date,
        force: bool = False,
    ) -> tuple[DerivedStepResult, ...]:
        if manifest.compute is None:
            raise NorthstarError(f"derived {manifest.name}: compute callable missing")
        self.registry.register(manifest)
        dates = self.calendar.sessions_between(start, end)
        results: list[DerivedStepResult] = []
        for d in dates:
            result = self._run_one(manifest, d, force=force)
            results.append(result)
            self._record(manifest, result)
        return tuple(results)

    # ---- per-date -----------------------------------------------------------

    def _run_one(
        self,
        manifest: DerivedManifest,
        d: date,
        *,
        force: bool,
    ) -> DerivedStepResult:
        log = bind_run_logger(
            component="derived.runner",
            event="derived_step_start",
            run_id=self.run_id,
            manifest_kind="derived",
            manifest_name=manifest.name,
            manifest_version=manifest.version,
            date=d.isoformat(),
        )
        output_artifact = self._artifact_for(
            manifest.output_key,
            d,
            version=manifest.version,
        )
        if (
            output_artifact is not None
            and output_artifact.local_path is not None
            and output_artifact.local_path.exists()
            and not force
        ):
            log.bind(event="derived_step_skip").info("output exists, skipping")
            return DerivedStepResult(
                date=d,
                status="skipped",
                output_path=output_artifact.uri,
                content_hash=manifest.content_hash,
            )

        t0 = time.monotonic()
        try:
            payload = self._load_inputs(manifest, d)
            row = manifest.compute(  # type: ignore[misc]
                **payload["bindings"],
                axis=payload["axis"],
                universe=payload["universe"],
                date=d,
            )
            row = self._normalize_row(row, manifest, d, payload["universe"])
            meta = self._build_meta(manifest, payload["input_hashes"])
            output_uri = self.sink.write(
                row,
                namespace=manifest.output_key,
                version=manifest.version,
                meta=meta,
            )
        except NorthstarError as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.bind(event="derived_step_failed").error(f"failed: {exc}")
            return DerivedStepResult(
                date=d,
                status="failed",
                duration_ms=duration_ms,
                error=str(exc),
            )
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.bind(event="derived_step_failed").error(
                "unexpected\n" + traceback.format_exc(limit=4)
            )
            return DerivedStepResult(
                date=d,
                status="failed",
                duration_ms=duration_ms,
                error=f"{type(exc).__name__}: {exc}",
            )

        duration_ms = int((time.monotonic() - t0) * 1000)
        log.bind(event="derived_step_ok", duration_ms=duration_ms).info("ok")
        return DerivedStepResult(
            date=d,
            status="ok",
            output_path=output_uri,
            input_hashes=tuple(payload["input_hashes"]),
            content_hash=manifest.content_hash,
            duration_ms=duration_ms,
        )

    # ---- helpers ------------------------------------------------------------

    def _load_inputs(self, manifest: DerivedManifest, d: date) -> dict[str, Any]:
        bindings: dict[str, Any] = {}
        input_hashes: list[str] = []
        for dep in manifest.deps:
            key = DatasetKey(dep.key)
            req = DataRequest(
                key=key,
                fields=None,
                date=d,
                instruments=self.universe.instruments,
            )
            panel = self.loader.load(req)
            bindings[dep.binding or key.dataset] = panel
            artifact = self._artifact_for(key, d)
            if (
                self.file_hasher is not None
                and artifact is not None
                and artifact.local_path is not None
                and artifact.local_path.exists()
            ):
                input_hashes.append(self.file_hasher.hash_file(artifact.local_path))
        try:
            grid = self.calendar.intraday_grid(d, Frequency.M1)
            axis: TimeAxis | None = TimeAxis(
                tz=self.calendar.tz,
                session=self.calendar.session_def,
                freq=Frequency.M1,
                timestamps=grid,
            )
        except ValueError:
            axis = None
        return {
            "bindings": bindings,
            "axis": axis,
            "universe": self.universe,
            "input_hashes": input_hashes,
        }

    def _artifact_for(
        self,
        key: DatasetKey,
        d: date,
        *,
        version: str | None = None,
    ):
        if self.artifacts is None:
            return None
        return self.artifacts.artifact_for(key, d, version=version)

    def _normalize_row(
        self,
        row: Any,
        manifest: DerivedManifest,
        d: date,
        universe: Universe,
    ) -> DailyRow:
        if isinstance(row, DailyRow):
            return row
        arr = np.asarray(row, dtype=np.float64)
        if arr.shape != (len(manifest.fields), len(universe.instruments)):
            raise DataContractError(
                f"derived {manifest.name}: expected shape "
                f"({len(manifest.fields)},{len(universe.instruments)}), got {arr.shape}"
            )
        return DailyRow(
            date=d,
            fields=manifest.fields,
            instruments=universe.instruments,
            values=arr,
        )

    def _build_meta(self, manifest: DerivedManifest, input_hashes: list[str]) -> WriteMeta:
        return WriteMeta(
            content_hash=manifest.content_hash,
            input_hashes=tuple(input_hashes),
            code_version=manifest.version,
            runner_id=self.run_id,
            generated_at=datetime.now(tz=UTC),
        )

    def _record(self, manifest: DerivedManifest, result: DerivedStepResult) -> None:
        if result.status == "skipped":
            return
        if result.status == "ok":
            self.registry.record_run(
                manifest,
                date=result.date,
                status="shadow",
                output_path=result.output_path,
                input_hashes=result.input_hashes,
                duration_ms=result.duration_ms,
            )
        else:
            self.registry.record_run(
                manifest,
                date=result.date,
                status="quarantine",
                output_path=result.output_path,
                input_hashes=result.input_hashes,
                duration_ms=result.duration_ms,
                error=RuntimeError(result.error or "unknown"),
            )
