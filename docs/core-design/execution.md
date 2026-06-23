# 执行框架

`src/northstar/execution/` 提供把"计算 + 数据 + 时间"串成可运行作业的基础设施。batch 与 live 共享同一套 Pipeline；区别只在 `Clock` 与 `DataSource` 的实现。

## Pipeline 与节点

```python
@dataclass(frozen=True, slots=True)
class PipelineRecord:
    key: date | datetime
    payloads: Mapping[str, Any]
    meta: Mapping[str, Any]

class SourceNode(Protocol):
    name: str
    def iter_records(self) -> Iterator[PipelineRecord]: ...

class ExecutionNode(Protocol):
    name: str
    def execute(self, record: PipelineRecord) -> PipelineRecord: ...

class Pipeline:
    def __init__(self, *, source: SourceNode, nodes: Sequence[ExecutionNode]): ...
    def run(self, *, limit: int | None = None, fail_fast: bool = True) -> tuple[StepResult, ...]: ...
```

约定：

- record 是单步内传递的载体，payloads 不可变，新节点用 `with_payload` 构造下游记录。
- 节点之间不允许共享可变状态；并发安全靠不可变记录与显式 `Clock`。
- runner 在每步之间释放大对象、可选 `gc.collect`、可选 `malloc_trim`。

## Clock 与 DataSource

```python
class Clock(Protocol):
    def now(self) -> datetime: ...
    def steps(self) -> Iterator[datetime]: ...

class DataSource(Protocol):
    def load_intraday(self, key: DatasetKey, *, at: datetime) -> PanelBlockDense: ...
    def stream(self, key: DatasetKey) -> Iterator[PanelBlockDense]: ...
```

- batch：`HistoricalClock`（按交易日 / 按 bar 推进） + `LoaderDataSource`（基于 `DataLoader`）。
- live：`WallClock` + `FeedDataSource`（基于 `adapters/feed/`）。
- backtest：`HistoricalClock` + `LoaderDataSource`，但 wrap 一个 `LookaheadGuard` 中间件，禁止 compute 访问超过 `clock.now()` 的数据。

## Runner 实现

```python
class BatchRunner:
    def __init__(self, *, pipeline: Pipeline, context_builder: ContextBuilder, clock: Clock, source: DataSource): ...
    def run_factor(self, factor: FactorManifest, *, start, end, universe) -> tuple[StepResult, ...]: ...
    def run_derived(self, derived: DerivedManifest, *, start, end) -> tuple[StepResult, ...]: ...

class LiveRunner:
    def __init__(self, *, factor: FactorManifest, clock: Clock, source: DataSource, state: Any | None): ...
    def step(self, slice: IntradaySlice) -> np.ndarray: ...
```

约定：

- batch 与 live 在 compute 上等价（参考 factor.md 的 streaming 协议）；CI 必须有 batch/live 输出一致性测试。
- live 持有 `state`，由 factor 声明 `state_cls`；runner 负责初始化与持久化。

## 执行模式

`BatchRunner` 支持三种模式：

- `serial`：单进程顺序，开发与小批量首选。
- `thread`：IO 并发装载，compute 仍单进程。
- `process`：跨进程并行，每进程独立 loader、独立缓存。

模式由 `RunSpec.execution_mode` 决定，CLI 透传。

## 错误与重试

- 单日失败：写 `step_failed` 事件，记录 record.key、异常、duration。
- batch 默认 `fail_fast=True`；设 `--keep-going` 时收集全部失败后再退出非零码。
- 不在框架里做自动重试；重试由 CLI / orchestrator 决定。

## 资源管理

- 每步结束后 `record.release()` 清空 payload 引用。
- 大型 IO 路径（tick parquet）在 loader 内部 mmap；out-of-scope 后由 GC 回收。
- 进程池子进程加 `max_tasks_per_child=1` 防止 numba 缓存堆积。

## 调度

执行框架不内置 cron/airflow；`apps/batch/dispatcher.py` 是入口，调度策略由部署环境决定。框架仅暴露幂等的 CLI；`registry.md` 描述如何让外部调度器查询"还有哪天没算"。

## 测试要求

- pipeline run 的成功 / 失败 / 中断三条路径。
- batch / live 输出一致性（黄金测试）。
- 三种执行模式跑同一作业结果一致。
- `LookaheadGuard` 触发场景。

## 与其他模块的边界

- 不允许 import `adapters/`；通过 Protocol 与 `LoaderRegistry` 解耦。
- 不允许 runner 内部触发 derived backfill；如果需要，写一条 `backfill_required` 事件并退出，由 `apps/` 决定下一步。
- 不允许在 runner 里写 evaluation 报告；evaluation 是独立 pipeline。
