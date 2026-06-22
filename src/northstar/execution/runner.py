"""``BatchRunner`` — drive a factor or derived job through dates.

Inner-core pure: no adapter imports. Data loading, artifact lookup, and factor
write all go through Protocols injected by the caller.
"""

from __future__ import annotations

import hashlib
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import numpy as np

from northstar.context.builder import ContextBuilder
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey
from northstar.core.errors import InsufficientLookbackError, NorthstarError, ShapeViolationError
from northstar.core.universe import Universe
from northstar.data.loader import DataLoader
from northstar.data.storage import DataArtifactResolver, StoragePaths
from northstar.data.write_meta import FactorSink, FileHasher, WriteMeta
from northstar.derived.runner import DerivedRunner, DerivedStepResult
from northstar.derived.sink import DerivedSink
from northstar.execution.clock import HistoricalClock
from northstar.observability.logging import bind_run_logger
from northstar.registry.manifest import DerivedManifest, FactorManifest
from northstar.registry.writer import RegistryWriter


@dataclass(frozen=True, slots=True)
class FactorStepResult:
    date: date
    status: str
    output_path: str = ""
    input_hashes: tuple[str, ...] = ()
    content_hash: str = ""
    duration_ms: int = 0
    error: str | None = None
    values_hash: str = ""


class BatchRunner:
    """Serial-mode batch runner."""

    def __init__(
        self,
        *,
        loader: DataLoader,
        context_builder: ContextBuilder,
        calendar: Calendar,
        registry: RegistryWriter,
        factor_sink: FactorSink,
        artifacts: DataArtifactResolver | None = None,
        paths: StoragePaths | None = None,
        sink: DerivedSink | None = None,
        file_hasher: FileHasher | None = None,
        run_id: str | None = None,
        shadow: bool = True,
    ) -> None:
        self.loader = loader
        self.context_builder = context_builder
        self.calendar = calendar
        self.registry = registry
        self.artifacts = artifacts or paths
        self.factor_sink = factor_sink
        self.sink = sink
        self.file_hasher = file_hasher
        self.run_id = run_id or uuid.uuid4().hex
        self.shadow = shadow

    # ---- factor -------------------------------------------------------------

    def run_factor(
        self,
        factor: FactorManifest,
        *,
        start: date,
        end: date,
        universe: Universe,
    ) -> tuple[FactorStepResult, ...]:
        if factor.compute is None:
            raise NorthstarError(f"factor {factor.name}: compute callable missing")
        self.registry.register(factor)
        clock = HistoricalClock(calendar=self.calendar, start=start, end=end)
        out: list[FactorStepResult] = []
        for at in clock.steps():
            d = at.date()
            out.append(self._run_factor_day(factor, d, universe))
        return tuple(out)

    def _run_factor_day(
        self,
        factor: FactorManifest,
        d: date,
        universe: Universe,
    ) -> FactorStepResult:
        log = bind_run_logger(
            component="factor.runner",
            event="factor_step_start",
            run_id=self.run_id,
            manifest_kind="factor",
            manifest_name=factor.name,
            manifest_version=factor.version,
            date=d.isoformat(),
        )
        t0 = time.monotonic()
        try:
            plan = self.context_builder.plan(factor, date=d, universe=universe)
            ctx = self.context_builder.build(plan)
            values = factor.compute(
                **{b.name: ctx.bind(b.name) for b in plan.bindings},
                axis=ctx.axis,
                universe=ctx.universe,
            )
            arr = np.ascontiguousarray(np.asarray(values, dtype=np.float64))
            expected_shape = (ctx.axis.size, len(ctx.universe))
            if plan.factor.output_shape == "(T, N)":
                if arr.shape != expected_shape:
                    raise ShapeViolationError(
                        f"factor {factor.name}: expected shape {expected_shape}, got {arr.shape}"
                    )
            input_hashes = self._collect_input_hashes(plan)
            meta = WriteMeta(
                content_hash=factor.content_hash,
                input_hashes=input_hashes,
                code_version=factor.version,
                runner_id=self.run_id,
                generated_at=datetime.now(tz=UTC),
            )
            output_uri = self.factor_sink.write_factor(
                name=factor.name,
                version=factor.version,
                date=d,
                axis=ctx.axis,
                universe=ctx.universe,
                values=arr,
                meta=meta,
                shadow=self.shadow,
            )
        except InsufficientLookbackError as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.bind(event="skipped_insufficient_lookback").warning(str(exc))
            self.registry.record_run(
                factor,
                date=d,
                status="shadow",
                output_path="",
                input_hashes=(),
                duration_ms=duration_ms,
                event_type="skipped_insufficient_lookback",
                metadata={"reason": str(exc)},
            )
            return FactorStepResult(date=d, status="skipped", duration_ms=duration_ms, error=str(exc))
        except NorthstarError as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.bind(event="factor_step_failed").error(str(exc))
            self.registry.record_run(
                factor,
                date=d,
                status="quarantine",
                output_path="",
                input_hashes=(),
                duration_ms=duration_ms,
                error=exc,
            )
            return FactorStepResult(date=d, status="failed", duration_ms=duration_ms, error=str(exc))
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            log.bind(event="factor_step_failed").error(
                "unexpected\n" + traceback.format_exc(limit=4)
            )
            self.registry.record_run(
                factor,
                date=d,
                status="quarantine",
                output_path="",
                input_hashes=(),
                duration_ms=duration_ms,
                error=exc,
            )
            return FactorStepResult(
                date=d,
                status="failed",
                duration_ms=duration_ms,
                error=f"{type(exc).__name__}: {exc}",
            )

        duration_ms = int((time.monotonic() - t0) * 1000)
        values_hash = _values_hash(arr)
        log.bind(event="factor_step_ok", duration_ms=duration_ms).info("ok")
        self.registry.record_run(
            factor,
            date=d,
            status="shadow",
            output_path=output_uri,
            input_hashes=input_hashes,
            duration_ms=duration_ms,
            metadata={"values_hash": values_hash, "shape": list(arr.shape)},
        )
        return FactorStepResult(
            date=d,
            status="ok",
            output_path=output_uri,
            input_hashes=input_hashes,
            content_hash=factor.content_hash,
            duration_ms=duration_ms,
            values_hash=values_hash,
        )

    # ---- derived ------------------------------------------------------------

    def run_derived(
        self,
        derived: DerivedManifest,
        *,
        start: date,
        end: date,
        sink: DerivedSink | None = None,
        universe: Universe | None = None,
        force: bool = False,
    ) -> tuple[DerivedStepResult, ...]:
        if universe is None:
            raise NorthstarError("run_derived requires a universe")
        active_sink = sink or self.sink
        if active_sink is None:
            raise NorthstarError("run_derived requires a sink")
        runner = DerivedRunner(
            loader=self.loader,
            sink=active_sink,
            calendar=self.calendar,
            universe=universe,
            registry=self.registry,
            artifacts=self.artifacts,
            file_hasher=self.file_hasher,
            run_id=self.run_id,
        )
        return runner.run(derived, start=start, end=end, force=force)

    # ---- helpers ------------------------------------------------------------

    def _collect_input_hashes(self, plan: Any) -> tuple[str, ...]:
        if self.file_hasher is None:
            return ()
        hashes: list[str] = []
        for req in plan.intraday_requests:
            artifact = self._artifact_for(req.key, plan.date)
            if (
                artifact is not None
                and artifact.local_path is not None
                and artifact.local_path.exists()
            ):
                hashes.append(self.file_hasher.hash_file(artifact.local_path))
        for spec in plan.daily_requests:
            for d in self.calendar.sessions_between(spec.start_date, spec.end_date):
                artifact = self._artifact_for(
                    spec.key,
                    d,
                    version=plan.factor.version,
                )
                if (
                    artifact is not None
                    and artifact.local_path is not None
                    and artifact.local_path.exists()
                ):
                    hashes.append(self.file_hasher.hash_file(artifact.local_path))
        return tuple(hashes)

    def _artifact_for(self, key: DatasetKey, d: date, *, version: str | None = None):
        if self.artifacts is None:
            return None
        return self.artifacts.artifact_for(key, d, version=version)


def _values_hash(arr: np.ndarray) -> str:
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(arr).tobytes())
    h.update(str(arr.shape).encode("utf-8"))
    return h.hexdigest()
