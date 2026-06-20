"""Tests for registry: content hashing, manifest, append-only writer."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pyarrow.parquet as pq

from northstar.core.domain import DatasetKey
from northstar.registry.hashing import (
    compute_function_content_hash,
    file_content_hash,
    sha256_hex,
)
from northstar.registry.manifest import (
    ComputationManifest,
    DepRef,
    DerivedManifest,
    FieldRef,
)
from northstar.registry.query import RegistryQuery
from northstar.registry.writer import ParquetRegistryWriter


# ---- hashing --------------------------------------------------------------


class TestHashing:
    def test_sha256_stable(self) -> None:
        assert sha256_hex(b"hello") == sha256_hex(b"hello")

    def test_file_content_hash(self, tmp_path: Path) -> None:
        f = tmp_path / "x.bin"
        f.write_bytes(b"123")
        h1 = file_content_hash(f)
        h2 = file_content_hash(f)
        assert h1 == h2

    def test_function_hash_ignores_comments(self) -> None:
        def f_a():
            # Comment one
            return 1

        def f_b():
            # Comment two — totally different
            return 1

        h1 = compute_function_content_hash(f_a, version="1.0")
        h2 = compute_function_content_hash(f_b, version="1.0")
        assert h1 == h2

    def test_function_hash_depends_on_deps(self) -> None:
        def f():
            return 1

        h1 = compute_function_content_hash(f, version="1.0", dep_signatures=("a",))
        h2 = compute_function_content_hash(f, version="1.0", dep_signatures=("b",))
        assert h1 != h2

    def test_function_hash_depends_on_version(self) -> None:
        def f():
            return 1

        assert (
            compute_function_content_hash(f, version="1.0")
            != compute_function_content_hash(f, version="2.0")
        )


# ---- writer / query -------------------------------------------------------


class TestRegistryWriter:
    def _manifest(self) -> DerivedManifest:
        return DerivedManifest(
            kind="derived",
            name="stock.1d.x",
            version="1.0",
            content_hash="abc",
            deps=(),
            inputs_schema=(),
            outputs_schema=(FieldRef(key=DatasetKey("stock.1d.x"), field="a", dtype="float64"),),
            deterministic=True,
            fields=("a",),
        )

    def test_register_and_record_run(self, tmp_path: Path) -> None:
        events_dir = tmp_path / "events"
        writer = ParquetRegistryWriter(events_dir=events_dir, run_id="run1")
        m = self._manifest()
        writer.register(m)
        writer.record_run(
            m,
            date=date(2024, 1, 2),
            status="shadow",
            output_path="/tmp/x.parquet",
            input_hashes=("h1", "h2"),
            duration_ms=5,
        )
        path = writer.flush()
        assert path is not None
        assert path.exists()

        q = RegistryQuery(events_dir=events_dir)
        events = q.all_events()
        assert events.num_rows == 2
        types = events["event_type"].to_pylist()
        assert "registered" in types
        assert "run_ok" in types

    def test_append_only_through_separate_runs(self, tmp_path: Path) -> None:
        events_dir = tmp_path / "events"
        for run in ("r1", "r2"):
            w = ParquetRegistryWriter(events_dir=events_dir, run_id=run)
            w.register(self._manifest())
            w.flush()
        q = RegistryQuery(events_dir=events_dir)
        # Two files = two events; both should be visible.
        assert q.all_events().num_rows == 2

    def test_query_filters_by_event_type(self, tmp_path: Path) -> None:
        events_dir = tmp_path / "events"
        w = ParquetRegistryWriter(events_dir=events_dir, run_id="r")
        m = self._manifest()
        w.register(m)
        w.record_run(
            m,
            date=date(2024, 1, 2),
            status="shadow",
            output_path="x",
            input_hashes=(),
            duration_ms=0,
        )
        w.flush()
        q = RegistryQuery(events_dir=events_dir)
        only_ok = q.events_for(kind="derived", event_types=("run_ok",))
        assert only_ok.num_rows == 1
