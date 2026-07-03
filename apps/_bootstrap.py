"""Apps bootstrap: shared startup wiring (schemas + loader + calendar + writer)."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from adapters.storage.clickhouse import ClickHouseDataLoader, ClickHouseFamilySink
from adapters.storage.parquet import (
    ParquetDataLoader,
    ParquetDerivedSink,
    ParquetFactorSink,
    Sha256FileHasher,
)
from adapters.storage.pathing import DataRoot
from adapters.storage.tick_parquet import ParquetIntradaySink, ParquetTickLoader, TickPathing
from northstar.core.calendar import Calendar
from northstar.core.universe import Universe
from northstar.data.demo_schemas import register_demo_schemas
from northstar.data.schemas import SchemaRegistry, global_registry
from northstar.data.tick_schemas import register_tick_schemas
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
    tick_loader: ParquetTickLoader
    intraday_sink: ParquetIntradaySink
    file_hasher: Sha256FileHasher
    universe: Universe
    run_id: str


def bootstrap(
    *,
    data_root: str | os.PathLike[str] | None = None,
    holidays: Iterable[date] = (),
    run_id: str | None = None,
    derived_versions: dict[str, str] | None = None,
    tick_legacy: bool = False,
) -> AppContext:
    configure_logging()
    root = DataRoot.from_env(data_root)
    Path(root.root).mkdir(parents=True, exist_ok=True)
    calendar = Calendar.a_share(holidays=holidays)
    registry = global_registry()
    register_demo_schemas(registry)
    register_tick_schemas(registry)
    loader = ParquetDataLoader(
        root=root,
        calendar=calendar,
        registry=registry,
        derived_versions=derived_versions,
    )
    factor_sink = ParquetFactorSink(root=root)
    derived_sink = ParquetDerivedSink(root=root, calendar=calendar, loader=loader)
    tick_loader = ParquetTickLoader(
        registry=registry,
        pathing=TickPathing(root=root, legacy=tick_legacy),
        tz=calendar.tz,
    )
    intraday_sink = ParquetIntradaySink(root=root)
    return AppContext(
        data_root=root,
        calendar=calendar,
        registry=registry,
        loader=loader,
        factor_sink=factor_sink,
        derived_sink=derived_sink,
        tick_loader=tick_loader,
        intraday_sink=intraday_sink,
        file_hasher=Sha256FileHasher(),
        universe=demo_universe(),
        run_id=run_id or uuid.uuid4().hex,
    )


def make_registry_writer(ctx: AppContext) -> ParquetRegistryWriter:
    return ParquetRegistryWriter(
        events_dir=ctx.data_root.registry_events_root(),
        run_id=ctx.run_id,
    )


def make_clickhouse_backend(
    ctx: AppContext,
    *,
    client: Any,
    database: str | None = None,
    derived_versions: Mapping[str, str] | None = None,
) -> tuple[ClickHouseDataLoader, ClickHouseFamilySink]:
    """Assemble a ClickHouse loader + per-family sink from a connected client.

    The default local pipeline stays on parquet; production wiring calls this
    with a ``clickhouse-connect`` client and injects the returned loader/sink
    into ``ContextBuilder`` / ``BatchRunner`` without touching factor, derived,
    or context code. ``client`` must expose ``query_df`` / ``insert_df``.
    """
    loader = ClickHouseDataLoader(
        client=client,
        calendar=ctx.calendar,
        registry=ctx.registry,
        database=database,
        derived_versions=derived_versions,
    )
    sink = ClickHouseFamilySink(
        client=client,
        calendar=ctx.calendar,
        registry=ctx.registry,
        database=database,
    )
    return loader, sink
