# Northstar 架构总览

Northstar 是一套面向中高频量化的因子挖掘与交易研究系统，定位是让 AI 担任因子代码作者、人类做 orchestrator。核心计算契约是 `f = F.compute(当日日内 panel, 历史日频窗口)`。日内数据巨大，运行时仅装载单日全市场日内数据(比如1min频)；为了让因子拿到丰富的历史信息，先离线把 tick 聚合到日频字段，再让因子按窗口声明引用这些字段。

本文是项目最高层的规范。各模块的详细契约见 `core-design/` 下的同名文档。其他文档不要重复在此规定的内容。

## 分层与依赖

```
apps        进程入口、CLI、调度
adapters    parquet/duckdb/clickhouse/broker/feed 等具体实现
src/northstar/*    业务内核
src/northstar/core 领域模型、面板容器、时间轴
```

依赖方向必须自外向内。`src/northstar/` 内部任何模块都不允许 import `adapters/`。所有 I/O、网络、数据库、外部协议落在 `adapters/` 或 `apps/`。

## 九条总原则

1. **计算面板单一入口**：因子、派生、评估的计算参数统一使用 `PanelBlockDense(data, ts, instruments, freq, tz)`。pandas `PanelBlockIndexed` 只用于 parquet / ClickHouse 等 IO 边缘和诊断，进入计算前必须显式 densify。
2. **统一 Computation 协议**：因子 (`@factor`) 与派生作业 (`@derived`) 共享相同的协议（声明输入、输出、版本、`compute`）。但生命周期不同，因此 registry 与 runner 各自独立。
3. **装饰器绑定显式参数**：依赖在装饰器里声明，运行时由 `ContextBuilder` 把窗口数据作为命名参数注入到 `compute`。不允许 compute 内部再去查找未声明字段。
4. **依赖分组、版本锁定、注册期成环检查**：`needs_daily` 只能引用已注册派生字段；`needs_factor` 只能引用其他因子；`needs_intraday` 引用原始或派生的日内数据。版本必须显式约束，不允许浮动 latest。注册期建 DAG 并拒绝成环。
5. **批/流同源 compute**：把 compute 写成 `(state, slice) -> column` 的形式，batch 与 live runner 共享一段计算代码，只在 runner 边界注入 `Clock` 与 `DataSource`。
6. **registry 记录物化事件和 artifact URI**：因子/派生定义随代码进 git；registry 仅记录"物化事件"、输入输出 URI 和可复现元数据。当前本地实现可用 append-only parquet，生产可迁移到数据库事件表。
7. **AI 工作流四道闸门**：黄金哈希 dry-run、成本预估、lookback 覆盖断言、shadow-run 窗口。新因子先 shadow 运行 N 天后才进入模型训练池。
8. **可复现五件事预先固化**：content hash 基于 AST 与依赖锁定集；Numba 默认禁并行（显式开启 `deterministic` 时才允许）；RNG 由 `(name, version, date)` 派生；时间轴携带 `(tz, session_def, freq)` 三元组；运行时每个输入 artifact 的 URI、文件 hash 或数据库 checksum 写入产物元数据。
9. **可观测性硬性约束**：所有 runner 必须输出结构化日志、覆盖率/耗时/缺失率指标、失败事件落地。具体字段见 `observability.md`。

## 目录约束

```
northstar/
├── docs/
│   ├── architecture.md            ← 本文档
│   ├── index.md
│   └── core-design/               ← 各模块详细设计
├── src/northstar/
│   ├── core/                      ← 领域模型、PanelBlockDense、Calendar、TimeAxis
│   ├── data/                      ← schema registry、DataRequest、DataLoader Protocol
│   ├── derived/                   ← tick→daily 派生作业基础设施
│   ├── factors/                   ← Factor 协议、DSL 糖、注册装饰器
│   ├── context/                   ← ContextBuilder、daily 缓存、依赖求解
│   ├── execution/                 ← Pipeline、batch/live runner、scheduler
│   ├── evaluation/                ← IC、中性化、分组测试、报告
│   ├── modeling/                  ← 训练样本、objective、trainer
│   ├── backtest/                  ← 模拟与回测
│   ├── live/                      ← 行情消费、风控、broker 适配
│   ├── registry/                  ← manifest、lineage、运行历史
│   └── observability/             ← logging、metrics、tracing
├── adapters/
├── apps/
├── tests/
└── pyproject.toml
```

## 技术栈

- Python 3.12+，uv 管理。
- numpy, numba, pyarrow, polars, duckdb, loguru 为核心运行时；pandas 仅出现在评估报告与 IO 边缘。
- FastAPI / Vite / React 作为外围展示与控制台（按需引入，不影响核心）。

## 顶层 Computation 协议

```python
class Computation(Protocol):
    name: str
    version: str
    content_hash: str
    inputs: tuple[Dep, ...]
    outputs: tuple[Output, ...]
    deterministic: bool
    def compute(self, **bindings) -> Any: ...
```

`Dep` 与 `Output` 的子类型见 `core-design/factor.md` 与 `core-design/derived.md`。

## 硬约束清单

- `src/northstar/` 不得 import `adapters/`，CI 通过 import-linter 强制。
- 任何新增模块必须先在 `core-design/<name>.md` 写一份核心设计（<150 行），再落代码。
- 所有 `Computation` 必须有 `version` 与 `content_hash`；缺一不允许注册。
- 计算密集路径必须走 numpy / numba / polars；禁止 pandas `groupby.apply` 出现在 `src/`。
- 时间相关代码必须经过 `TimeAxis`，不允许在模块里散落 `tz_localize`。
- 任何写入动作必须经过 `adapters/storage/` 的 sink 或数据库 adapter，不允许在 `src/` 里出现裸文件写入或 SQL 写入。

## 外部链接

- 文档地图：`index.md`
- 模块详细设计：`core-design/`
