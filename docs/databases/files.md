# Filesystem 与对象存储

本文档只描述文件后端的承载方式。核心接口见
[`core-design/storage.md`](../core-design/storage.md)；ClickHouse/MySQL 的表结构和存取方式
分别见 [`clickhouse.md`](clickhouse.md) 与 [`mysql.md`](mysql.md)。tick 的数据契约、读取接口与
tick→1m 聚合语义见 [`core-design/tick.md`](../core-design/tick.md)。

决策：日频数据不再作为 filesystem 标准资产维护。`01_Raw/01_Daily` 和
`02_Derived/*.1d.*` 只允许作为本地 demo fixture 或迁移过渡。

## 标准用途

filesystem / 对象存储适合：

- tick 原始或冷归档文件。
- 供应商原始文件和旧系统导入暂存。
- 本地 demo parquet fixture。
- 当前尚未迁移的 factor、evaluation、registry parquet 产物。
- 模型 checkpoint、回测结果、临时调试产物。

生产读取仍必须通过 `DataLoader.load(DataRequest)`；业务代码不能直接拼路径读取。

## 默认根目录

```text
${NORTHSTAR_DATA_ROOT:-/mnt/nvme03/northstar}
```

CLI 可通过 `--data-root` 覆盖。`src/northstar/` 内部不允许硬编码路径。

## 标准目录

```text
{data_root}/
├── 00_External/                                  # 外部/旧系统文件，只读
├── 01_Raw/
│   ├── 02_Tick/{dataset}/{YYYY-MM-DD}.parquet    # tick 原始或冷归档
│   └── 03_Intraday/{freq}/{dataset}/{YYYY-MM-DD}.parquet
├── 03_Factors/
│   ├── 01_Shadow/{factor_name}/v{version}/{YYYY-MM-DD}.parquet
│   └── 02_Production/{factor_name}/v{version}/{YYYY-MM-DD}.parquet
├── 04_Evaluation/{factor_name}/{report_type}/{YYYY-MM-DD}.parquet
├── 05_Modeling/
│   ├── 01_Samples/{dataset}/v{version}/{YYYY-MM-DD}.parquet
│   └── 03_Checkpoints/{model_name}/v{version}/...
├── 06_Backtest/{run_id}/{kind}.parquet
├── 10_Live/
└── 99_Registry/events/{run_id}.parquet
```

不再作为生产标准目录：

```text
01_Raw/01_Daily/...
02_Derived/{stock__1d__...}/...
```

## 命名规则

- 日期文件统一 `YYYY-MM-DD.parquet`；旧 `YYYYmmdd` 只允许出现在 `00_External/`。
- 版本目录统一 `v{version}`，例如 `v1.0`、`v2.1`。
- 数据集目录段使用 `entity__frequency__dataset`，例如 `stock__1d__ofi_impact`。
- 每个 factor 文件只包含单个 factor 输出，避免多因子耦合更新。
- `content_hash`、`input_hashes`、`generated_at`、`code_version`、`runner_id` 写入 parquet metadata 或 registry 事件，不进入目录名。

## 旧数据迁入

旧项目文件先进入 `00_External/legacy_v1/`，再由导入作业写入目标后端。

tick 原始：

```text
旧 01_Formatted/02_Tick/{YYYYmmdd}.parquet
-> 00_External/legacy_v1/02_Tick/{YYYYmmdd}.parquet
-> 01_Raw/02_Tick/quotation/{YYYY-MM-DD}.parquet
```

日频原始不写入 filesystem 标准层：

```text
旧 01_Formatted/01_Daily/ohlca_1D_factors.parquet
-> 00_External/legacy_v1/01_Daily/ohlca_1D_factors.parquet
-> ClickHouse/MySQL 对应导入作业
```

## Artifact URI

文件后端 artifact URI 使用 `file://`：

```text
file:///mnt/nvme03/northstar/03_Factors/01_Shadow/ofi_expectation_gap/v1.0/2024-04-01.parquet
```

文件后端应提供 `local_path`，用于 runner 通过 `FileHasher` 计算 sha256。

## 当前落地状态

当前代码仍有一条本地 parquet demo 链路：

```text
01_Raw/03_Intraday/1m/quotation/YYYY-MM-DD.parquet
01_Raw/01_Daily/quotation/YYYY-MM-DD.parquet              # demo 过渡
02_Derived/stock__1d__ofi_impact/v1.0/YYYY-MM-DD.parquet  # demo 过渡
03_Factors/01_Shadow/ofi_expectation_gap/v1.0/YYYY-MM-DD.parquet
04_Evaluation/ofi_expectation_gap/summary/YYYY-MM-DD.parquet
99_Registry/events/{run_id}.parquet
```

其中日频 raw 和日频 derived parquet 是为了本地 e2e 可运行保留的过渡实现，不是生产
数据契约。
