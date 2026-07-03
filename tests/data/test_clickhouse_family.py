"""Tests for the ClickHouse per-family sink + loader read routing."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
import pandas as pd

from adapters.storage.clickhouse import (
    ClickHouseDataLoader,
    ClickHouseFamilySink,
    family_table,
)
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey
from northstar.core.panel import DailyRow
from northstar.data.demo_schemas import stock_1d_quotation, stock_1d_style_momentum
from northstar.data.request import DataRequest
from northstar.data.schemas import SchemaRegistry
from northstar.data.write_meta import WriteMeta


class RecordingClient:
    """Captures inserts into an in-memory per-table store and serves reads."""

    def __init__(self) -> None:
        self.tables: dict[str, pd.DataFrame] = {}
        self.queries: list[tuple[str, Mapping[str, Any] | None]] = []

    def insert_df(self, table: str, df: pd.DataFrame, **kwargs: Any) -> None:
        prev = self.tables.get(table)
        self.tables[table] = pd.concat([prev, df], ignore_index=True) if prev is not None else df

    def query_df(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> pd.DataFrame:
        self.queries.append((query, parameters))
        # The only family table used here is style_momentum.
        raw = self.tables.get("style_momentum")
        params = parameters or {}
        if raw is None:
            if "DISTINCT trade_date" in query:
                return pd.DataFrame(columns=["trade_date"])
            return pd.DataFrame(columns=["datetime", "instrument", "field", "value"])
        df = raw.copy()
        df = df[df["version"] == params["version"]]
        if "start" in params and "end" in params:
            td = pd.to_datetime(df["trade_date"]).dt.date
            df = df[(td >= params["start"]) & (td <= params["end"])]
        if "DISTINCT trade_date" in query:
            return pd.DataFrame({"trade_date": pd.to_datetime(df["trade_date"]).unique()})
        if "fields" in params:
            df = df[df["field"].isin(params["fields"])]
        if "instruments" in params:
            df = df[df["instrument"].isin(params["instruments"])]
        out = pd.DataFrame(
            {
                "datetime": pd.to_datetime(df["trade_date"]),
                "instrument": df["instrument"].astype(str),
                "field": df["field"].astype(str),
                "value": df["value"].astype(float),
            }
        )
        # Mirror the on-disk (pre-merge) layout: append-only, so a re-write of
        # the same key leaves BOTH rows; the reader must dedup by generated_at.
        if "generated_at" in df.columns:
            out["generated_at"] = df["generated_at"].to_numpy()
        return out


def _registry() -> SchemaRegistry:
    reg = SchemaRegistry()
    reg.register(stock_1d_style_momentum())
    reg.register(stock_1d_quotation())
    return reg


def test_family_table_name() -> None:
    assert family_table(DatasetKey("stock.1d.style_momentum")) == "style_momentum"


def test_family_sink_write_then_read_round_trip() -> None:
    reg = _registry()
    calendar = Calendar.a_share()
    client = RecordingClient()
    sink = ClickHouseFamilySink(client=client, calendar=calendar, registry=reg)
    ns = DatasetKey("stock.1d.style_momentum")
    instruments = ("000001.SZ", "600519.SH")

    # Two dates, four fields (multi-parameter family merged-written in one row).
    fields = ("mom252_30", "mom126_20", "mom63_10", "mom_fusion_v1")
    for i, d in enumerate((date(2024, 1, 2), date(2024, 1, 3))):
        values = np.arange(len(fields) * len(instruments), dtype=np.float64).reshape(
            len(fields), len(instruments)
        ) + i
        uri = sink.write(
            DailyRow(date=d, fields=fields, instruments=instruments, values=values),
            namespace=ns,
            version="1.0",
        )
        assert uri.startswith("clickhouse://")

    # Inserted into the per-family table, not daily_panel.
    assert "style_momentum" in client.tables
    assert "daily_panel" not in client.tables

    panel = sink.read(ns, "1.0", start=date(2024, 1, 2), end=date(2024, 1, 3))
    assert panel.shape == (len(fields), len(instruments), 2)
    # Field 0, instrument 0, date 0 == 0.0; date 1 == 1.0 (offset by i).
    assert panel.field("mom252_30")[0, 0] == 0.0
    assert panel.field("mom252_30")[0, 1] == 1.0


def test_rewrite_dedups_to_latest_generated_at() -> None:
    # A re-run appends duplicate (date, instrument, field) rows before the
    # ReplacingMergeTree merge runs. The reader must keep the newest, not crash.
    reg = _registry()
    calendar = Calendar.a_share()
    client = RecordingClient()
    sink = ClickHouseFamilySink(client=client, calendar=calendar, registry=reg)
    ns = DatasetKey("stock.1d.style_momentum")
    instruments = ("000001.SZ", "600519.SH")
    fields = ("mom252_30", "mom126_20", "mom63_10", "mom_fusion_v1")
    d = date(2024, 1, 2)

    old = WriteMeta(
        content_hash="old",
        input_hashes=(),
        code_version="1.0",
        runner_id="r1",
        generated_at=datetime(2024, 1, 2, 8, 0, 0, tzinfo=UTC),
    )
    new = WriteMeta(
        content_hash="new",
        input_hashes=(),
        code_version="1.0",
        runner_id="r2",
        generated_at=datetime(2024, 1, 2, 9, 0, 0, tzinfo=UTC),
    )
    sink.write(
        DailyRow(date=d, fields=fields, instruments=instruments,
                 values=np.zeros((len(fields), len(instruments)))),
        namespace=ns, version="1.0", meta=old,
    )
    sink.write(
        DailyRow(date=d, fields=fields, instruments=instruments,
                 values=np.full((len(fields), len(instruments)), 7.0)),
        namespace=ns, version="1.0", meta=new,
    )
    # Both writes are on disk (append-only fake).
    assert len(client.tables["style_momentum"]) == 2 * len(fields) * len(instruments)

    panel = sink.read(ns, "1.0", start=d, end=d)
    assert panel.shape == (len(fields), len(instruments), 1)
    # Newest generated_at wins → 7.0, not 0.0.
    assert (panel.field("mom252_30") == 7.0).all()


def test_all_nan_field_survives_read() -> None:
    # A field that is all-NaN on a day is dropped by the sink's dropna, so it's
    # absent from the store — but read must still surface the full schema field
    # axis (fill NaN), matching the parquet backend.
    reg = _registry()
    calendar = Calendar.a_share()
    client = RecordingClient()
    sink = ClickHouseFamilySink(client=client, calendar=calendar, registry=reg)
    ns = DatasetKey("stock.1d.style_momentum")
    instruments = ("000001.SZ", "600519.SH")
    fields = ("mom252_30", "mom126_20", "mom63_10", "mom_fusion_v1")
    values = np.ones((len(fields), len(instruments)))
    values[3, :] = np.nan  # mom_fusion_v1 all-NaN this day
    sink.write(
        DailyRow(date=date(2024, 1, 2), fields=fields, instruments=instruments, values=values),
        namespace=ns, version="1.0",
    )

    panel = sink.read(ns, "1.0", start=date(2024, 1, 2), end=date(2024, 1, 2))
    # Full field axis preserved despite the all-NaN column being absent on disk.
    assert panel.fields == fields
    assert np.isnan(panel.field("mom_fusion_v1")).all()


def test_artifact_version_raw_vs_family() -> None:
    # Lineage: a raw daily input has no version (None), a style family input
    # resolves to its configured version — not the consuming factor's version.
    reg = _registry()
    loader = ClickHouseDataLoader(
        client=RecordingClient(),
        calendar=Calendar.a_share(),
        registry=reg,
        derived_versions={"stock.1d.style_momentum": "2.0"},
    )
    assert loader.artifact_version(DatasetKey("stock.1d.quotation")) is None
    assert loader.artifact_version(DatasetKey("stock.1d.style_momentum")) == "2.0"


def test_family_sink_existing_dates() -> None:
    reg = _registry()
    calendar = Calendar.a_share()
    client = RecordingClient()
    sink = ClickHouseFamilySink(client=client, calendar=calendar, registry=reg)
    ns = DatasetKey("stock.1d.style_momentum")
    instruments = ("000001.SZ", "600519.SH")
    fields = ("mom252_30", "mom126_20", "mom63_10", "mom_fusion_v1")
    written = (date(2024, 1, 2), date(2024, 1, 3))
    for d in written:
        sink.write(
            DailyRow(
                date=d,
                fields=fields,
                instruments=instruments,
                values=np.ones((len(fields), len(instruments)), dtype=np.float64),
            ),
            namespace=ns,
            version="1.0",
        )

    got = sink.existing_dates(ns, "1.0", start=date(2024, 1, 1), end=date(2024, 1, 10))
    assert got == frozenset(written)
    # Version filter isolates unrelated versions.
    assert sink.existing_dates(ns, "9.9", start=date(2024, 1, 1), end=date(2024, 1, 10)) == frozenset()


def test_loader_routes_style_family_table() -> None:
    reg = _registry()
    calendar = Calendar.a_share()
    client = RecordingClient()
    # Seed the family table via the sink.
    sink = ClickHouseFamilySink(client=client, calendar=calendar, registry=reg)
    ns = DatasetKey("stock.1d.style_momentum")
    instruments = ("000001.SZ", "600519.SH")
    fields = ("mom252_30", "mom126_20", "mom63_10", "mom_fusion_v1")
    sink.write(
        DailyRow(
            date=date(2024, 1, 2),
            fields=fields,
            instruments=instruments,
            values=np.ones((len(fields), len(instruments)), dtype=np.float64),
        ),
        namespace=ns,
        version="1.0",
    )

    loader = ClickHouseDataLoader(
        client=client,
        calendar=calendar,
        registry=reg,
        derived_versions={ns.namespace: "1.0"},
    )
    panel = loader.load(
        DataRequest(
            key=ns,
            fields=("mom_fusion_v1",),
            start_date=date(2024, 1, 2),
            end_date=date(2024, 1, 2),
            instruments=instruments,
        )
    )
    assert panel.shape == (1, 2, 1)
    # Read hit the family table, never daily_panel.
    last_query = client.queries[-1][0]
    assert "FROM style_momentum" in last_query
    assert "daily_panel" not in last_query
