#!/usr/bin/env python
"""Sync MySQL daily stock data into two ClickHouse query tables.

The source MySQL layout follows the qarts daily SQL I/O path:

- ``daily_price``: OHLCV and turnover
- ``stock_adjust_factors``: post-adjustment factor source
- ``stock_shares``: latest share count records

ClickHouse is written as two identical wide tables with different sort keys:

- ``stock_daily_by_date``: date-first scans
- ``stock_daily_by_instrument``: instrument-first scans
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

try:
    import clickhouse_connect
except ImportError as exc:  # pragma: no cover - runtime dependency guard
    raise SystemExit(
        "missing dependency: clickhouse-connect. Install it before running this cron job."
    ) from exc

_HERE = __file__
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(_HERE), "..", "..", ".."))
_SRC = os.path.join(_PROJECT_ROOT, "src")
for _p in (_PROJECT_ROOT, _SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from apps.batch._cli import add_date_range_args
from northstar.observability.logging import bind_run_logger

MYSQL_URL = "mysql+mysqlconnector://zwshi:123456!@localhost/tdata2?charset=utf8mb4"

DEFAULT_CLICKHOUSE_DATABASE = "northstar"
DEFAULT_BY_DATE_TABLE = "stock_daily_by_date"
DEFAULT_BY_INSTRUMENT_TABLE = "stock_daily_by_instrument"

DAILY_PRICE_TABLE = "daily_price"
ADJUST_FACTOR_TABLE = "stock_adjust_factors"
SHARES_TABLE = "stock_shares"

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class ClickHouseTarget:
    database: str
    by_date_table: str
    by_instrument_table: str

    @property
    def tables(self) -> tuple[str, str]:
        return (self.by_date_table, self.by_instrument_table)

    def qualified(self, table: str) -> str:
        return f"{quote_ident(self.database)}.{quote_ident(table)}"


def quote_ident(name: str) -> str:
    if not IDENT_RE.fullmatch(name):
        raise ValueError(f"invalid ClickHouse identifier: {name!r}")
    return f"`{name}`"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-url", default=os.getenv("NORTHSTAR_MYSQL_URL", MYSQL_URL))
    parser.add_argument("--clickhouse-host", default=os.getenv("NORTHSTAR_CLICKHOUSE_HOST", "localhost"))
    parser.add_argument(
        "--clickhouse-port",
        type=int,
        default=int(os.getenv("NORTHSTAR_CLICKHOUSE_PORT", "8123")),
    )
    parser.add_argument("--clickhouse-user", default=os.getenv("NORTHSTAR_CLICKHOUSE_USER", "default"))
    parser.add_argument(
        "--clickhouse-password",
        default=os.getenv("NORTHSTAR_CLICKHOUSE_PASSWORD", ""),
    )
    parser.add_argument(
        "--clickhouse-database",
        default=os.getenv("NORTHSTAR_CLICKHOUSE_DATABASE", DEFAULT_CLICKHOUSE_DATABASE),
    )
    parser.add_argument("--by-date-table", default=DEFAULT_BY_DATE_TABLE)
    parser.add_argument("--by-instrument-table", default=DEFAULT_BY_INSTRUMENT_TABLE)
    add_date_range_args(parser, start_required=False)
    parser.add_argument(
        "--refresh-days",
        type=int,
        default=1,
        help="Re-sync this many trailing calendar days from the ClickHouse max date.",
    )
    parser.add_argument(
        "--chunk-days",
        type=int,
        default=0,
        help="Optional date range size for each MySQL read and ClickHouse insert; 0 means one full sync range.",
    )
    parser.add_argument(
        "--strip-prefix",
        action="store_true",
        help="Strip qarts-style exchange prefixes from instrument codes before writing.",
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def create_ch_client(args: argparse.Namespace) -> Any:
    return clickhouse_connect.get_client(
        host=args.clickhouse_host,
        port=args.clickhouse_port,
        username=args.clickhouse_user,
        password=args.clickhouse_password,
        database=args.clickhouse_database,
    )


def ensure_tables(client: Any, target: ClickHouseTarget) -> None:
    client.command(f"CREATE DATABASE IF NOT EXISTS {quote_ident(target.database)}")
    create_table(
        client,
        target.qualified(target.by_date_table),
        order_by="(trade_date, instrument)",
    )
    create_table(
        client,
        target.qualified(target.by_instrument_table),
        order_by="(instrument, trade_date)",
    )


def create_table(client: Any, table: str, *, order_by: str) -> None:
    client.command(
        f"""
        CREATE TABLE IF NOT EXISTS {table}
        (
            instrument String,
            trade_date Date,
            trade_year UInt16 MATERIALIZED toYear(trade_date),
            open Nullable(Float64),
            high Nullable(Float64),
            low Nullable(Float64),
            close Nullable(Float64),
            volume Nullable(Float64),
            turnover Nullable(Float64),
            adjust_factor Nullable(Float64),
            post_adjust_factor Nullable(Float64),
            float_shares Nullable(Float64),
            a_shares Nullable(Float64),
            total_shares Nullable(Float64),
            source_updated_at DateTime64(3, 'UTC'),
            sync_batch_id String,
            updated_at DateTime64(3, 'UTC')
        )
        ENGINE = ReplacingMergeTree(updated_at)
        PARTITION BY toYear(trade_date)
        ORDER BY {order_by}
        """
    )


def mysql_date_bounds(engine: Engine) -> tuple[date, date]:
    query = text(
        f"""
        SELECT
            MIN(DATE(datetime)) AS min_date,
            MAX(DATE(datetime)) AS max_date
        FROM {DAILY_PRICE_TABLE}
        """
    )
    with engine.connect() as conn:
        row = conn.execute(query).one()
    if row.min_date is None or row.max_date is None:
        raise RuntimeError(f"MySQL table {DAILY_PRICE_TABLE!r} has no daily rows")
    return row.min_date, row.max_date


def clickhouse_max_dates(client: Any, target: ClickHouseTarget) -> tuple[date | None, date | None]:
    max_dates: list[date | None] = []
    for table in target.tables:
        query = f"SELECT max(trade_date) AS max_date FROM {target.qualified(table)}"
        df = client.query_df(query)
        value = df["max_date"].iloc[0]
        if pd.isna(value):
            max_dates.append(None)
        else:
            max_dates.append(pd.to_datetime(value).date())
    return tuple(max_dates)  # type: ignore[return-value]


def clickhouse_max_dates_or_empty(
    client: Any,
    target: ClickHouseTarget,
    log: Any,
) -> tuple[date | None, date | None]:
    try:
        return clickhouse_max_dates(client, target)
    except Exception as exc:  # pragma: no cover - defensive dry-run path
        log.bind(
            event="clickhouse_max_dates_missing",
            database=target.database,
            tables=target.tables,
        ).warning("could not read ClickHouse max dates, assuming empty target: {}", exc)
        return (None, None)


def resolve_sync_range(
    *,
    mysql_min: date,
    mysql_max: date,
    ch_max_dates: tuple[date | None, date | None],
    start: date | None,
    end: date | None,
    refresh_days: int,
) -> tuple[date, date]:
    if end is None:
        end = mysql_max
    if start is None:
        populated = [d for d in ch_max_dates if d is not None]
        if not populated:
            start = mysql_min
        else:
            trailing = max(0, refresh_days - 1)
            start = min(populated) - timedelta(days=trailing)
    if start < mysql_min:
        start = mysql_min
    if end > mysql_max:
        end = mysql_max
    if start > end:
        raise RuntimeError(f"nothing to sync: resolved range {start}..{end}")
    return start, end


def iter_date_chunks(start: date, end: date, *, chunk_days: int) -> Iterable[tuple[date, date]]:
    if chunk_days < 0:
        raise ValueError("--chunk-days must be >= 0")
    if chunk_days == 0:
        yield start, end
        return
    cur = start
    while cur <= end:
        hi = min(end, cur + timedelta(days=chunk_days - 1))
        yield cur, hi
        cur = hi + timedelta(days=1)


def load_mysql_daily_chunk(
    engine: Engine,
    *,
    start: date,
    end: date,
    batch_id: str,
    strip_prefix: bool,
) -> pd.DataFrame:
    price_query = text(
        f"""
        SELECT
            q.instrument,
            q.datetime AS price_datetime,
            DATE(q.datetime) AS trade_date,
            q.open,
            q.high,
            q.low,
            q.close,
            q.volume,
            q.turnover
        FROM {DAILY_PRICE_TABLE} AS q
        WHERE q.datetime >= :start_dt
          AND q.datetime < :next_dt
          AND q.volume > 0
        ORDER BY q.datetime, q.instrument
        """
    )
    adjust_query = text(
        f"""
        SELECT
            instrument,
            datetime AS adjust_datetime,
            COALESCE(factor, 1.0) AS adjust_factor
        FROM {ADJUST_FACTOR_TABLE}
        WHERE datetime <= :end_dt
        ORDER BY datetime, instrument
        """
    )
    shares_query = text(
        f"""
        SELECT
            instrument,
            datetime AS share_datetime,
            limit_shares AS limited_shares,
            a_shares,
            share AS total_shares
        FROM {SHARES_TABLE}
        WHERE datetime <= :end_dt
        ORDER BY datetime, instrument
        """
    )
    params = {
        "start_dt": datetime.combine(start, datetime.min.time()),
        "next_dt": datetime.combine(end + timedelta(days=1), datetime.min.time()),
        "end_dt": datetime.combine(end, datetime.max.time()),
    }
    df = pd.read_sql_query(price_query, engine, params=params)
    if df.empty:
        return df

    df["instrument"] = df["instrument"].astype(str)
    adjustments = pd.read_sql_query(adjust_query, engine, params={"end_dt": params["end_dt"]})
    if adjustments.empty:
        df["adjust_factor"] = 1.0
        df["latest_adjust_factor"] = 1.0
    else:
        adjustments["instrument"] = adjustments["instrument"].astype(str)
        df = pd.merge_asof(
            df.sort_values(["price_datetime", "instrument"]),
            adjustments.sort_values(["adjust_datetime", "instrument"]),
            left_on="price_datetime",
            right_on="adjust_datetime",
            by="instrument",
            direction="backward",
        )
        latest_adjustments = (
            adjustments.sort_values(["adjust_datetime", "instrument"])
            .groupby("instrument", sort=False)["adjust_factor"]
            .last()
            .rename("latest_adjust_factor")
            .reset_index()
        )
        df = df.merge(latest_adjustments, on="instrument", how="left")
        df["adjust_factor"] = df["adjust_factor"].fillna(1.0)
        df["latest_adjust_factor"] = df["latest_adjust_factor"].fillna(1.0)
        df.drop(columns=["adjust_datetime"], inplace=True)

    shares = pd.read_sql_query(shares_query, engine, params={"end_dt": params["end_dt"]})
    if shares.empty:
        df["limited_shares"] = np.nan
        df["a_shares"] = np.nan
        df["total_shares"] = np.nan
    else:
        shares["instrument"] = shares["instrument"].astype(str)
        df = pd.merge_asof(
            df.sort_values(["price_datetime", "instrument"]),
            shares.sort_values(["share_datetime", "instrument"]),
            left_on="price_datetime",
            right_on="share_datetime",
            by="instrument",
            direction="backward",
        )
        df.drop(columns=["share_datetime"], inplace=True)

    if strip_prefix:
        df["instrument"] = df["instrument"].str.replace(r"^[A-Za-z]+[._-]?", "", regex=True)

    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
    df["post_adjust_factor"] = df["adjust_factor"] / df["latest_adjust_factor"]
    df["float_shares"] = df["a_shares"] - df["limited_shares"].fillna(0)
    df.drop(columns=["price_datetime", "latest_adjust_factor", "limited_shares"], inplace=True)

    now = datetime.now(UTC)
    df["source_updated_at"] = now
    df["sync_batch_id"] = batch_id
    df["updated_at"] = now

    ordered = [
        "instrument",
        "trade_date",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "turnover",
        "adjust_factor",
        "post_adjust_factor",
        "float_shares",
        "a_shares",
        "total_shares",
        "source_updated_at",
        "sync_batch_id",
        "updated_at",
    ]
    df = df.loc[:, ordered]
    for col in ordered[2:13]:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    return df.replace({np.nan: None})


def delete_range(client: Any, target: ClickHouseTarget, *, start: date, end: date) -> None:
    for table in target.tables:
        client.command(
            f"""
            ALTER TABLE {target.qualified(table)}
            DELETE WHERE trade_date >= toDate('{start.isoformat()}')
              AND trade_date <= toDate('{end.isoformat()}')
            SETTINGS mutations_sync = 1
            """
        )


def insert_chunk(client: Any, target: ClickHouseTarget, df: pd.DataFrame) -> None:
    for table in target.tables:
        client.insert_df(table, df, database=target.database)


def sync(args: argparse.Namespace) -> int:
    if args.refresh_days < 1:
        raise ValueError("--refresh-days must be >= 1")

    batch_id = uuid.uuid4().hex
    log = bind_run_logger(
        component="apps.batch.cron",
        event="sync_daily_sql_to_clickhouse",
        run_id=batch_id,
    )
    target = ClickHouseTarget(
        database=args.clickhouse_database,
        by_date_table=args.by_date_table,
        by_instrument_table=args.by_instrument_table,
    )
    mysql_engine = create_engine(args.mysql_url, pool_recycle=120)
    ch_client = create_ch_client(args)

    mysql_min, mysql_max = mysql_date_bounds(mysql_engine)
    if args.dry_run:
        ch_max_dates = clickhouse_max_dates_or_empty(ch_client, target, log)
    else:
        ensure_tables(ch_client, target)
        ch_max_dates = clickhouse_max_dates(ch_client, target)
    start, end = resolve_sync_range(
        mysql_min=mysql_min,
        mysql_max=mysql_max,
        ch_max_dates=ch_max_dates,
        start=args.start,
        end=args.end,
        refresh_days=args.refresh_days,
    )

    log.bind(
        event="sync_range_resolved",
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        mysql_min=mysql_min.isoformat(),
        mysql_max=mysql_max.isoformat(),
        clickhouse_max_dates=tuple(d.isoformat() if d is not None else None for d in ch_max_dates),
        dry_run=args.dry_run,
        refresh_days=args.refresh_days,
        chunk_days=args.chunk_days,
        by_date_table=target.by_date_table,
        by_instrument_table=target.by_instrument_table,
    ).info("resolved daily sync range")
    if args.dry_run:
        log.bind(event="dry_run_complete").info("dry-run complete")
        return 0

    total_rows = 0
    for lo, hi in iter_date_chunks(start, end, chunk_days=args.chunk_days):
        log.bind(
            event="sync_chunk_start",
            start_date=lo.isoformat(),
            end_date=hi.isoformat(),
        ).info("syncing daily chunk")
        df = load_mysql_daily_chunk(
            mysql_engine,
            start=lo,
            end=hi,
            batch_id=batch_id,
            strip_prefix=args.strip_prefix,
        )
        delete_range(ch_client, target, start=lo, end=hi)
        if not df.empty:
            insert_chunk(ch_client, target, df)
        total_rows += len(df)
        log.bind(
            event="sync_chunk_complete",
            start_date=lo.isoformat(),
            end_date=hi.isoformat(),
            rows=len(df),
        ).info("synced daily chunk")

    log.bind(
        event="sync_complete",
        rows=total_rows,
        by_date_table=target.by_date_table,
        by_instrument_table=target.by_instrument_table,
    ).info("daily sync complete")
    return 0


def main(argv: list[str] | None = None) -> int:
    return sync(_parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
