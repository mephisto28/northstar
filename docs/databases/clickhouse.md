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

## 风格因子 per-family 表

风格因子（`source="factor"` + `category="style"`）不落 `daily_panel`，而是**一族一表**。
表名等于 namespace 的 dataset 段（family），例如 `stock.1d.style_momentum` → 表 `style_momentum`。
同一族的多个参数化因子（如 `mom252_30 / mom126_20 / mom63_10 / mom_fusion_v1`）作为 `field`
列的取值共存，一条链路一次 compute 合并写入。

```sql
CREATE TABLE northstar.style_momentum (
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
ENGINE = ReplacingMergeTree(generated_at)
PARTITION BY toYear(trade_date)
ORDER BY (version, trade_date, instrument, field);
```

读写映射（`ClickHouseFamilySink` + `ClickHouseDataLoader` 的 family 分支）：

- 表名 -> `family_table(key)`，即 `DatasetKey.dataset`
- derived/factor 版本 -> `version`
- `start_date/end_date` -> `trade_date` 范围
- `fields` -> `field IN (...)`
- `instruments` -> `instrument IN (...)`

写入 `DailyRow (F, N)` 时 melt 成长行插入；读取时按 `field` pivot 回 `PanelBlockDense`。
`ReplacingMergeTree(generated_at)` 保证同一 `(version, trade_date, instrument, field)` 重跑幂等
（取最新 `generated_at`）。新增一族只需建一张同构表 + 注册对应 `DatasetSchema`，无需改动
`daily_panel` 或已有因子表。

**增量更新（差分跳过）：** `DerivedSink` 协议带 `existing_dates(namespace, version, start, end)`，
family sink 用 `SELECT DISTINCT trade_date` 实现，文件 sink 用列目录清单实现。
`BatchRunner.run_style_factor` 默认先查已物化日期集合，跳过区间内已有产出的交易日，只算缺失日
（日频行情每天新增一天时的常用路径）。sink 是「哪些日子已存在」的唯一权威，跨后端一致。
上游历史行情被修正（复权、回填）时不会自动回头重算，需 `--force` 手动重跑那段区间。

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
