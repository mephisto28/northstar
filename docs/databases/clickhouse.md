# ClickHouse 数据承载

本文档描述 ClickHouse 后端的具体存取方式。核心接口见
[`core-design/storage.md`](../core-design/storage.md)。

ClickHouse 承载批量扫描型面板数据：日频原始、日频派生、分钟/多分钟聚合，以及按查询模式需要迁移的因子或样本。

## 日频面板表

日频面板建议按长表存储：

```sql
CREATE DATABASE IF NOT EXISTS northstar;

CREATE TABLE northstar.daily_panel (
    dataset LowCardinality(String),
    version LowCardinality(String),
    trade_date Date,
    instrument String,
    field LowCardinality(String),
    value Float64,
    generated_at DateTime64(3),
    runner_id String,
    content_hash String,
    input_hashes Array(String)
)
ENGINE = MergeTree
PARTITION BY toYear(trade_date)
ORDER BY (dataset, version, trade_date, instrument, field);
```

适用数据：

- `stock.1d.quotation`
- `stock.1d.ofi_impact`
- 其他 `*.1d.*` 原始或派生数据

读取映射：

- `DataRequest.key.namespace` -> `dataset`
- derived/factor 版本 -> `version`
- `start_date/end_date` -> `trade_date` 范围
- `fields` -> `field IN (...)`
- `instruments` -> `instrument IN (...)`

loader 读出后 pivot 成 `PanelBlockDense(F, N, T)`。字段缺失、重复
`(dataset, version, trade_date, instrument, field)` 或非数值 dtype 均视为契约错误。

## 日内聚合表

分钟及多分钟 bar 生产默认优先 ClickHouse；本地 demo 可以继续使用 parquet。

```sql
CREATE TABLE northstar.intraday_bar (
    dataset LowCardinality(String),
    freq LowCardinality(String),
    trade_date Date,
    ts DateTime64(9),
    instrument String,
    open Float64,
    high Float64,
    low Float64,
    close Float64,
    volume Float64,
    amount Float64,
    bid1 Float64,
    ask1 Float64,
    source_version String,
    generated_at DateTime64(3)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(trade_date)
ORDER BY (dataset, freq, trade_date, instrument, ts);
```

适用数据：

- `stock.1m.quotation`
- `stock.5m.quotation`
- 从 tick 聚合出的 intraday feature

若某类日内数据是供应商直接给出的标准分钟行情，可作为 raw intraday 写入；若由 tick
聚合得到，应带 `source_version` 或 derived version，并在 registry 记录 lineage。

## 写入与一致性

- 同一 `(dataset, version, trade_date)` 写入必须幂等。
- backfill 可先写临时表或 staging partition，校验通过后再交换/发布。
- registry metadata 应记录 row count、partition id 或 snapshot id、checksum、runner id。

## Artifact URI

ClickHouse artifact URI 示例：

```text
clickhouse://northstar/daily_panel?dataset=stock.1d.ofi_impact&version=1.0&date=2024-01-02
clickhouse://northstar/intraday_bar?dataset=stock.1m.quotation&freq=1m&date=2024-01-02
```
