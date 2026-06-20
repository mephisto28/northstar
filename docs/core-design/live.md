# 实时交易

`src/northstar/live/` 是把研究阶段的因子 / 模型放到真实行情上的运行时。架构上与 `backtest/` 对偶：`Clock`、`DataSource`、`MarketModel` 换成实时实现，其他流程不变。

## 设计原则

- live 与 backtest 共享 `execution/` 的 `Pipeline` 与 `Clock` 抽象。任何在 backtest 跑得通的策略必须能在 live 跑（除非显式声明 backtest-only）。
- live 的核心新增物是行情消费、订单执行、风控前置；这些都是 Protocol，具体实现进 `adapters/feed/` 与 `adapters/broker/`。
- 风控前置（pre-trade）必须在订单出系统前执行；不允许"先发再撤"。
- 任何状态都可序列化、可恢复；进程重启后能从上次 checkpoint 继续。

## 行情 feed

```python
class Feed(Protocol):
    name: str
    def subscribe(self, instruments: tuple[str, ...]) -> Iterator[TickEvent]: ...

@dataclass(frozen=True, slots=True)
class TickEvent:
    ts: datetime
    instrument: str
    payload: Mapping[str, Any]    # 报价 / 深度 / 成交
```

具体实现进 `adapters/feed/`（WebSocket、TCP、共享内存）。`live/` 内只定义 Protocol 与中间层。

## 共享内存中间层

为支持多个消费者（特征计算、监控、风控），feed 数据先写共享内存 ring buffer，下游各自按 cursor 推进。`core/shared_memory.py` 提供原语；live 仅声明 schema。

约定：

- 共享内存仅作"最近窗口"缓存，不做永久持久化。
- 持久化由独立 sink 作业（`apps/live/persist_*.py`）异步落盘。

## 在线 ContextBuilder

live 复用 `ContextBuilder`，但 `DataSource` 改为：

- 历史 daily 窗口：仍走磁盘 `DataLoader`，开盘前预热加载。
- 当日 intraday：来自 feed 的 ring buffer 视图，cursor 推进。
- 派生数据：当日内派生（如累计 OFI）由 `LiveDerivedRollup` 维护内存中。

`InMemoryDerivedSink` 复用，避免读盘。

## 因子在线推进

factor 必须声明 `streaming=StreamingPolicy(state_cls=...)` 才能上线。runner 在每个 tick / bar 切片到来时调用 factor 的 `step(state, slice)`。

> 没有 streaming 声明的因子只能跑 batch / backtest。

## 订单与风控

```python
class RiskGuard(Protocol):
    def check(self, *, orders: Orders, state: AccountState, snapshot: MarketSnapshot) -> RiskDecision: ...

class BrokerAdapter(Protocol):
    name: str
    def send(self, orders: Orders) -> tuple[OrderAck, ...]: ...
    def cancel(self, order_ids: tuple[str, ...]) -> tuple[CancelAck, ...]: ...
    def positions(self) -> AccountState: ...
```

约束：

- 任何订单先经过本地 `RiskGuard`，再经 broker 自带风控；前者负责系统级（敞口、换手），后者交易所级（涨跌停、可借券）。
- broker adapter 实现位于 `adapters/broker/`；live 模块只接 Protocol。
- 所有订单事件落 `live/journal/{date}.parquet`（事件溯源），用于 P&L 复盘。

## 状态持久化

- 因子 state、portfolio state、risk state 每若干秒序列化到 `live/state/{component}.snapshot`。
- 重启时按最新 snapshot 恢复，再 replay journal 中未结算事件。
- 不允许有不能序列化的可变状态出现在 live 模块。

## 监控

- 每个 step 写一条结构化日志，字段见 `observability.md`。
- 关键指标：feed 滞后、step 处理耗时、订单往返延迟、风控拒绝数、当日 P&L。
- failure 触发 alarms：feed 心跳超时、broker 心跳超时、连续 step 失败、风控异常拒单率。

## 与 backtest 的对偶

- `MarketModel` 与 `BrokerAdapter` 在订单语义上等价。
- `Clock` 切换：`HistoricalClock` ↔ `WallClock`。
- 任何策略要发布到 live，必须先在 backtest 与 paper trading 通过同样的 spec 跑过。

## 安全约束

- 不允许在 `live/` 里写硬编码账户、密钥、URL；通过 `apps/live/config.py` 注入。
- 不允许跨进程共享非只读引用，除共享内存以外。
- 重大订单（金额阈值以上）需要二次确认 hook。

## 测试要求

- factor batch vs streaming 等价测试。
- 重启恢复后 journal replay 完全等价。
- 风控拒单路径覆盖。
- 模拟 feed 断流的恢复行为。

## 与其他模块的边界

- 不 import `backtest/`；通过 `execution/` 抽象共享代码。
- 不 import `adapters/broker/` 或 `adapters/feed/`；通过 Protocol 与启动期注入。
