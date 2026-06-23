# 存储接口与数据访问边界

`src/northstar/data/` 只定义逻辑数据接口，不定义文件目录、数据库表名或
网络协议。具体介质由 `adapters/storage/` 实现，并在 `apps/` 启动时注入。
数据库、filesystem、对象存储都必须表现为同一组读取、写入和 artifact
解析能力。

具体落地方式见 `docs/databases/` 下的后端文档：[`files.md`](../databases/files.md)、
[`clickhouse.md`](../databases/clickhouse.md)、[`mysql.md`](../databases/mysql.md)。
本文档只维护核心层契约。

## 核心原则

- 核心层通过 `DatasetKey`、`DataRequest`、`DataLoader` 和 sink Protocol 访问数据。
- `src/northstar/` 不允许硬编码路径、表名、连接串、SQL 方言或外部协议。
- 日频数据不是 filesystem 契约的一部分；日频原始数据、日频派生数据和部分日内聚合数据由数据库后端承载。
- filesystem 只是一个 adapter 选择，主要用于当前 demo、tick/分钟 parquet、本地因子产物、评估产物和 registry 事件。
- lineage 记录稳定 artifact URI，不要求 URI 是本地路径。

## 读取接口

读取统一走：

```python
class DataLoader(Protocol):
    def load(self, request: DataRequest) -> PanelBlockDense: ...
    def list_available_dates(self, request: DataRequest) -> tuple[date, ...]: ...
```

`DataRequest` 描述：

- `key`: 逻辑数据集，例如 `stock.1d.quotation`、`stock.1m.quotation`。
- `fields`: 字段裁剪。
- `date` 或 `start_date/end_date`: 单日或交易日区间。
- `instruments`: 标的过滤。

loader 的职责：

- 根据 `DatasetKey.frequency`、schema source、版本锁定和运行配置选择后端。
- 把后端结果转换为 `PanelBlockDense`，时间轴和 universe 必须与请求一致。
- parquet / ClickHouse adapter 可以先返回 pandas `PanelBlockIndexed` 作为高速 I/O 中间形态；
  `DataLoader.load` 仍负责把它显式 densify 成计算侧 `PanelBlockDense`。
- 在缺失、字段不匹配、dtype 不匹配时 fail-fast。
- 不触发计算、不回填、不写入。

## Artifact 解析接口

运行记录和 input hash 不再直接依赖路径。核心层通过 artifact resolver 获得后端
无关的物化标识：

```python
@dataclass(frozen=True)
class StorageArtifact:
    uri: str
    local_path: Path | None = None
    metadata: Mapping[str, str] = {}

class DataArtifactResolver(Protocol):
    def artifact_for(
        self,
        key: DatasetKey,
        d: date,
        *,
        version: str | None = None,
    ) -> StorageArtifact | None: ...
```

约定：

- `uri` 写入 registry，可为 `clickhouse://...`、`mysql://...`、`file://...`。
- `local_path` 只在文件后端存在，用于 sha256 文件 hash；数据库后端可置空。
- 数据库后端的内容一致性优先通过 partition/version、写入 batch id、行数、聚合
  checksum 或 snapshot id 进入 `metadata` 与 registry。
- runner 不能通过 URI 推断后端类型。

## 写入接口

派生数据写入：

```python
class DerivedSink(Protocol):
    def write(
        self,
        row: DailyRow,
        *,
        namespace: DatasetKey,
        version: str,
        meta: WriteMeta | None = None,
    ) -> str: ...
```

因子写入：

```python
class FactorSink(Protocol):
    def write_factor(...) -> str: ...
```

返回值是物化 artifact URI，用于 registry 的 `output_path` 字段。字段名暂沿用
`output_path`，语义已经是 `output_uri`。

写入约束：

- sink 必须由 adapter 实现；核心层只传 `DailyRow`、`PanelBlockDense`/数组和 `WriteMeta`。
- 写入必须幂等或由调用方显式传 `force/overwrite` 控制。
- 同一 `(dataset, version, date)` 的并发写入由 adapter 负责互斥、临时表/临时文件、
  rename/partition swap 或事务提交。
- `content_hash`、`input_hashes`、`generated_at`、`code_version`、`runner_id` 必须进入
  artifact 元数据或 registry 事件。

## 后端路由

启动时由 `apps/` 组装 loader、sink 和 artifact resolver。推荐按数据族路由：

| 数据族 | 标准后端 | 说明 |
|---|---|---|
| 日频原始 `*.1d.*` | ClickHouse / MySQL | 面板、行情、基础字段不落 filesystem 标准层 |
| 日频派生 `derived` | ClickHouse | 如 `stock.1d.ofi_impact` |
| 日内聚合 `1m/5m/15m/...` | ClickHouse 或 filesystem | 高频查询用 ClickHouse；本地 demo 可用 parquet |
| tick 原始 | filesystem / 对象存储 | 大文件冷数据，按日分片 |
| 因子产物 | filesystem 或 ClickHouse | 当前 demo 写 parquet；生产可按查询模式迁移 |
| 评估、回测、模型样本 | filesystem 或数据库 | 按模块访问模式决定 |
| registry / lineage | append-only 事件存储 | 当前 parquet；可迁移到 DB event log |

核心层不能假设某个频率对应某个后端；以上只是默认部署策略。

## 与上下游边界

- `ContextBuilder` 只依赖 `DataLoader`，不关心数据从 SQL 还是 parquet 来。
- `BatchRunner` 只依赖 `DataArtifactResolver` 采集输入 artifact，并依赖 sink 返回输出 URI。
- `DerivedRunner` 不再通过 `StoragePaths` 判断已有产物；只有文件 adapter 会通过
  `local_path.exists()` 做本地 skip。数据库后端应在 sink 或 resolver 中实现存在性判断。
- `adapters/storage/pathing.py` 是当前 parquet adapter 的兼容层，不是长期核心契约。

## 当前代码状态

当前仓库已落地的是本地 parquet demo 链路；为了 e2e fixture 可运行，`DataRoot`
仍保留 `raw_daily/raw_intraday/derived_file/...` 路径方法。核心 runner 已改为优先使用
`DataArtifactResolver` 和 sink 返回 URI。ClickHouse/MySQL adapter 落地后，应替换
`apps/_bootstrap.py` 的组装，而不是修改因子、派生作业或 context 代码。
