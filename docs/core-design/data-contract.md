# 数据契约

`src/northstar/data/` 是数据契约层，定义"数据集是什么、有哪些字段、怎么请求"。不绑定具体存储介质。所有具体 I/O 走 `adapters/storage/`。

## SchemaRegistry

```python
@dataclass(frozen=True, slots=True)
class FieldSchema:
    name: str
    dtype: str                     # "float64", "int64", "string"
    semantic: str                  # "price", "volume", "ratio", ...
    nullable: bool = True
    description: str = ""

@dataclass(frozen=True, slots=True)
class DatasetSchema:
    key: DatasetKey                # namespace-level
    fields: tuple[FieldSchema, ...]
    index_columns: tuple[str, ...] = ("datetime", "instrument")
    source: str = ""               # "raw" | "derived" | "factor"
    version: str = "1.0"

class SchemaRegistry:
    def register(self, schema: DatasetSchema, *, replace: bool = False) -> None: ...
    def require(self, key: DatasetKey | str) -> DatasetSchema: ...
    def list(self) -> tuple[DatasetSchema, ...]: ...
```

所有 dataset（raw、derived、factor）必须先注册 schema 才能被 loader 处理。schema 是 git 文件，AI PR 提交时一并改动。

## DataRequest

请求是"加载某个 namespace 下的若干字段在某个时间范围下的视图"。

```python
@dataclass(frozen=True, slots=True)
class DataRequest:
    key: DatasetKey                # namespace
    fields: tuple[str, ...] | None = None
    date: date | None = None       # 单日数据集（tick / 日内单文件）
    start_date: date | None = None
    end_date: date | None = None
    instruments: tuple[str, ...] | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
```

约定：

- `fields=None` 表示"取所有已注册字段"。
- `date` 与 `start_date/end_date` 二选一。
- `params` 仅承载非数据语义的 loader 参数（如 `model_name`），不允许传递业务过滤逻辑。

## DataLoader Protocol

```python
class DataLoader(Protocol):
    def load(self, request: DataRequest) -> PanelBlockDense: ...
    def save(self, panel: PanelBlockDense, *, key: DatasetKey, date: date, overwrite: bool = False) -> None: ...
    def list_available_dates(self, request: DataRequest) -> tuple[date, ...]: ...

class PanelFrameLoader(DataLoader, Protocol):
    def load_frame(self, request: DataRequest) -> PanelBlockIndexed: ...
    def save_frame(self, frame: PanelBlockIndexed, *, key: DatasetKey, date: date, overwrite: bool = False) -> None: ...
```

强制约定：

- `load` 必须返回 `PanelBlockDense`，供 compute / context / evaluation 使用。
- 高速 I/O adapter 可以额外实现 `PanelFrameLoader`，以 pandas indexed block 做 parquet /
  ClickHouse 读写与列裁剪；最终进入计算前必须显式转换为 `PanelBlockDense`。
- `save` 只用于通用面板写入或测试；生产写入优先通过 `DerivedSink` / `FactorSink`。
- loader 必须在 load/save 前后做基础校验：dtype 与 schema 一致、`(datetime, instrument)` 唯一、字段集合不超出 schema、TimeAxis 完整。
- `list_available_dates` 用于 incremental backfill；文件后端可目录扫描，数据库后端应走分区或元数据查询。

## 多请求装载

`load_many(requests) -> Mapping[DatasetKey, PanelBlockDense]`：单次调用装多个 namespace。loader 实现要在底层做谓词下推与列裁剪，避免重复 IO。

## 校验与 fail-fast

数据校验集中在 `data/validation.py`：

- 索引唯一性、单调性、tz 一致性。
- schema 已注册、字段都在 schema 内、dtype 匹配。
- NaN / inf 比例报警阈值（按 schema 字段级配置）。

校验失败时 raise `DataContractError`，由上层 runner 捕获并落 lineage。

## 与其他模块的边界

- `data/` 模块只声明 Protocol 与 dataclass；不能 import `core/data_structures` 以外的运行时代码。
- 具体存储（parquet/clickhouse/mysql）实现在 `adapters/storage/<backend>.py`，并在启动时通过 loader、sink 和 `DataArtifactResolver` 注入。
- AI 增加新数据集：先改 schema 文件、再写 adapter（如果是新介质）、再让 derived/factor 引用。

## 未来扩展点

- `OnlineDataLoader` 子接口：支持基于 `since_offset` 的增量推送，供 live 模块使用。
- `LazyPanel`：从 pandas / polars lazy 或数据库游标构造 PanelBlockDense 的延迟版本，按需 materialize。

新增子接口走 PR 评审；不允许在主接口里堆参数。
