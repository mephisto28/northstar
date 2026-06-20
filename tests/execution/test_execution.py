"""Tests for execution pipeline + clock + source."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

import pytest

from northstar.core.calendar import Calendar
from northstar.execution.clock import HistoricalClock
from northstar.execution.pipeline import (
    ExecutionNode,
    Pipeline,
    PipelineRecord,
    SourceNode,
)


@dataclass(frozen=True)
class _Src:
    name: str = "src"

    def iter_records(self) -> Iterator[PipelineRecord]:
        for d in (date(2024, 1, 2), date(2024, 1, 3)):
            yield PipelineRecord(key=d, payloads={"x": d.day}, meta={})


class _AddOne:
    name = "add_one"

    def execute(self, record: PipelineRecord) -> PipelineRecord:
        v = record.payloads["x"]
        return record.with_payload("x", v + 1)


class _Fail:
    name = "fail"

    def execute(self, record: PipelineRecord) -> PipelineRecord:
        raise RuntimeError("boom")


class TestPipeline:
    def test_ok_path(self) -> None:
        p = Pipeline(source=_Src(), nodes=[_AddOne()])
        results = p.run()
        assert len(results) == 2
        assert all(r.status == "ok" for r in results)
        assert results[0].record.payloads["x"] == 3  # 2 + 1
        assert results[1].record.payloads["x"] == 4  # 3 + 1

    def test_fail_fast(self) -> None:
        p = Pipeline(source=_Src(), nodes=[_AddOne(), _Fail()])
        results = p.run()
        # First record's _AddOne ok, then _Fail trips fail_fast.
        statuses = [r.status for r in results]
        assert statuses == ["ok", "failed"]

    def test_keep_going(self) -> None:
        p = Pipeline(source=_Src(), nodes=[_AddOne(), _Fail()])
        results = p.run(fail_fast=False)
        # Each record runs _AddOne (ok) then _Fail (failed); we continue.
        statuses = [r.status for r in results]
        assert statuses == ["ok", "failed", "ok", "failed"]


class TestHistoricalClock:
    def test_iterates_trading_sessions(self) -> None:
        cal = Calendar.a_share()
        clock = HistoricalClock(calendar=cal, start=date(2024, 1, 2), end=date(2024, 1, 5))
        steps = [s.date() for s in clock.steps()]
        # 2024-01-02 (Tue) .. 2024-01-05 (Fri) → 4 sessions.
        assert steps == [date(2024, 1, d) for d in (2, 3, 4, 5)]
