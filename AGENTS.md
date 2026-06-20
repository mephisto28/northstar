# AGENTS.md — Northstar 项目协作入口

本文件只作为项目地图和协作入口。具体架构、模块契约、质量标准和阶段性执行计划都放在 `docs/` 下维护。

## 项目定位

`northstar` 是一套面向中高频量化研究的 Python 项目，核心目标是把日内行情、历史日频窗口、派生数据、因子计算、评估与 lineage 记录串成可复现的数据流。

当前仓库已经有一条可运行的本地 parquet 链路：生成合成行情 fixture，回填 `stock.1d.ofi_impact` 派生数据，运行 `ofi_expectation_gap` 因子，并输出 IC 评估摘要。写代码或改文档前，先区分“当前代码已经落地的事实”和 `docs/core-design/` 中描述的长期契约。

## 技术栈

- Python 3.11+
- uv (`pyproject.toml` + `uv.lock`)
- numpy, pyarrow, polars
- pytest, mypy, ruff 作为开发工具
- 本地 parquet 是当前落地的存储适配；其他外围系统按设计文档推进

## 代码地图

- `src/northstar/`: 业务内核，不允许依赖 `adapters/` 或 `apps/`
  - `core/`: `DatasetKey`, `Frequency`, `Calendar`, `TimeAxis`, `Universe`, `DensePanel`, `DailyWindow`, `DailyRow`
  - `data/`: `SchemaRegistry`, demo schemas, `DataRequest`, `DataLoader` / storage / write metadata Protocol, schema validation
  - `derived/`: `@derived` 装饰器、`DerivedRunner`、`DerivedSink`、`stock.1d.ofi_impact` 示例派生作业
  - `factors/`: `@factor` 装饰器、依赖声明、输出定义、`ofi_expectation_gap` 示例因子
  - `context/`: 依赖求解、daily window 缓存、`as_of` 对齐、compute 参数绑定
  - `execution/`: `BatchRunner`、通用 `Pipeline`、`Clock`、`DataSource`
  - `evaluation/`: `FactorPanel`、Pearson/Spearman IC、daily summary
  - `registry/`: manifest、content hash、append-only parquet event writer/query
  - `observability/`: loguru 结构化日志入口
  - `backtest/`, `live/`, `modeling/`: 目录已出现，当前源码较少，按设计文档谨慎推进
- `adapters/`: 外部系统适配
  - `storage/pathing.py`: `DataRoot` 与标准磁盘路径
  - `storage/parquet.py`: parquet `DataLoader`、factor/derived sink、文件 hash
- `apps/`: 进程入口和本地工具
  - `_bootstrap.py`: schema、calendar、loader、sink、registry writer 的统一组装
  - `batch/derive.py`: 回填派生数据
  - `batch/run_factor.py`: 批量运行因子
  - `batch/evaluate.py`: 读取 shadow 因子产物并写评估摘要
  - `devtools/seed_fixtures.py`: 生成合成 minute/daily parquet fixture
  - `devtools/check_deps.py`: 检查 `src/northstar` 不依赖 `adapters`
  - `devtools/replay.py`: replay 入口占位
- `tests/`: core/data/derived/factors/context/execution/evaluation/registry/e2e 测试
- `docs/`: 架构、模块契约、schema 说明、质量标准和执行计划

## 文档入口

- [docs/index.md](docs/index.md): 文档目录总览
- [docs/architecture.md](docs/architecture.md): 项目定位、分层、总原则和硬约束
- [docs/core-design/domain.md](docs/core-design/domain.md): 领域模型与面板容器
- [docs/core-design/data-contract.md](docs/core-design/data-contract.md): schema、request、loader 契约
- [docs/core-design/storage.md](docs/core-design/storage.md): 数据目录与存储命名规则
- [docs/core-design/derived.md](docs/core-design/derived.md): 派生作业契约
- [docs/core-design/factor.md](docs/core-design/factor.md): 因子声明、依赖和输出契约
- [docs/core-design/context.md](docs/core-design/context.md): 依赖求解和参数注入
- [docs/core-design/execution.md](docs/core-design/execution.md): runner、pipeline、clock、data source
- [docs/core-design/evaluation.md](docs/core-design/evaluation.md): 因子评估输入输出
- [docs/core-design/registry.md](docs/core-design/registry.md): manifest、事件日志、lineage
- [docs/core-design/observability.md](docs/core-design/observability.md): 日志、指标和 tracing 钩子
- [docs/quality_score.md](docs/quality_score.md): 每次交付前的质量评分标准

## 常用命令

```bash
uv sync --extra dev
uv run pytest -q
uv run python apps/devtools/check_deps.py
```

本地端到端链路：

```bash
export NORTHSTAR_DATA_ROOT=/tmp/northstar-demo

uv run python apps/devtools/seed_fixtures.py \
    --start 2024-01-02 --end 2024-04-30

uv run python apps/batch/derive.py \
    --name stock.1d.ofi_impact --version 1.0 \
    --start 2024-01-02 --end 2024-04-30

uv run python apps/batch/run_factor.py \
    --name ofi_expectation_gap --version 1.0 \
    --start 2024-04-01 --end 2024-04-30

uv run python apps/batch/evaluate.py \
    --factor ofi_expectation_gap --version 1.0 \
    --start 2024-04-01 --end 2024-04-30
```

## 开发硬约束

- `src/northstar/` 下不得依赖 `adapters/` 或 `apps/`。
- 具体 I/O、网络、数据库、文件路径和外部协议放在 `adapters/` 或 `apps/`。
- 进程内面板优先使用 `DensePanel` / `DailyWindow` / `DailyRow`，不要在核心层引入临时表结构。
- 数据访问走 `DataLoader.load(DataRequest)`；写盘动作走 sink 或 storage Protocol。
- 新增 dataset 或字段时先补 schema，再补 loader/sink/runner 侧测试。
- 新增因子或派生作业时必须显式声明 name、version、inputs/outputs，并保持 compute 参数与依赖 binding 一致。
- 改动前先读对应 `docs/core-design/` 文档；如果文档和代码不一致，先说明差异，再做小范围的一致改动。
- 提交前按 [docs/quality_score.md](docs/quality_score.md) 自查，至少运行与改动范围匹配的测试和依赖方向检查。
