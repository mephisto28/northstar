"""Intraday derived runner: drive one ``IntradayDerivedManifest`` over dates.

Mirrors ``DerivedRunner`` but for tick -> bar jobs: inputs come from a
``TickLoader`` (returning ``TickBlock``), the target bar ``TimeAxis`` is built
from the calendar grid, and output is a ``(F, N, T)`` ``PanelBlockDense`` written
through an ``IntradaySink``. Pure inner-core: Protocols + numpy only.
"""

from __future__ import annotations

import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import DataContractError, NorthstarError
from northstar.core.panel import PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.data.storage import DataArtifactResolver, StoragePaths
from northstar.data.tick_loader import TickLoader, TickRequest
from northstar.data.write_meta import FileHasher, WriteMeta
from northstar.derived.sink import IntradaySink
from northstar.observability.logging import bind_run_logger
from northstar.registry.manifest import IntradayDerivedManifest
from northstar.registry.writer import RegistryWriter


@dataclass(frozen=True, slots=True)
class IntradayStepResult:
    date: date
    status: str  # "ok" | "failed" | "skipped"
    output_path: str = ""
    input_hashes: tuple[str, ...] = ()
    content_hash: str = ""
    duration_ms: int = 0
    error: str | None = None


class IntradayDerivedRunner:
    def __init__(
        self,
        *,
        tick_loader: TickLoader,
        sink: IntradaySink,
        calendar: Calendar,
        registry: RegistryWriter,
        artifacts: DataArtifactResolver | StoragePaths | None = None,
        file_hasher: FileHasher | None = None,
        run_id: str | None = None,
    ) -> None:
        self.tick_loader = tick_loader
        self.sink = sink
        self.calendar = calendar
        self.registry = registry
        self.artifacts = artifacts
        self.file_hasher = file_hasher
        self.run_id = run_id or uuid.uuid4().hex

    def run(
        self,
        manifest: IntradayDerivedManifest,
        *,
        start: date,
        end: date,
        force: bool = False,
    ) -> tuple[IntradayStepResult, ...]:
        if manifest.compute is None:
            raise NorthstarError(f"intraday_derived {manifest.name}: compute callable missing")
        self.registry.register(manifest)
        dates = self.calendar.sessions_between(start, end)
        results: list[IntradayStepResult] = []
        for d in dates:
            result = self._run_one(manifest, d, force=force)
            results.append(result)
            self._record(manifest, result)
        return tuple(results)

    # ---- per-date -----------------------------------------------------------

    def _run_one(
        self,
        manifest: IntradayDerivedManifest,
        d: date,
        *,
        force: bool,
    ) -> IntradayStepResult:
        log = bind_run_logger(
            component="intraday_derived.runner",
            event="intraday_step_start",
            run_id=self.run_id,
            manifest_kind="intraday_derived",
            manifest_name=manifest.name,
            manifest_version=manifest.version,
            date=d.isoformat(),
        )
        output_artifact = self._artifact_for(manifest.output_key, d)
        if (
            not force
            and output_artifact is not None
            and output_artifact.local_path is not None
            and output_artifact.local_path.exists()
        ):
            log.bind(event="intraday_step_skip").info("output exists, skipping")
            return IntradayStepResult(
                date=d,
                status="skipped",
                output_path=output_artifact.uri,
                content_hash=manifest.content_hash,
            )

        t0 = time.monotonic()
        try:
            axis = self._bar_axis(manifest, d)
            bindings, input_hashes = self._load_inputs(manifest, d)
            panel = manifest.compute(  # type: ignore[misc]
                **bindings,
                axis=axis,
                date=d,
            )
            panel = self._validate_panel(panel, manifest, axis)
            meta = self._build_meta(manifest, input_hashes)
            output_uri = self.sink.write_intraday(
                panel,
                key=manifest.output_key,
                date=d,
                meta=meta,
            )
        except NorthstarError as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.bind(event="intraday_step_failed").error(f"failed: {exc}")
            return IntradayStepResult(date=d, status="failed", duration_ms=duration_ms, error=str(exc))
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.bind(event="intraday_step_failed").error(
                "unexpected\n" + traceback.format_exc(limit=4)
            )
            return IntradayStepResult(
                date=d,
                status="failed",
                duration_ms=duration_ms,
                error=f"{type(exc).__name__}: {exc}",
            )

        duration_ms = int((time.monotonic() - t0) * 1000)
        log.bind(event="intraday_step_ok", duration_ms=duration_ms).info("ok")
        return IntradayStepResult(
            date=d,
            status="ok",
            output_path=output_uri,
            input_hashes=tuple(input_hashes),
            content_hash=manifest.content_hash,
            duration_ms=duration_ms,
        )

    # ---- helpers ------------------------------------------------------------

    def _bar_axis(self, manifest: IntradayDerivedManifest, d: date) -> TimeAxis:
        freq = Frequency.from_value(manifest.out_frequency)
        grid = self.calendar.intraday_grid(d, freq)
        return TimeAxis(
            tz=self.calendar.tz,
            session=self.calendar.session_def,
            freq=freq,
            timestamps=grid,
        )

    def _load_inputs(
        self, manifest: IntradayDerivedManifest, d: date
    ) -> tuple[dict[str, Any], list[str]]:
        bindings: dict[str, Any] = {}
        input_hashes: list[str] = []
        for dep in manifest.deps:
            key = DatasetKey(dep.key)
            req = TickRequest(key=key.namespace_key, date=d)
            block = self.tick_loader.load_tick(req)
            bindings[dep.binding or key.dataset] = block
            artifact = self._artifact_for(key, d)
            if (
                self.file_hasher is not None
                and artifact is not None
                and artifact.local_path is not None
                and artifact.local_path.exists()
            ):
                input_hashes.append(self.file_hasher.hash_file(artifact.local_path))
        return bindings, input_hashes

    def _validate_panel(
        self,
        panel: Any,
        manifest: IntradayDerivedManifest,
        axis: TimeAxis,
    ) -> PanelBlockDense:
        if not isinstance(panel, PanelBlockDense):
            raise DataContractError(
                f"intraday_derived {manifest.name}: compute must return PanelBlockDense, "
                f"got {type(panel).__name__}"
            )
        if tuple(panel.fields) != tuple(manifest.fields):
            raise DataContractError(
                f"intraday_derived {manifest.name}: panel fields {panel.fields} "
                f"!= manifest fields {manifest.fields}"
            )
        if panel.axis.size != axis.size:
            raise DataContractError(
                f"intraday_derived {manifest.name}: panel has {panel.axis.size} bars, "
                f"axis has {axis.size}"
            )
        return panel

    def _artifact_for(self, key: DatasetKey, d: date) -> Any:
        if self.artifacts is None:
            return None
        return self.artifacts.artifact_for(key, d)

    def _build_meta(self, manifest: IntradayDerivedManifest, input_hashes: list[str]) -> WriteMeta:
        return WriteMeta(
            content_hash=manifest.content_hash,
            input_hashes=tuple(input_hashes),
            code_version=manifest.version,
            runner_id=self.run_id,
            generated_at=datetime.now(tz=UTC),
        )

    def _record(self, manifest: IntradayDerivedManifest, result: IntradayStepResult) -> None:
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
