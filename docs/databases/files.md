# 本地数据目录

本文档定义 Northstar 本地 parquet 数据资产的落盘目录。长期契约见
[`core-design/storage.md`](../core-design/storage.md)，这里描述当前项目采用的默认根目录、旧数据迁入方式和日常使用规则。

## 默认根目录

默认数据根目录：

```text
/mnt/nvme03/northstar/
```

运行时优先读取环境变量 `NORTHSTAR_DATA_ROOT`；CLI 入口也可以通过
`--data-root` 临时覆盖。`src/northstar/` 内部不允许硬编码任何磁盘路径。

```bash
export NORTHSTAR_DATA_ROOT=/mnt/nvme03/northstar
```

## 顶层目录

```text
{data_root}/
├── 00_External/
│   └── legacy_v1/
│       ├── 01_Daily/ohlca_1D_factors.parquet
│       └── 02_Tick/{YYYYmmdd}.parquet
├── 01_Raw/
│   ├── 01_Daily/{dataset}/{YYYY-MM-DD}.parquet
│   ├── 02_Tick/{dataset}/{YYYY-MM-DD}.parquet
│   └── 03_Intraday/{freq}/{dataset}/{YYYY-MM-DD}.parquet
├── 02_Derived/
│   └── {entity}__{frequency}__{dataset}/v{version}/{YYYY-MM-DD}.parquet
├── 03_Factors/
│   ├── 01_Shadow/{factor_name}/v{version}/{YYYY-MM-DD}.parquet
│   └── 02_Production/{factor_name}/v{version}/{YYYY-MM-DD}.parquet
├── 04_Evaluation/
│   └── {factor_name}/{report_type}/{YYYY-MM-DD}.parquet
├── 05_Modeling/
│   ├── 01_Samples/{dataset}/v{version}/{YYYY-MM-DD}.parquet
│   ├── 02_Features/{feature_set}/v{version}/{YYYY-MM-DD}.parquet
│   └── 03_Checkpoints/{model_name}/v{version}/...
├── 06_Backtest/
│   └── {run_id}/{kind}.parquet
├── 10_Live/
│   ├── 01_Intraday/{freq}/{dataset}/{YYYY-MM-DD}.parquet
│   └── 02_Factors/{factor_name}/v{version}/{YYYY-MM-DD}.parquet
└── 99_Registry/
    ├── events/{run_id}.parquet
    └── views/
```

## 旧数据迁入

旧项目的 `01_Formatted` 只作为初始数据来源，不作为新项目标准目录直接消费。
先原样放入 `00_External/legacy_v1/`，再通过导入脚本转成 `01_Raw/` 下的标准
schema、日期格式和字段命名。

```text
旧 01_Formatted/02_Tick/{YYYYmmdd}.parquet
-> 00_External/legacy_v1/02_Tick/{YYYYmmdd}.parquet
-> 01_Raw/02_Tick/quotation/{YYYY-MM-DD}.parquet
```

```text
旧 01_Formatted/01_Daily/ohlca_1D_factors.parquet
-> 00_External/legacy_v1/01_Daily/ohlca_1D_factors.parquet
-> 01_Raw/01_Daily/quotation/{YYYY-MM-DD}.parquet
```

如果旧日内数据是由 tick 聚合得来，导入后优先视为 `02_Derived/` 产物；如果是供应商直接提供的分钟行情，才写入 `01_Raw/03_Intraday/{freq}/quotation/`。

## 分层语义

- `00_External/`：外部或旧系统文件，只读保留，不参与 lineage。
- `01_Raw/`：经过字段、日期、schema 规范化后的原始输入。
- `02_Derived/`：由派生作业生成的可复用数据，例如 `stock.1d.ofi_impact`。
- `03_Factors/`：因子产物；新因子先写 `01_Shadow/`，晋升后再写 `02_Production/`。
- `04_Evaluation/`：因子评估摘要和明细，不反写 `03_Factors/`。
- `05_Modeling/`：训练样本、特征集和模型 checkpoint，只消费标准数据层。
- `06_Backtest/`：回测 run 产物，按 `run_id` 隔离。
- `10_Live/`：实时链路落盘或缓存，不污染离线数据层。
- `99_Registry/`：append-only 运行事件、manifest 事件和查询视图。

## 命名规则

- 日期文件统一 `YYYY-MM-DD.parquet`；旧 `YYYYmmdd` 只允许出现在 `00_External/`。
- 版本目录统一 `v{version}`，例如 `v1.0`、`v2.1`。
- 数据集名使用 `entity.frequency.dataset[.field]`，例如 `stock.1m.quotation.close`。
- 数据集目录段使用 `entity__frequency__dataset`，例如 `stock__1d__ofi_impact`。
- 每个 factor 文件只包含单个因子输出，避免多因子耦合更新。
- `content_hash`、`input_hashes`、`generated_at`、`code_version`、`runner_id` 写入 parquet metadata 或 registry 事件，不进入目录名。

## 当前落地样例

端到端 demo 跑完后，至少会出现：

```text
01_Raw/03_Intraday/1m/quotation/YYYY-MM-DD.parquet
01_Raw/01_Daily/quotation/YYYY-MM-DD.parquet
02_Derived/stock__1d__ofi_impact/v1.0/YYYY-MM-DD.parquet
03_Factors/01_Shadow/ofi_expectation_gap/v1.0/YYYY-MM-DD.parquet
04_Evaluation/ofi_expectation_gap/summary/YYYY-MM-DD.parquet
99_Registry/events/{run_id}.parquet
```

当前 parquet adapter 已落地 `01_Raw/01_Daily`、`01_Raw/02_Tick`、
`01_Raw/03_Intraday`、`02_Derived`、`03_Factors`、`04_Evaluation`
和 `99_Registry/events`。`05_Modeling`、`06_Backtest`、`10_Live`
按设计预留，等对应模块落地时再补 adapter。
