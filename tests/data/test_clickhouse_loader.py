"""Tests for the ClickHouse pandas adapter with a fake client."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

import pandas as pd

from adapters.storage.clickhouse import ClickHouseDataLoader
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey
from northstar.data.demo_schemas import stock_1d_quotation
from northstar.data.request import DataRequest
from northstar.data.schemas import SchemaRegistry


class FakeClickHouseClient:
    def __init__(self, frame: pd.DataFrame) -> None:
        self.frame = frame
        self.queries: list[tuple[str, Mapping[str, Any] | None]] = []

    def query_df(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        self.queries.append((query, parameters))
        return self.frame

    def insert_df(self, table: str, df: pd.DataFrame, **kwargs: Any) -> None:
        raise AssertionError("insert_df should not be called by this test")


def test_clickhouse_daily_long_table_loads_dense_panel() -> None:
    reg = SchemaRegistry()
    reg.register(stock_1d_quotation())
    rows = pd.DataFrame(
        {
            "datetime": pd.to_datetime(
                ["2024-01-02", "2024-01-02", "2024-01-03", "2024-01-03"]
            ),
            "instrument": ["a", "b", "a", "b"],
            "field": ["close", "close", "close", "close"],
            "value": [1.0, 2.0, 3.0, 4.0],
        }
    )
    client = FakeClickHouseClient(rows)
    loader = ClickHouseDataLoader(
        client=client,
        calendar=Calendar.a_share(),
        registry=reg,
    )
    panel = loader.load(
        DataRequest(
            key=DatasetKey("stock.1d.quotation"),
            fields=("close",),
            start_date=date(2024, 1, 2),
            end_date=date(2024, 1, 3),
            instruments=("a", "b"),
        )
    )

    assert panel.shape == (1, 2, 2)
    assert panel.field("close").tolist() == [[1.0, 3.0], [2.0, 4.0]]
    query, _ = client.queries[-1]
    assert "FROM daily_panel" in query
    assert "ns_daily_panel" not in query
