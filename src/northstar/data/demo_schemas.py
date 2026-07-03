"""Boot-time schema definitions for the MVP demo walkthrough.

Apps call ``register_demo_schemas(registry)`` early in their startup. The
schemas live in Python (not YAML) so that mypy and import-linter can verify
them; the docs/schemas/README.md table is kept in sync by hand.
"""

from __future__ import annotations

from northstar.core.domain import DatasetKey
from northstar.data.schemas import DatasetSchema, FieldSchema, SchemaRegistry


def stock_1m_quotation() -> DatasetSchema:
    return DatasetSchema(
        key=DatasetKey("stock.1m.quotation"),
        fields=(
            FieldSchema("open", "float64", "price"),
            FieldSchema("high", "float64", "price"),
            FieldSchema("low", "float64", "price"),
            FieldSchema("close", "float64", "price"),
            FieldSchema("volume", "float64", "volume", description="bar volume"),
            FieldSchema("amount", "float64", "amount", description="bar turnover"),
            FieldSchema("cum_volume", "float64", "cum_volume", description="intraday cumulative volume"),
            FieldSchema("cum_amount", "float64", "cum_turnover", description="intraday cumulative turnover"),
            FieldSchema("mid_price", "float64", "price", nullable=True),
            FieldSchema("bid1", "float64", "price", nullable=True),
            FieldSchema("ask1", "float64", "price", nullable=True),
            FieldSchema("bid1Volume", "float64", "depth_volume", nullable=True),
            FieldSchema("ask1Volume", "float64", "depth_volume", nullable=True),
        ),
        source="raw",
        version="1.1",
    )


def stock_1d_quotation() -> DatasetSchema:
    return DatasetSchema(
        key=DatasetKey("stock.1d.quotation"),
        fields=(
            FieldSchema("open", "float64", "price"),
            FieldSchema("high", "float64", "price"),
            FieldSchema("low", "float64", "price"),
            FieldSchema("close", "float64", "price"),
            FieldSchema("volume", "float64", "volume"),
            FieldSchema("amount", "float64", "amount"),
        ),
        source="raw",
        version="1.0",
    )


def stock_1d_ofi_impact() -> DatasetSchema:
    return DatasetSchema(
        key=DatasetKey("stock.1d.ofi_impact"),
        fields=(
            FieldSchema("expected", "float64", "ratio"),
            FieldSchema("realized", "float64", "ratio"),
        ),
        source="derived",
        version="1.0",
    )


def stock_1m_ofi_gap() -> DatasetSchema:
    return DatasetSchema(
        key=DatasetKey("stock.1m.ofi_gap"),
        fields=(FieldSchema("value", "float64", "ratio"),),
        source="factor",
        version="1.0",
    )


def stock_1d_ofi_gap_summary() -> DatasetSchema:
    return DatasetSchema(
        key=DatasetKey("stock.1d.ofi_gap_summary"),
        fields=(
            FieldSchema("ic_pearson", "float64", "ratio"),
            FieldSchema("ic_spearman", "float64", "ratio"),
            FieldSchema("coverage", "float64", "ratio"),
            FieldSchema("n_obs", "float64", "count"),
            FieldSchema("return_horizon_1", "float64", "ratio"),
        ),
        source="evaluation",
        version="1.0",
    )


def stock_1d_style_momentum() -> DatasetSchema:
    return DatasetSchema(
        key=DatasetKey("stock.1d.style_momentum"),
        fields=(
            FieldSchema("mom252_30", "float64", "ratio", description="252d momentum, 30d skip"),
            FieldSchema("mom126_20", "float64", "ratio", description="126d momentum, 20d skip"),
            FieldSchema("mom63_10", "float64", "ratio", description="63d momentum, 10d skip"),
            FieldSchema("mom_fusion_v1", "float64", "ratio", description="equal-weight fusion"),
        ),
        source="factor",
        category="style",
        version="1.0",
    )


def register_demo_schemas(registry: SchemaRegistry) -> None:
    registry.register_many(
        (
            stock_1m_quotation(),
            stock_1d_quotation(),
            stock_1d_ofi_impact(),
            stock_1m_ofi_gap(),
            stock_1d_ofi_gap_summary(),
            stock_1d_style_momentum(),
        ),
        replace=True,
    )
