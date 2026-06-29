# Tick 数据与日内派生

`src/northstar/core/tick.py` + `src/northstar/data/tick_loader.py` 定义 tick 这一**不规则事件流**的契约；`src/northstar/derived/` 的日内派生把单日 tick 聚合成对齐网格的 1m bar。tick 是全链路最上游的真实输入，落在 `01_Raw/02_Tick/`。

本文规定 tick 的容器、读取接口、聚合作业边界。具体表结构见 `databases/files.md`；派生通用约束见 `derived.md`，本文只补充"日内→日内"这一类。

## 为什么 tick 不复用 PanelBlockDense / PanelBlockIndexed

- `PanelBlockDense` 是规整 `(F,N,T)` 网格，要求所有标的共享一条时间轴。tick 时间戳**逐标的不规则**、单日全市场上千万行，densify 既爆内存又语义错误。
- `PanelBlockIndexed` 的存在目的是 `to_dense`。tick **永不 densify**，给它一个危险的 densify 入口是语义陷阱；且为千万行构造 MultiIndex 再拆回 numpy 是纯浪费。
- 结论：tick 用独立轻量容器 `TickBlock`，与上述两者并列为第三个 sibling——**只聚合、不 densify** 的 IO 边缘表示。聚合产物（1m bar）才回到 dense 主链路。

## TickBlock

```python
@dataclass(frozen=True, slots=True)
class TickBlock:
    date: date
    instruments: tuple[str, ...]      # 本块标的，sorted unique
    timestamp: np.ndarray             # datetime64[ns]
    inst_code: np.ndarray             # int32，指向 instruments 的分组键
    columns: Mapping[str, np.ndarray] # 列名 -> 1D 数组，均与 timestamp 等长
    axis_tz: str = "Asia/Shanghai"
    schema_version: str = "1.0"
```

约束：所有 `columns` 等长且 == `timestamp.size`；按 `(inst_code, timestamp)` 升序；列集合 == 注册的 tick schema 字段；`timestamp` 落在 `date` 当天；不可变（`setflags(write=False)`）。提供 `group_slices() -> Iterator[(inst_index, lo, hi)]`，让聚合 kernel 零拷贝按标的连续切片。

> 命名说明：`derived.md` 早期草稿用 `TickPanel`，以本文 `TickBlock` 为准，落地时同步订正 `derived.md`。

## Tick schema

复用 `DatasetSchema`，新增 `source="tick"`。`stock.tick.quotation` 字段：`now/open/high/low/volume/turnover` + 5 档 `bid{i}/bid{i}Volume`/`ask{i}/ask{i}Volume`。`index_columns=("timestamp","instrument")`。

`FieldSchema.semantic` 扩展累计/深度语义：`cum_volume`/`cum_turnover`/`depth_price`/`depth_volume`。把"哪些列是当日累计量、需跨 bar 差分"写进契约，而非埋在聚合代码里。

instrument canonical id 保留 tick 原生 `sz300939` 小写前缀格式。

## TickLoader Protocol

与 `DataLoader` 平行的独立 Protocol（返回类型不同，不并入）：

```python
class TickLoader(Protocol):
    def load_tick(self, request: TickRequest) -> TickBlock: ...
    def iter_instruments(self, request: TickRequest) -> Iterator[TickBlock]: ...
    def list_available_dates(self, key: DatasetKey) -> tuple[date, ...]: ...

@dataclass(frozen=True, slots=True)
class TickRequest:
    key: DatasetKey
    date: date                                   # tick 永远单日
    instruments: tuple[str, ...] | None = None   # None = 全市场
    columns: tuple[str, ...] | None = None        # 列裁剪
    session_only: bool = False                    # 过滤集合竞价/盘前
```

`iter_instruments` 是对"单日千万行"内存上限的回应：聚合作业可逐标的处理，峰值内存 = 单标的序列。adapter（`adapters/storage/tick_parquet.py`）用 pyarrow 列裁剪 + 谓词下推读取，校验失败落 `DataContractError`（列集合 ⊆ schema、标的内 `(instrument,timestamp)` 唯一单调、累计列单调非降、tz/date 一致）。

## 日内派生（tick→1m）

现有 `@derived` 只产出 `DailyRow (F,N)`；tick→bar 是"日内→日内"，输出 `(F,N,T)`。新增并行作业类型 `@intraday_derived`，与 `@derived` 同构但：

- 输入声明 `TickDep`（类比 `IntradayDep`）。
- compute 签名：`(tick: TickBlock, *, axis: TimeAxis, universe, date) -> PanelBlockDense`，`axis` = `calendar.intraday_grid(d, M1)`。
- 输出 `PanelBlockDense`（1m），经 `IntradaySink.write_intraday` 写 `01_Raw/03_Intraday/1m/`。
- 由 `IntradayDerivedRunner` 驱动，逐日幂等、落 registry，复用现有 skip/atomic 语义。

不并入 `@derived`：形状、sink、normalize 都不同，强行合并会让已冻结的 `@derived` 接口变形；符合架构"生命周期不同则 runner/registry 独立"。

## 聚合语义（tick→1m bar）

- bar 边界：左闭右开，标签取 bar 结束时刻，与 `intraday_grid` 对齐。
- OHLC：从 `now` 重算（tick 的 `open/high/low` 是当日累计统计，**不可直接用**）。`open`=bar 内首 `now`，`close`=末 `now`，`high/low`=极值。
- `volume`/`amount`（bar 内）：`cum_volume`/`turnover` 跨 bar 差分。
- `cum_volume`/`cum_amount`（日内累计）：取 bar 末 tick 累计值。
- `mid_price`/`bid1`/`ask1`/`bid1Volume`/`ask1Volume`：bar 末 tick 快照。
- 集合竞价：09:25 集合竞价量并入 09:30 首 bar；连续竞价 bar 从 09:30 起。
- 空 bar：OHLC 前向填充前一 bar `close`，量为 0。
- kernel `njit(parallel=False)` 保证哈希确定性（架构原则 8）。

输出 `stock.1m.quotation` schema 随之扩展并 bump 版本；下游因子经 `IntradayDep` 读取，对链路透明。

## 与其他模块的边界

- `core/tick.py` 零 IO，不知道 parquet；`TickBlock` 由 adapter 构造。
- tick 不进 ClickHouse（量级过大，见 `clickhouse.md`）。
- 日内派生不读因子产物，不 import `factors/` / `evaluation/`。

## 测试要求

- `TickBlock` 约束（等长、排序、不可变、`group_slices`）。
- loader：列裁剪、谓词下推、累计单调校验、legacy 文件名读取。
- kernel：OHLC 重算、跨 bar 差分、集合竞价归并、空 bar 前向填充、二次运行哈希等价。
- e2e：真实 tick 子集 → 1m，断言 `sum(bar volume) == cum_volume` 末值 == tick 当日累计末值。
