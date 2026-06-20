# 存储与磁盘布局

`adapters/storage/` 负责具体存储介质适配，本文档定义磁盘布局与命名规则。所有 loader 实现都遵循同一目录约束，便于在不同环境（本地、SSD、对象存储）之间迁移。

## 数据根目录

默认 `${NORTHSTAR_DATA_ROOT}`，未设置时为 `/mnt/nvme03/northstar`。可在 `apps/` 的入口脚本覆盖；`src/` 内部不允许硬编码路径。

## 顶层布局

```
{data_root}/
├── 00_External/                                  # 外部/旧系统文件，只读
├── 01_Raw/                                       # 原始数据
│   ├── 01_Daily/{dataset}/{date}.parquet         # 日频原始
│   ├── 02_Tick/{dataset}/{date}.parquet          # tick 原始
│   └── 03_Intraday/{freq}/{dataset}/{date}.parquet
├── 02_Derived/                                   # tick→daily / tick→intraday 派生
│   └── {namespace}/v{version}/{date}.parquet
├── 03_Factors/                                   # 因子产物
│   ├── 01_Shadow/{factor_name}/v{version}/{date}.parquet
│   └── 02_Production/{factor_name}/v{version}/{date}.parquet
├── 04_Evaluation/                                # 评估产物
│   └── {factor_name}/{report_type}/{date}.parquet
├── 05_Modeling/                                  # 模型与训练样本
│   ├── 01_Samples/{dataset}/{date}.parquet
│   └── 03_Checkpoints/{model_name}/v{version}/...
├── 06_Backtest/                                  # 回测结果
│   └── {run_id}/{kind}.parquet
├── 10_Live/                                      # 实时链路落盘或缓存
└── 99_Registry/                                  # 注册中心
    ├── events/                                   # append-only per-run parquet
    └── views/                                    # DuckDB 视图缓存
```

## 命名规则

- 日期文件统一 `YYYY-MM-DD.parquet`。禁止 `YYYYmmdd` 与日期混用。
- 版本目录统一 `v{semver_minor}`，例如 `v1.0`、`v2.1`。content_hash 不进目录名，进文件元数据。
- 命名空间 `<entity>.<frequency>.<dataset>` 在磁盘上反映为 `{entity}__{frequency}__{dataset}` 目录段（用 `__` 替代 `.`，避免和扩展名冲突）。
- shadow 因子单独目录，避免误入训练池。

## 派生数据写盘

每天写一次、读多次。约束：

- 输出必须按 `instrument` 排序，便于按列裁剪。
- parquet 行组大小目标 64MB，便于谓词下推。
- 文件元数据写入：`content_hash`、`input_hashes`（每个输入文件 hash）、`generated_at`、`code_version`、`runner_id`。

## 因子写盘

每天一次，shape `(T, N)` 序列化为列式（每个 instrument 一列时间序列），或者 `(timestamp, instrument, value)` 长表，由 adapter 决定。约定：

- 因子文件必须只含单个 factor 的输出，避免多因子耦合更新。
- shadow 与 production 严格分目录；状态切换走 manifest，不在文件里携带状态字段。

## DuckDB 视图

`adapters/storage/duckdb.py` 维护一组只读视图：

- `vw_factor_runs(name, version, date, content_hash, status, duration_ms, output_path)`
- `vw_derived_runs(namespace, version, date, content_hash, output_path)`
- `vw_lineage(factor_name, version, derived_namespace, derived_version)`
- `vw_coverage(factor_name, version, first_date, last_date, n_dates)`

视图直接 SELECT `99_Registry/events/*.parquet`，无独立物化。删除事件按 append 一条 `event_type='void'` 实现，永不修改历史。

## 读写隔离

- `adapters/storage/*` 不允许在 `load()` 内部触发 `save()`。
- backfill 走 runner 触发；loader 不主动重算。
- 写盘必须原子：先写 `.tmp` 再 rename；adapter 实现统一封装。

## 性能预期

- 日内单 parquet 读取目标 < 100ms / 文件，列裁剪与谓词下推必须开启。
- 写盘吞吐目标 > 200MB/s（本地 NVMe）。
- DuckDB 视图查询目标 < 200ms（一万行事件量级）。

不达标时记技术债，不放过测试。

## 介质适配清单

- `parquet.py`：本地与对象存储 parquet。默认选项。
- `duckdb.py`：DuckDB 视图与轻量 OLAP 查询。
- `clickhouse.py`：日频面板写入与跨集群读取（可选）。
- 其他介质（Redis、共享内存）按需进入 `adapters/feed/`，不放 storage。

## 与上层的边界

- `src/` 引用磁盘时通过 `DataLoader` Protocol；从不感知路径。
- adapter 启动时在 `apps/` 通过依赖注入登记到 `LoaderRegistry`。
- 路径解析与版本选择策略集中在 `adapters/storage/pathing.py`，禁止散落。
