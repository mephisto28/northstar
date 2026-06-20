# 因子

`src/northstar/factors/` 定义因子的声明、注册与计算契约。因子是"消费 panel 与窗口，产出对齐的截面数值"的纯函数。AI 在这里写代码。

## 设计目标

- 因子以 **Python 函数** 为主，依赖通过 **装饰器** 显式声明。
- DSL 是糖：可选语法层，底层仍编译成同一份函数 + 依赖元数据。
- 装饰器在注册期完成依赖求解、版本锁定、成环检查、content_hash 计算。

## @factor 装饰器

```python
@factor(
    name="ofi_expectation_gap",
    version="1.0",
    output=FactorOutput(
        key=DatasetKey("stock.1m.ofi_gap"),
        dtype="float64",
        shape="(T, N)",
    ),
    needs_intraday=[IntradayDep("stock.tick.tick")],
    needs_daily=[
        DailyDep("stock.1d.ofi_impact.expected", window=20),
        DailyDep("stock.1d.ofi_impact.realized", window=20),
    ],
    needs_factor=[],                       # 可选
    deterministic=True,
    notes="OFI 预期与实际差",
)
def ofi_expectation_gap(
    tick: IntradayPanel,                   # (T, N), 单字段或多字段
    expected: DailyWindow,                 # (20, N)
    realized: DailyWindow,                 # (20, N)
    *, axis: TimeAxis, universe: Universe,
) -> np.ndarray:                           # (T, N)
    ...
```

约束：

- compute 的位置参数顺序由装饰器解析 `needs_*` 推出，参数名必须与 dep 的 binding name 一致。
- 所有命名 kwargs（`axis`、`universe`、可选 `state`）由 runner 注入；compute 不允许默认值。
- 返回 shape 必须等于 `output.shape` 声明，由 runner 在写盘前断言。

## 依赖类型

```python
@dataclass(frozen=True, slots=True)
class IntradayDep:
    key: DatasetKey                   # namespace
    fields: tuple[str, ...] | None = None
    binding: str | None = None        # 默认取 dataset 名

@dataclass(frozen=True, slots=True)
class DailyDep:
    key: DatasetKey                   # 必须指向 derived 数据集字段或子集
    window: int                       # >=1; 等于 1 表示仅 t-1
    fields: tuple[str, ...] | None = None
    binding: str | None = None

@dataclass(frozen=True, slots=True)
class FactorDep:
    name: str                         # 其他 factor 的 name
    version: str                      # 显式约束，如 ">=1.0,<2"
    window: int = 1
    binding: str | None = None
```

`FactorDep` 引用其他因子产物（已落盘）。禁止环。禁止 floating `version="latest"`。

## 流式 compute（可选）

为支持 backtest 与 live，runner 可调用因子的可选 `online_compute`：

```python
@factor(... streaming=StreamingPolicy(state_cls=OFIState))
def ofi_expectation_gap(...): ...

@ofi_expectation_gap.streaming
def step(state: OFIState, slice: IntradaySlice) -> np.ndarray: ...
```

声明 streaming 后，runner 既可批量调用 `compute`（一次性返回 (T, N)），也可按时间切片调用 `step`。两者必须返回**逐点等价**结果（CI 用确定性测试比对）。

## DSL 糖

`factors/dsl.py` 提供与 Python 函数等价的声明式语法：

```python
expr = ts_mean(Ref("stock.1d.ofi_impact.expected"), window=20)
spec = factor_from_expr("ofi_expectation_gap_v0", expr, version="0.1")
```

DSL 仅为快速原型；底层编译成 Python 函数 + 同样的依赖元数据。不允许在 DSL 表达式里直接做 I/O 或随机数。

## 注册流程

1. 装饰器解析参数 → 生成 `FactorManifest`。
2. 校验：
   - DatasetKey 与 schema 匹配
   - `needs_daily.key` 指向 derived 命名空间
   - `needs_factor` 不形成环（注册期 DAG 检查）
   - `version` 与已有版本不冲突（允许同 name 多版本并存）
3. content_hash = hash(规范化 AST + 依赖锁定集 + version)。
4. 写入内存 registry；CI 阶段同时写入 `registry/events.parquet`（type=`registered`）。
5. AI 工作流闸门（见 `ai-workflow.md`）随后触发。

## 形状与对齐

- `IntradayPanel` 与输出对齐到当日 TimeAxis；W 行的 `DailyWindow` 对齐到 t-W..t-1 交易日。
- 当数据不足以满足 `window` 时，runner 不调用 compute，写一条 `skipped_insufficient_lookback` 事件。

## 错误处理

- compute 抛异常 → runner 标记该日失败、写事件、不写产物。
- 形状不匹配 → runner 写 `shape_violation` 事件并停止。
- NaN 比例超过 schema 警戒线 → 写 `quality_warning`，仍写盘但状态置 `quarantine`。

## 测试要求

- 形状、dtype、对齐的契约测试。
- compute 与 streaming `step` 等价测试（如有 streaming）。
- 重复运行 content_hash、output hash 完全一致。
- 跨日 backfill 与单日 incremental 等价。
