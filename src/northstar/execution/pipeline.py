"""Pipeline / Node Protocols and ``StepResult``."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class PipelineRecord:
    key: date | datetime
    payloads: Mapping[str, Any] = field(default_factory=dict)
    meta: Mapping[str, Any] = field(default_factory=dict)

    def with_payload(self, name: str, value: Any) -> PipelineRecord:
        payloads = dict(self.payloads)
        payloads[name] = value
        return PipelineRecord(key=self.key, payloads=payloads, meta=self.meta)


@dataclass(frozen=True, slots=True)
class StepResult:
    record: PipelineRecord
    node_name: str
    status: str  # "ok" | "failed"
    duration_ms: int
    error: str | None = None


class SourceNode(Protocol):
    name: str

    def iter_records(self) -> Iterator[PipelineRecord]: ...


class ExecutionNode(Protocol):
    name: str

    def execute(self, record: PipelineRecord) -> PipelineRecord: ...


class Pipeline:
    def __init__(self, *, source: SourceNode, nodes: Sequence[ExecutionNode]) -> None:
        self.source = source
        self.nodes = tuple(nodes)

    def run(self, *, limit: int | None = None, fail_fast: bool = True) -> tuple[StepResult, ...]:
        import time

        results: list[StepResult] = []
        for i, rec in enumerate(self.source.iter_records()):
            if limit is not None and i >= limit:
                break
            current = rec
            for node in self.nodes:
                t0 = time.monotonic()
                try:
                    current = node.execute(current)
                    dur = int((time.monotonic() - t0) * 1000)
                    results.append(StepResult(record=current, node_name=node.name, status="ok", duration_ms=dur))
                except Exception as exc:
                    dur = int((time.monotonic() - t0) * 1000)
                    results.append(
                        StepResult(
                            record=current,
                            node_name=node.name,
                            status="failed",
                            duration_ms=dur,
                            error=f"{type(exc).__name__}: {exc}",
                        )
                    )
                    if fail_fast:
                        return tuple(results)
                    break
        return tuple(results)
