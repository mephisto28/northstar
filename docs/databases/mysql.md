# MySQL 元数据承载

本文档描述 MySQL 后端的具体存取方式。核心接口见
[`core-design/storage.md`](../core-design/storage.md)。

MySQL 不承载大面板，主要承载低频元数据、路由信息和需要事务一致性的状态。

## Dataset Manifest

```sql
CREATE TABLE ns_dataset_manifest (
    dataset varchar(128) NOT NULL,
    version varchar(32) NOT NULL,
    backend varchar(32) NOT NULL,
    physical_name varchar(255) NOT NULL,
    status varchar(32) NOT NULL,
    schema_hash char(64) NOT NULL,
    created_at datetime(6) NOT NULL,
    PRIMARY KEY (dataset, version)
);
```

用途：

- dataset/version 到 ClickHouse 表或 filesystem URI 的路由。
- schema hash 校验。
- shadow/production/quarantine 状态管理。

## Instrument Master

```sql
CREATE TABLE ns_instrument_master (
    instrument varchar(32) PRIMARY KEY,
    exchange varchar(16) NOT NULL,
    listed_date date NOT NULL,
    delisted_date date NULL,
    attrs json NOT NULL
);
```

用途：

- universe 成分。
- 上市退市状态。
- 交易所、复权配置、停牌或交易状态等低频属性。

## Job 状态

backfill、导入和人工审核状态可以放 MySQL，便于事务更新和控制台查询。大规模运行事件仍走 registry 事件日志；是否迁入 MySQL 事件表由 registry 模块单独决策。

## Artifact URI

MySQL artifact URI 示例：

```text
mysql://northstar/ns_dataset_manifest?dataset=stock.1d.quotation&version=raw
mysql://northstar/ns_instrument_master?instrument=000001.SZ
```
