"""Tests for storage artifact resolution."""

from __future__ import annotations

from datetime import date

import numpy as np

from adapters.storage.pathing import DataRoot
from northstar.core.domain import DatasetKey
from northstar.core.panel import DailyRow
from northstar.derived.sink import InMemoryDerivedSink


def test_file_data_root_resolves_artifact_uri(tmp_path) -> None:
    root = DataRoot(tmp_path.resolve())
    artifact = root.artifact_for(DatasetKey("stock.1m.quotation"), date(2024, 1, 2))

    assert artifact is not None
    assert artifact.uri.startswith("file://")
    assert artifact.local_path == root.raw_intraday(
        DatasetKey("stock.1m.quotation"),
        date(2024, 1, 2),
    )


def test_in_memory_derived_sink_returns_artifact_uri() -> None:
    sink = InMemoryDerivedSink()
    uri = sink.write(
        DailyRow(
            date=date(2024, 1, 2),
            fields=("x",),
            instruments=("000001.SZ",),
            values=np.array([[1.0]], dtype=np.float64),
        ),
        namespace=DatasetKey("stock.1d.demo"),
        version="1.0",
    )

    assert uri == "memory://derived/stock.1d.demo/v1.0/2024-01-02"
