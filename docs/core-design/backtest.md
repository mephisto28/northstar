# 回测

`src/northstar/backtest/` 是把"信号 + 撮合 + 资金账户 + 风控"串成历史复现的引擎。架构上是 `BatchRunner` 的特化，重用 `execution/` 与 `evaluation/` 的所有抽象。

## 设计原则

- 不另起一条数据通路。回测的输入与生产 inference 等价：模型/因子的产物 + 行情。
- `Clock` 决定时间推进、`DataSource` 决定可见信息；`LookaheadGuard` 强制不可越界。
- 撮合、滑点、税费、组合约束都是可替换 Protocol；测试与产品迭代不改主干。
- 回测产物可被 `evaluation/` 直接消费，便于跨策略比较。

## 顶层结构

```python
@dataclass(frozen=True, slots=True)
class BacktestSpec:
    run_id: str
    start: date
    end: date
    universe: UniverseRef
    signal: SignalSource                  # model / factor / blend
    portfolio: PortfolioSpec
    execution: ExecutionSpec
    market: MarketSpec                    # 撮合、滑点、税费
    risk: RiskSpec
    initial_cash: float
```

`BacktestEngine.run(spec)` 返回 `BacktestResult`，写入 `06_Backtest/{run_id}/...`。

## 信号源

```python
class SignalSource(Protocol):
    def signal(self, *, at: datetime, universe: Universe) -> Signal: ...

@dataclass(frozen=True, slots=True)
class Signal:
    score: np.ndarray            # (N,)
    confidence: np.ndarray | None
    meta: Mapping[str, Any]
```

实现包括：

- `FactorSignal`：直接用单因子产物。
- `ModelInferenceSignal`：用 ModelManifest 的推理输出。
- `BlendSignal`：在 spec 层加权。

## 组合构造

```python
class Portfolio(Protocol):
    def target(self, *, signal: Signal, state: AccountState) -> Targets: ...

@dataclass(frozen=True, slots=True)
class Targets:
    weights: np.ndarray           # 目标权重，sum=1（或 sum=0 多空）
    instruments: tuple[str, ...]
```

内置 Portfolio：

- `TopKEqual`：选信号 top-K，等权。
- `LongShortQuantile`：分位多空，多空对冲。
- `MeanVarianceConstrained`：风险预算下的优化。

## 撮合与市场

```python
class MarketModel(Protocol):
    def fill(self, *, orders: Orders, snapshot: MarketSnapshot) -> Fills: ...
```

实现：

- `T1ClosePrice`：T+1 收盘价撮合，最朴素。
- `VWAPSlippage`：按日内 VWAP 加滑点。
- `OrderBookSimulator`：基于 tick 撮合（耗资源，按需）。

`MarketSnapshot` 由 `DataSource` 在每个 clock step 提供，承载行情 + 成交量 + 涨跌停状态。

## 资金账户

```python
@dataclass
class AccountState:
    cash: float
    positions: Mapping[str, Position]
    nav: float
    realized_pnl: float
    unrealized_pnl: float

class AccountBook:
    def settle(self, fills: Fills, *, at: datetime) -> AccountState: ...
    def mark_to_market(self, snapshot: MarketSnapshot) -> AccountState: ...
```

`AccountBook` 必须支持 T+0 / T+1 结算、配股、分红、停牌等事件，事件源由 `DataLoader` 提供。

## 风控

```python
class RiskGuard(Protocol):
    def check(self, *, orders: Orders, state: AccountState) -> RiskDecision: ...
```

`RiskDecision` 可放行、缩量、拒绝。常用约束：单票上限、行业敞口、换手率上限、回撤熔断。

## 回测产物

写入 `06_Backtest/{run_id}/`：

- `nav.parquet`：日 NAV 与多个收益指标。
- `positions.parquet`：每日持仓快照。
- `trades.parquet`：成交明细。
- `attribution.parquet`：行业 / 风格收益归因。
- `summary.json`：年化收益、波动、Sharpe、最大回撤、换手率。

## 复用 evaluation

- 回测信号本身可视作"因子"，喂给 evaluation 计算 IC / 分组等。
- portfolio 收益与基准对比的工具放 `src/northstar/backtest/attribution.py`，纯函数。

## 与 live 的对偶

- `MarketModel` 与 live 的 `BrokerAdapter` 必须语义等价：相同 orders + 相同 snapshot 输出相同 fills 期望。
- `Clock` 切换：`HistoricalClock` 退场，`WallClock` 上场；其他不变。
- 任何不能在 live 中执行的策略约束（lookahead / 不可借券 / 不允许做多停牌）必须在 backtest 中也拒绝。

## 测试要求

- 简单 buy-and-hold 在不同 MarketModel 下的对照测试。
- LookaheadGuard 触发场景。
- 资金账户在分红 / 配股 / 停牌路径上的正确性。
- backtest 与 live 模拟链路对同一信号产生等价 trades 流。

## 与其他模块的边界

- 不允许 import `live/`；live 与 backtest 通过共享的 `execution/` 抽象解耦。
- 不允许写盘到 `03_Factors/` 或 `04_Evaluation/`；只写 `06_Backtest/{run_id}/`。
