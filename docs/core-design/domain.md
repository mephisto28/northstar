# 领域模型

`src/northstar/core/` 下的核心领域对象。所有模块共用。要求：不可变 dataclass、纯 Python 实现、零外部 I/O、零数据库依赖。

## DatasetKey

数据集的全局命名：`<entity>.<frequency>.<dataset>[.<field>]`。

```python
@dataclass(frozen=True, slots=True)
class DatasetKey:
    name: str
    @property
    def entity(self) -> EntityType: ...
    @property
    def frequency(self) -> Frequency: ...
    @property
    def namespace(self) -> str: ...      # entity.frequency.dataset
    @property
    def field_name(self) -> str | None: ...
```

约定：

- `entity` 取值：`stock`, `index`, `future`, `option`, `fund`, `ind`, `market`。
- `frequency` 取值：`tick`, `1s`, `3s`, `1m`, `5m`, `15m`, `30m`, `1h`, `1d`。
- `dataset` 是命名，避免单列名，例如 `quotation`, `ofi_impact`, `chip`。
- `field` 必须显式（不允许 wildcard）。

举例：`stock.1d.ofi_impact.expected`、`stock.tick.tick.bid_price1`。

## Frequency / EntityType

`Frequency` 与 `EntityType` 是 `str` 子类的 Enum，提供 `from_value` 兜底解析、`is_intraday` 等查询属性。版本之间禁止改变取值集合，新增频率走附录。

## Calendar

```python
@dataclass(frozen=True, slots=True)
class Calendar:
    market: str
    sessions: tuple[Session, ...]
    def next_session(self, date) -> date: ...
    def prev_session(self, date) -> date: ...
    def sessions_between(self, start, end) -> tuple[date, ...]: ...
    def intraday_grid(self, date, freq) -> np.ndarray: ...
```

`Session` 携带开盘、午休、收盘时间。所有日期 / 时间转换都必须经过 Calendar；其他模块不允许自造交易日。

## Universe

```python
@dataclass(frozen=True, slots=True)
class Universe:
    instruments: tuple[str, ...]   # 排序，去重
    label: str                     # e.g. "csi300:2024-12-31"
    def __contains__(self, code: str) -> bool: ...
    def index_of(self, code: str) -> int: ...
```

Universe 是因子计算的目标集合。`ContextBuilder` 会按数据可用性求交集并下发到 compute。

## TimeAxis

时间轴是把 `(tz, session_def, freq)` 三元组绑定到一组 timestamp 上的载体。所有面板必须携带 TimeAxis；evaluation 与 backtest 都按 TimeAxis 对齐。

```python
@dataclass(frozen=True, slots=True)
class TimeAxis:
    tz: str                        # IANA tz (e.g. "Asia/Shanghai")
    session: SessionDef            # 与 Calendar.Session 对齐
    freq: Frequency
    timestamps: np.ndarray         # dtype=datetime64[ns]
    def slice(self, lo, hi) -> "TimeAxis": ...
```

约定：`timestamps` 严格递增、唯一、含 tz 偏移。

## PanelBlockIndexed / PanelBlockDense

当前代码落地为双表示：

- `PanelBlockIndexed`: pandas `DataFrame`，`MultiIndex(datetime, instrument)`，
  columns 为字段。它是 parquet / ClickHouse adapter 的高速 I/O 表示，也用于列裁剪、
  标的过滤、join 和诊断。
- `PanelBlockDense`: numpy `(F, N, T)`，是因子、派生、评估的计算表示。pandas indexed
  block 到 dense panel 的转换走 `PanelBlockDense.from_indexed/from_dataframe`，优先使用
  numba kernel 进行填充。

计算侧仍以 `PanelBlockDense` 为默认边界；pandas 不进入因子 compute 参数。

```python
@dataclass(frozen=True, slots=True)
class PanelBlockDense:
    data: np.ndarray               # (F, N, T)
    fields: tuple[str, ...]
    instruments: tuple[str, ...]   # 与 Universe.instruments 对齐
    axis: TimeAxis
    metadata: Mapping[str, Any]
```

约束：

- shape 严格为 `(F, N, T)`，即字段、标的、时间。
- dtype 优先 float64；分类字段独立通道。
- pandas 只存在于 `PanelBlockIndexed` 和 adapter I/O 边界；dense compute 容器内部不保存 pandas 对象。
- 与 pandas 互转走 `PanelBlockDense.from_dataframe` / `from_indexed` / `to_dataframe`。
- 任何切片返回新的 PanelBlockDense，原对象不变。

## DailyWindow / IntradayPanel / TickPanel

派生自 PanelBlockDense 的语义包装：

- `DailyWindow`: shape `(W, N)`，W 为窗口长度，单字段视图，便于 compute 直接使用。
- `IntradayPanel`: 单日的 PanelBlockDense，axis.freq 为日内频率。
- `TickPanel`: 单日 tick 数据，按 instrument 切片表，列含 bid/ask/quantity 等。

## 命名约束

- 字段名采用 snake_case，避免缩写歧义。
- 同一字段在不同 dataset 中表达不同含义视为错误，由 SchemaRegistry 拒绝注册。
- 版本化的字段名不允许包含版本号，版本走目录或 manifest。

## 与其他模块的边界

- `core/` 只导出对象与纯函数；不允许任何 logger 配置、I/O、并发原语。
- 子模块 `core/timeutil.py` 可放置纯计算时间工具（`floor_to_freq` 等），但不允许调用系统时钟。
