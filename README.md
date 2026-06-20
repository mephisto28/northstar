# Northstar

Northstar 是一套面向中高频量化研究的 Python 项目。当前代码已经落地一条本地 parquet 数据流：合成行情 fixture、日频派生数据、分钟级因子、IC 评估摘要和 append-only registry 事件。

项目的长期契约维护在 `docs/core-design/`，顶层原则见 `docs/architecture.md`。README 只描述当前仓库里可以直接使用和验证的内容。

## Quick Start

```bash
uv sync --extra dev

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

运行后会在 `$NORTHSTAR_DATA_ROOT` 下看到：

```text
01_Raw/03_Intraday/1m/quotation/YYYY-MM-DD.parquet
01_Raw/01_Daily/quotation/YYYY-MM-DD.parquet
02_Derived/stock__1d__ofi_impact/v1.0/YYYY-MM-DD.parquet
03_Factors/01_Shadow/ofi_expectation_gap/v1.0/YYYY-MM-DD.parquet
04_Evaluation/ofi_expectation_gap/summary/YYYY-MM-DD.parquet
99_Registry/events/<run_id>.parquet
```

派生数据和因子产物由 runner 写入 `content_hash`、`input_hashes`、`code_version`、`runner_id` 等 parquet schema metadata。registry 事件记录 manifest 注册和每次运行结果。

## Repository Layout

| Path | Contents |
|---|---|
| `src/northstar/core/` | 领域模型、交易日历、时间轴、Universe、`DensePanel` / `DailyWindow` / `DailyRow` |
| `src/northstar/data/` | schema registry、`DataRequest`、`DataLoader` Protocol、storage/write metadata Protocol、校验 |
| `src/northstar/derived/` | `@derived` 装饰器、runner、sink、`stock.1d.ofi_impact` 派生作业 |
| `src/northstar/factors/` | `@factor` 装饰器、依赖声明、输出定义、`ofi_expectation_gap` 因子 |
| `src/northstar/context/` | 因子依赖求解、daily window 缓存、`as_of` 对齐和参数绑定 |
| `src/northstar/execution/` | `BatchRunner`、通用 pipeline、clock、data source |
| `src/northstar/evaluation/` | `FactorPanel`、Pearson/Spearman IC、daily summary |
| `src/northstar/registry/` | manifest、content hash、append-only parquet event writer/query |
| `src/northstar/observability/` | loguru 结构化日志配置 |
| `adapters/storage/` | 本地 parquet loader、factor/derived sink、标准数据路径 |
| `apps/batch/` | `derive`、`run_factor`、`evaluate` 三个批处理 CLI |
| `apps/devtools/` | fixture 生成、依赖方向检查、replay 入口 |
| `docs/` | 架构、模块契约、schema 说明、质量标准和执行计划 |
| `tests/` | 单元测试和端到端测试 |

## Stable Boundaries

- `src/northstar/` 是业务内核，不 import `adapters/` 或 `apps/`。
- I/O、文件路径、parquet 读写和外部系统适配放在 `adapters/` 或 `apps/`。
- 数据读取统一走 `DataLoader.load(DataRequest)`。
- 写盘统一走 storage/sink Protocol，由 `apps/_bootstrap.py` 注入具体实现。
- 核心计算使用 `DensePanel`、`DailyWindow`、`DailyRow` 等结构，pandas 不进入 `src/northstar/`。
- 日历和日内时间网格由 `core.Calendar` / `TimeAxis` 生成。
- 因子和派生作业都必须显式声明 name、version、依赖和输出。

## Verification

```bash
uv run pytest -q
uv run python apps/devtools/check_deps.py
```

`check_deps.py` 会扫描 `src/northstar/`，确保核心层没有依赖 adapter 层。
