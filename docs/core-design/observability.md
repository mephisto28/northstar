# 可观测性

`src/northstar/observability/` 定义跨模块统一的日志、指标、tracing 与 failure 落地约定。所有 runner、loader、registry、live 模块必须遵循。

## 设计原则

- 日志结构化：JSON / loguru `bind` 字段；不允许 print。
- 指标分级：操作类（耗时、内存）、业务类（IC、覆盖率、缺失率）、外部类（feed 延迟、broker 延迟）。
- failure 必须落 registry 事件 + 日志；告警走外部系统（Prometheus / Alertmanager / 钉钉），通过 adapter 注入。
- 不允许 logger 阻塞主流程；所有写出走异步 sink。

## 日志字段标准

每条日志必含：

```
ts                 ISO8601 + tz
level              DEBUG | INFO | WARNING | ERROR
component          src 模块名（如 "factors.runner"）
event              动作命名（snake_case，如 "factor_step_ok"）
run_id             runner 全程唯一 id
manifest_kind      derived | factor | model | pipeline
manifest_name
manifest_version
date               物化目标日期（如适用）
duration_ms        步骤耗时
extra              结构化 dict
```

异常额外字段：`error_type`、`error_message`、`stack`（限制 2KB）。

## 指标

`MetricSink` Protocol：

```python
class MetricSink(Protocol):
    def emit(self, *, name: str, value: float, labels: Mapping[str, str], ts: datetime) -> None: ...
```

内置实现：

- `LoggingMetricSink`：把指标当日志输出，开发期用。
- `PrometheusMetricSink`：推 pushgateway 或暴露 HTTP endpoint（实现进 `adapters/observability/`）。

业务指标命名约定：

- `northstar.factor.duration_ms`，labels: name, version, date。
- `northstar.factor.coverage_ratio`，labels: name, version, date。
- `northstar.derived.duration_ms`，labels: namespace, version, date。
- `northstar.pipeline.step_failures_total`，labels: pipeline, node。
- `northstar.live.feed_latency_ms`，labels: feed_name, instrument。
- `northstar.live.order_latency_ms`，labels: broker, order_type。

## Tracing 钩子

`Tracer` Protocol，包装 OpenTelemetry：

```python
class Tracer(Protocol):
    @contextmanager
    def span(self, name: str, **attrs) -> Iterator[Span]: ...
```

强制 span：

- `pipeline.run` → 子 span `step.{node_name}`。
- `factor.compute`、`derived.compute`、`model.predict`。
- `loader.load`、`loader.save`。
- live：`feed.consume`、`risk.check`、`broker.send`。

链路 id 与 `run_id` 关联，便于跨进程聚合。

## Failure 落地

任何模块抛 `NorthstarError` 子类时统一处理：

- 写一条 ERROR 日志（含上述字段）。
- registry 写 `run_failed` 事件。
- 关键路径触发 `Alarm`：通过 `AlarmRouter` Protocol 把消息分发到外部通道。

`NorthstarError` 子类列表（不完全）：

- `DataContractError`
- `SchemaViolationError`
- `InsufficientLookbackError`
- `VersionResolutionError`
- `LookaheadViolationError`
- `RiskRejectError`
- `BrokerError`
- `FeedTimeoutError`

## 资源监控

runner 在每个 step 收集：

- 进程 RSS、最大 RSS、Python `tracemalloc` 增量。
- numba 编译耗时单独打点（一次性）。
- IO 字节数（loader 累计）。

数据写入 `northstar.runner.resource.*` 指标。

## 失败重放

- registry 每条 `run_failed` 事件附带最小可重放包：(manifest, date, input_hashes, error)。CLI `apps/replay.py` 可一键复现。
- 测试 fixture 自动从某条失败事件构造单元测试。

## 安全与脱敏

- 日志不允许出现密钥、token、broker 账户。所有敏感字段在 `apps/` 的入口做脱敏。
- live 模块的订单详情在 INFO 级别只记摘要；详情在 DEBUG 级别。

## 测试要求

- 所有 logger 在禁用 sink 时不抛异常。
- MetricSink 实现按 1k QPS 不阻塞主流程。
- 异常分类完备测试：每个 `NorthstarError` 子类都有对应 failure 路径覆盖。

## 与其他模块的边界

- `observability/` 只声明 Protocol 与基础 sink；具体外部系统在 `adapters/observability/`。
- 不允许业务模块持有 alarm 通道引用；通过 `AlarmRouter` 注入。
- 日志字段命名扩展走 PR 评审，禁止散落。
