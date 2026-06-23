# 派生作业（tick→daily / intraday）

`src/northstar/derived/` 是离线派生作业的基础设施。语义：把一日 tick 或日内数据聚合成日频字段，写入 `derived/` 目录，作为因子运行时的"历史窗口"输入。每天写一次、读多次。

## 设计目标

- AI 能用一个函数 + 装饰器声明一个派生字段组。
- 派生作业与因子共享同一 `Computation` 协议，但生命周期独立：写入版本化目录、registry 单独跟踪、回填策略不同。
- 不允许派生作业读取因子产物（避免因子→派生→因子的隐性环）。

## @derived 装饰器

```python
@derived(
    name="stock.1d.ofi_impact",   # 输出 namespace
    version="1.0",
    inputs=[IntradayDep("stock.tick.tick")],
    fields=("expected", "realized"),
    deterministic=True,
)
def compute_ofi_impact(
    tick: TickPanel,
    *, axis: TimeAxis, universe: Universe,
) -> DailyRow: ...
```

约束：

- `inputs` 当前只允许 `IntradayDep`（含 tick）。不允许引用其他派生（一阶派生）。多阶派生未来通过单独的 `MultiStageDerived` 扩展。
- `fields` 列出本次产出的字段子集；必须与 schema 注册的字段一致。
- compute 输入是单日 tick 全市场 panel，输出是 `DailyRow`（一行 N 列，N = universe 大小）。

## DailyRow 形状

```python
@dataclass(frozen=True, slots=True)
class DailyRow:
    date: date
    fields: tuple[str, ...]
    instruments: tuple[str, ...]
    values: np.ndarray             # (F, N)
```

写盘时由 `DerivedSink` 决定具体格式。

## DerivedSink Protocol

为了让 backtest / live 不必绕道磁盘，引入 sink 抽象。

```python
class DerivedSink(Protocol):
    def write(self, row: DailyRow, *, namespace: DatasetKey, version: str) -> None: ...
    def read(self, namespace: DatasetKey, version: str, *, start, end) -> PanelBlockDense: ...
```

两个内置实现：

- `ParquetDerivedSink`：磁盘写入，符合 `storage.md` 的目录约束。默认。
- `InMemoryDerivedSink`：进程内字典，用于回测/在线无磁盘场景。

runner 在初始化时选定 sink，compute 函数对此透明。

## 生命周期与回填

派生作业有三种触发：

1. **首次注册**：CI 检查通过后，在交易日历范围内拉起回填，写满版本目录。
2. **下游因子声明 lookback 超出现有覆盖**：context 求解阶段 fail-fast，提示开 backfill。
3. **每日新数据到达**：dispatcher 跑增量。

任何一次 backfill 触发都写一条 `99_Registry/events/` 记录。

## 注册校验

- name 必须符合 `<entity>.<frequency>.<dataset>` 三段命名。
- fields 必须与 SchemaRegistry 中注册的字段集合一致。
- inputs 必须全部已注册；如果引用其他派生，CI 拒绝（一阶约束）。
- deterministic=True 时编译期检查：禁止使用未声明随机源、禁止使用 `parallel=True` 的 numba kernel。
- content_hash = hash(规范化后 AST + 依赖锁定集 + version)；不依赖源码注释。

## 性能与实现约束

- compute 必须假设输入 tick 较大（>1G 内存）。不允许 Python 层逐行遍历。
- 优先使用：
  - `polars.LazyFrame` 做 IO 边缘的预聚合
  - `numpy` 数组 + `numba.njit` kernel 做密集计算
  - 单遍扫描多字段输出，避免重复分组
- 多输出共享一遍扫描时写在同一个 kernel；output_fields 顺序固定。

## 输入数据访问

派生作业拿到的 `TickPanel` 由 runner 装载并按 instrument 切片。compute 不允许自行调用 loader。

## 错误处理

任何一日失败时：

- runner 不写部分输出（atomic）。
- 失败事件写入 `99_Registry/events/`，包含异常类型、message、input hash。
- 失败不阻塞其他日期；除非用户在 CLI 指定 `--fail-fast`。

## 与其他模块的边界

- `src/northstar/derived/` 不直接 import `factors/` 或 `evaluation/`。
- 派生产物必须通过 `DerivedSink` 写入，返回 artifact URI；核心层不关心目录或表名。
- `apps/batch/derive_*.py` 是入口；具体计算逻辑必须放在 `src/northstar/derived/` 或下属模块里。

## 测试要求

- 单标的单时间桶 / 多桶 / 跨标的切换的 numba kernel 单测。
- DailyRow 形状、字段集合、instruments 顺序断言。
- 与 schema 一致性的回归测试。
- 端到端：mini-tick → compute → DailyRow → sink.write → sink.read 等价。
