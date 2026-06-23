# 因子评估

`src/northstar/evaluation/` 把因子产物转化成可比较的统计指标。输入是统一的 `FactorPanel`，输出三类数据集；过程纯函数、无 I/O，便于复用到 backtest 与 live 监控。

## 设计原则

- 评估只消费已落盘的因子产物（或与之等价的内存 panel），不直接调因子 compute。这样训练池、回测、live 监控都能复用同一段评估逻辑。
- 评估结果分三类输出，落盘路径与命名见 `storage.md`：cross_section（明细）、summary（每日摘要）、group_returns（分组曲线）。
- shadow 与 production 在 evaluation 层用状态字段区分；不允许 shadow 数据污染训练集。

## FactorPanel 输入契约

```python
@dataclass(frozen=True, slots=True)
class FactorPanel:
    name: str
    version: str
    panel: PanelBlockDense             # 因子值 (1, N, T) 或 (1, N, 1) 视频率
    label: PanelBlockDense             # forward return 等标签 (L, N, T)
    mask: PanelBlockDense | None       # bool mask, True=valid
    style: PanelBlockDense | None      # 风格暴露
    industry: PanelBlockDense | None   # 行业 dummy 或 label
    weight: PanelBlockDense | None     # 加权（流通市值等）
    meta: Mapping[str, Any]       # asof_time / sample_times / horizons ...
```

约束：

- label 与 panel 共享 TimeAxis 与 Universe。label 时间必须晚于 panel 时间。
- mask 与 panel 共形；评估前所有指标都先按 mask 过滤。

## 评估步骤

```text
FactorPanel
  -> winsorize + zscore
  -> [optional] industry/style neutralize
  -> ic / rank_ic / icir
  -> group returns
  -> summary
```

每一步是纯函数：

```python
def winsorize(panel: PanelBlockDense, *, method="mad", limit=3.0) -> PanelBlockDense: ...
def neutralize(panel: PanelBlockDense, *, style, industry, weight) -> NeutralizeResult: ...
def compute_ic(factor, label) -> ICResult: ...
def compute_group_returns(factor, label, *, n_groups=10, weight) -> GroupReturnsResult: ...
```

## 输出数据集

- `evaluation.cross_section.{factor}.{version}`：cross-section 明细，含 raw / zscore / neutral / group / forward_return / mask_reason。
- `evaluation.summary.{factor}.{version}`：每日摘要，含 IC / RankIC / ICIR / 覆盖率 / 风格相关性 / 多空收益 / status（shadow|production|quarantine）。
- `evaluation.group_returns.{factor}.{version}`：分组曲线，instrument 替换为 `G01..Gn`、`LONG_SHORT`。

数据集名进 `SchemaRegistry`；字段集合稳定，禁止随实验加列。新增字段走 schema 版本。

## 日内采样

日内因子默认不逐分钟评估。采样模式：

- `single`：默认 `14:57`。
- `multi`：`09:35, 09:45, 10:30, 11:15, 13:30, 14:15, 14:45, 14:57`。
- `full`：仅诊断用。

`sample_time` 写入 cross_section 与 summary 字段。

## 中性化

正交化目标：

```
factor_z = X_style_industry @ beta + residual
factor_neutral_z = zscore(residual)
```

`X` 可包含 Barra 风格 + 行业 dummy + 可选市值。样本不足时跳过，写 `neutralize_status` 状态。

## 多 horizon 与衰减

每个 factor 默认评估 horizons = (1, 5, 10) 个交易日 forward return；可在 `FactorTestConfig` 覆盖。衰减曲线进 summary。

## 配置

```python
@dataclass(frozen=True, slots=True)
class FactorTestConfig:
    factor_ref: FactorRef          # name + version
    sample_times: tuple[str, ...] = ("14:57",)
    horizons: tuple[int, ...] = (1, 5, 10)
    n_groups: int = 10
    winsor: WinsorSpec = WinsorSpec()
    neutralize: NeutralizeSpec = NeutralizeSpec()
    weight: WeightSpec = WeightSpec()
    min_cross_section_obs: int = 50
    rolling_windows: tuple[int, ...] = (20, 60, 252)
```

## 状态字段

summary 中 `status`：

- `shadow`：新因子 N 日观察期，详见 `ai-workflow.md`。
- `production`：进入训练池。
- `quarantine`：质量异常隔离，禁止进入训练池。
- `void`：人工废弃。

## 测试要求

- winsorize / neutralize / IC / 分组的纯函数单测，覆盖空截面、常数因子、极端值。
- shadow vs production 状态过渡的契约测试。
- 多 horizon、滚动窗口、不同采样模式的端到端回归。

## 与其他模块的边界

- 只读因子产物；不写产物到 `factors/`。
- 写入 `evaluation/` 通过 `DataLoader.save`；不接触磁盘路径。
- modeling 模块通过 `summary.status='production'` 过滤输入因子集合。
