# Registry 与 Lineage

`src/northstar/registry/` 是因子 / 派生 / 模型的 manifest 与运行历史的统一入口。设计取舍：定义随代码进 git；registry 只记录"物化事件"、artifact URI 与可复现元数据。

## 设计原则

- 所有 `Computation`（derived / factor / model）注册时生成不可变 manifest。
- 物化事件 append-only，永不就地修改。"删除"通过 `event_type='void'` 追加实现，历史可审计。
- 当前本地查询可走 DuckDB 视图，跑在 `99_Registry/events/*.parquet` 之上；生产可迁移到数据库事件表。
- AI PR 合并即注册：CI 读 manifest，生成 `event_type='registered'` 事件。

## Manifest 总览

```python
@dataclass(frozen=True, slots=True)
class ComputationManifest:
    kind: str                      # "derived" | "factor" | "model"
    name: str
    version: str
    content_hash: str
    deps: tuple[DepRef, ...]
    inputs_schema: tuple[FieldRef, ...]
    outputs_schema: tuple[FieldRef, ...]
    deterministic: bool
    author: str                    # git commit 作者
    created_at: datetime           # 注册时间
    notes: str
```

具体 subclass：`DerivedManifest`、`FactorManifest`、`ModelManifest`。差异在 deps 与 outputs 的类型。

## 事件日志

`99_Registry/events/{run_id}.parquet` 是 append-only 列存：

```
event_id (uuid)
event_type        # registered | run_started | run_ok | run_failed | void | promoted | demoted
timestamp
kind              # derived | factor | model
name
version
content_hash
date              # 物化的目标日期（如果是 run）
input_hashes      # JSON array
output_path        # 历史字段名；语义为 output artifact URI
duration_ms
status            # shadow | production | quarantine | void
metadata          # JSON dict
```

写入由 runner / CI 统一通过 `RegistryWriter` 完成；不允许业务代码直接写。

## DuckDB 视图

本地 parquet registry 可由 `adapters/storage/duckdb.py` 在启动时执行
`CREATE OR REPLACE VIEW`：

- `vw_manifests`：当前生效的 manifest（按 name+version 去重，取最新 registered）。
- `vw_runs`：按 (kind, name, version, date) 汇总最近一次运行状态。
- `vw_lineage`：递归展开 factor → derived/factor 依赖。
- `vw_coverage`：每个 manifest 的日期覆盖率与 gap。
- `vw_quality`：summary 中 IC、ICIR、quarantine 比例。

视图只读，查询接口暴露为 `RegistryQuery` Python 类（封装常用 SQL）。

## RegistryWriter

```python
class RegistryWriter(Protocol):
    def register(self, manifest: ComputationManifest) -> None: ...
    def record_run(self, manifest: ComputationManifest, *, date, status, output_path, input_hashes, duration_ms, error=None) -> None: ...
    def promote(self, *, kind, name, version, to: str) -> None: ...      # shadow -> production
    def void(self, *, kind, name, version, reason: str) -> None: ...
```

写入是幂等的：同一 (event_type, name, version, date) + 时间窗口去重。

## AI PR 注册流程

1. AI 写 factor / derived 代码 + manifest。
2. PR 触发 CI：
   - import-linter 检查依赖方向。
   - mypy 检查 compute 签名与 dep 形状匹配。
   - 注册阶段构造 manifest，写入 `events.parquet`（事件类型 `registered`，状态默认 `shadow`）。
   - 跑黄金哈希、cost 预估、lookback 断言（见 `ai-workflow.md`）。
3. PR 合并 → runner 开始 shadow backfill。
4. Shadow N 天后达标 → 人工或自动 promote → 写 `promoted` 事件，状态切 `production`。

## 版本号语义

- semver: major.minor。major 变更说明 compute 行为不向后兼容（输出语义改变），minor 变更说明性能 / 内部实现改动。
- 同一 name 可以有多个版本共存；下游通过 `version` 显式约束。
- 不允许 `version="latest"`；不允许 patch 级写盘到同一目录。

## 物化与 input artifact

每次 run 记录输入 artifact：文件后端记录文件 hash 与 URI；数据库后端记录
partition/snapshot id、row count、checksum、写入 batch id 等。runner 不解析 URI，只通过
`DataArtifactResolver` 与 adapter 提供的 metadata 写入 registry。

复跑断言：(content_hash, input_hashes) 完全相同 → 输出 hash 必须相同。否则告警，触发 quarantine。

## 与其他模块的边界

- registry 不读因子产物，只读事件日志。
- runner 通过 `RegistryWriter` 写事件；不允许业务代码写。
- evaluation summary 中状态变更通过 `promote/demote` API 完成，不直接改文件。

## 测试要求

- 事件去重 / append-only 不变性。
- 视图查询正确性（mock events 表）。
- promote / void 幂等。
- AI PR 注册端到端：从 PR 合并到首条 shadow run 事件。
