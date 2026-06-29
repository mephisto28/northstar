"""Tick dataset schemas.

``stock.tick.quotation`` mirrors the real vendor tick parquet on disk
(``01_Raw/01_Tick/{date}.parquet``): last price, running day stats, cumulative
volume/turnover, and 5-level depth. ``semantic`` tags mark which columns are
*cumulative within the day* (must be diffed across bar boundaries) versus depth
snapshots, so aggregation jobs read intent from the contract rather than
hard-coding column lists. See ``docs/core-design/tick.md``.
"""

from __future__ import annotations

from northstar.core.domain import DatasetKey
from northstar.data.schemas import DatasetSchema, FieldSchema, SchemaRegistry

_DEPTH_LEVELS = (1, 2, 3, 4, 5)


def _depth_fields() -> tuple[FieldSchema, ...]:
    out: list[FieldSchema] = []
    for side in ("bid", "ask"):
        for lvl in _DEPTH_LEVELS:
            out.append(FieldSchema(f"{side}{lvl}", "float64", "depth_price"))
            out.append(FieldSchema(f"{side}{lvl}Volume", "int64", "depth_volume"))
    return tuple(out)


def stock_tick_quotation() -> DatasetSchema:
    return DatasetSchema(
        key=DatasetKey("stock.tick.quotation"),
        fields=(
            FieldSchema("now", "float64", "price", description="last traded price"),
            FieldSchema("open", "float64", "price", description="running day open"),
            FieldSchema("high", "float64", "price", description="running day high"),
            FieldSchema("low", "float64", "price", description="running day low"),
            FieldSchema("volume", "int64", "cum_volume", description="cumulative day volume"),
            FieldSchema("turnover", "float64", "cum_turnover", description="cumulative day turnover"),
            *_depth_fields(),
        ),
        index_columns=("timestamp", "instrument"),
        source="tick",
        version="1.0",
    )


def register_tick_schemas(registry: SchemaRegistry) -> None:
    registry.register(stock_tick_quotation(), replace=True)
