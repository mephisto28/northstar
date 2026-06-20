"""Apps bootstrap: shared startup wiring (schemas + loader + calendar + writer)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from adapters.storage.parquet import (
    ParquetDataLoader,
    ParquetDerivedSink,
    ParquetFactorSink,
    Sha256FileHasher,
)
from adapters.storage.pathing import DataRoot
from northstar.core.calendar import Calendar
from northstar.core.universe import Universe
from northstar.data.demo_schemas import register_demo_schemas
from northstar.data.schemas import SchemaRegistry, global_registry
from northstar.observability.logging import configure_logging
from northstar.registry.writer import ParquetRegistryWriter

DEMO_INSTRUMENTS = ("000001.SZ", "000002.SZ", "600519.SH")


def demo_universe() -> Universe:
    return Universe.from_iterable(DEMO_INSTRUMENTS, label="demo:hs300")


@dataclass(frozen=True, slots=True)
class AppContext:
    data_root: DataRoot
    calendar: Calendar
    registry: SchemaRegistry
    loader: ParquetDataLoader
    factor_sink: ParquetFactorSink
    derived_sink: ParquetDerivedSink
    file_hasher: Sha256FileHasher
    universe: Universe
    run_id: str


def bootstrap(
    *,
    data_root: str | os.PathLike[str] | None = None,
    holidays: Iterable[date] = (),
    run_id: str | None = None,
    derived_versions: dict[str, str] | None = None,
) -> AppContext:
    configure_logging()
    root = DataRoot.from_env(data_root)
    Path(root.root).mkdir(parents=True, exist_ok=True)
    calendar = Calendar.a_share(holidays=holidays)
    registry = global_registry()
    register_demo_schemas(registry)
    loader = ParquetDataLoader(
        root=root,
        calendar=calendar,
        registry=registry,
        derived_versions=derived_versions,
    )
    factor_sink = ParquetFactorSink(root=root)
    derived_sink = ParquetDerivedSink(root=root, calendar=calendar, loader=loader)
    return AppContext(
        data_root=root,
        calendar=calendar,
        registry=registry,
        loader=loader,
        factor_sink=factor_sink,
        derived_sink=derived_sink,
        file_hasher=Sha256FileHasher(),
        universe=demo_universe(),
        run_id=run_id or uuid.uuid4().hex,
    )


def make_registry_writer(ctx: AppContext) -> ParquetRegistryWriter:
    return ParquetRegistryWriter(
        events_dir=ctx.data_root.registry_events_root(),
        run_id=ctx.run_id,
    )
