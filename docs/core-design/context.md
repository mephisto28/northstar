# 因子计算上下文

`src/northstar/context/` 是连接"因子声明的依赖"与"实际 panel 数据"的中间层。它解析依赖、按需装载、做对齐、把命名参数注入 compute。

## ContextBuilder

```python
class ContextBuilder:
    def __init__(
        self,
        loader: DataLoader,
        sink: DerivedSink,
        registry: ComputationRegistry,
        calendar: Calendar,
        *, daily_cache_buffer_days: int = 20,
    ) -> None: ...

    def plan(self, factor: FactorManifest, *, date: date, universe: Universe) -> ContextPlan: ...
    def build(self, plan: ContextPlan) -> FactorContext: ...
```

`ContextPlan` 是不可变对象，描述这一日要装哪些数据、装多大窗口、对齐到哪个 TimeAxis、最终参数怎么绑定到 compute 形参。

## ContextPlan 内容

```python
@dataclass(frozen=True, slots=True)
class ContextPlan:
    factor: FactorManifest
    date: date
    universe: Universe
    axis: TimeAxis
    daily_requests: tuple[DailyRequestSpec, ...]
    intraday_requests: tuple[DataRequest, ...]
    factor_requests: tuple[DataRequest, ...]
    bindings: tuple[BindingSpec, ...]
```

`BindingSpec` 把每个 dep 映射到 compute 参数名与 numpy 切片表达式。

## 依赖求解步骤

1. **读取 manifest**：从 registry 拿到 factor 的全部依赖与版本约束。
2. **派生覆盖检查**：每个 `DailyDep` 计算 lookback 窗口 `[date - window, date - 1]` 是否在 `derived/` 中完整存在；不足 → fail-fast，附建议命令（`apps/batch/derive_*.py --backfill ...`）。
3. **版本解析**：`FactorDep` 的版本约束在 manifest 注册集合内求解，结果是唯一具体版本号；多解走最高 patch。
4. **universe 求交**：当日 universe 与所有 dep 的 instrument 集合求交，得到本次 compute 的 `Universe`。
5. **TimeAxis 求解**：以 intraday 的 axis 为基准；daily window 投影到 daily timestamp 序列，由 runner 在调用 compute 前重整成 `(W, N)` 切片。

## 数据装载与缓存

- intraday：按日装载，无跨日缓存。
- daily：跨多日因子运行时共享 `_DailyCache`：按 `namespace+fields` 合并 lookback 范围，单次 IO 装入 N+buffer 天，后续切片在内存完成。
- factor 依赖：与 daily 同策略，单独缓存，按 (name, version) 划分。

缓存条目按 LRU 控制内存上限；超限时丢弃最久未访问条目，runner 重新 IO。缓存策略仅在单进程内生效；跨进程不共享缓存。

## 对齐策略

- daily window 投影到 intraday timestamps 时使用 `as_of`：每个 intraday 时间点取 t-1 个交易日的 daily 值。具体方法由 `BindingSpec.align_method` 控制：`as_of`、`broadcast_session`、`first_bar` 等。
- 缺失值处理：
  - daily 中已有 NaN → 透传，让因子自己决定是否 fail（compute 可断言）。
  - 因为停牌等导致整 instrument 一天缺失 → 由 `universe` 求交时已剔除。

## 参数注入

runner 拿到 `FactorContext` 后按 manifest 的形参顺序调用 compute：

```python
result = factor.compute(
    tick=ctx.bind("tick"),
    expected=ctx.bind("expected"),
    realized=ctx.bind("realized"),
    axis=ctx.axis,
    universe=ctx.universe,
)
```

`ctx.bind(name)` 返回 numpy 视图（DailyWindow / IntradayPanel / FactorWindow）。视图都是只读，禁止 inplace 修改。

## 失败模式

- lookback 不足 → `InsufficientLookbackError`，runner 写事件并跳过。
- 版本冲突 → `VersionResolutionError`，注册期已防住；运行期再发生意味 manifest 不一致，立即 fail-fast。
- universe 求交后为空 → `EmptyUniverseError`，写事件并跳过。

## 测试要求

- 给定 manifest + date 能输出确定的 `ContextPlan`（黄金测试）。
- 缓存命中与缺失路径覆盖（含字段扩张、日期扩张）。
- 对齐方法的边界（首个 bar / 收盘 bar / 缺日）。
- daily/factor 依赖混合的 plan 序列。

## 与其他模块的边界

- 不允许 import `adapters/`；通过 `DataLoader` Protocol 调用。
- 不允许在 build 过程中触发 derived 的 backfill；仅 fail-fast 并附建议。backfill 由 `apps/` 层决定。
- 不暴露 pandas；所有视图统一为 numpy / PanelBlockDense 切片。
