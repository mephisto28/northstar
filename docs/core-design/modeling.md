# 模型与训练

`src/northstar/modeling/` 把若干因子组合成可执行的预测信号。只消费 `evaluation/` 产出的 panel 数据集，不直接调因子 compute。训练与推理共用一套对象。

## 设计原则

- 训练数据来源是 `evaluation.summary` 中状态为 `production` 的因子集合。shadow 不进训练池。
- 模型与 factor 一样有 manifest、version、content_hash，通过 registry 跟踪生命周期。
- 训练逻辑分三件事：样本构造、目标函数、训练器。三者解耦、可独立替换。

## 样本构造

```python
@dataclass(frozen=True, slots=True)
class SampleSpec:
    factors: tuple[FactorRef, ...]        # 选定的因子集合
    label: LabelRef                       # forward_return_1d / 5d 等
    window: WindowSpec                    # 训练窗口（如 252 个交易日）
    universe: Universe
    sample_times: tuple[str, ...]
    standardize: StandardizeSpec
    mask: MaskSpec
```

`SampleBuilder` 按 spec 装载因子产物 + label，组装成 `(date, instrument, sample_time, factor_vector, label, mask)` 长表 / dense 张量。落盘为 `modeling.samples.{dataset}/{date}.parquet`，便于复用。

## Objective

```python
class Objective(Protocol):
    name: str
    def loss(self, pred: np.ndarray, target: np.ndarray, *, mask: np.ndarray) -> float: ...
    def grad(self, pred, target, *, mask) -> np.ndarray: ...
```

内置：`MSE`、`RankIC`、`PinballLoss`、`Sharpe`（可微近似）。新增 objective 走插件注册。

## Trainer

```python
class Trainer(Protocol):
    def fit(self, samples: SampleBatch, *, objective: Objective, state: TrainerState | None) -> TrainerState: ...
    def predict(self, state: TrainerState, samples: SampleBatch) -> np.ndarray: ...
```

内置 trainer：

- `LinearTrainer`：截面加权 OLS / Ridge / Lasso。最常用。
- `LightGBMTrainer`：树模型，作为非线性对照。
- `LookaheadGuardTrainer`：装饰器，强制 train/predict 时间隔离。

PyTorch / NN trainer 走 `adapters/modeling/torch_trainer.py`，因为依赖较重。

## 模型 manifest

```python
@dataclass(frozen=True, slots=True)
class ModelManifest:
    name: str
    version: str
    content_hash: str
    sample_spec: SampleSpec
    objective: ObjectiveSpec
    trainer: TrainerSpec
    inputs: tuple[FactorRef, ...]     # 解析后的具体因子集合（含版本）
    outputs: tuple[ModelOutput, ...]
```

输出落盘 `04_Evaluation/{model}/inference/{date}.parquet`，可被下一级 trainer / portfolio 模块消费。

## 训练循环

```text
SampleSpec
  -> SampleBuilder (write samples)
  -> Trainer.fit  -> TrainerState (checkpoint)
  -> Trainer.predict (per date)
  -> ModelOutput
  -> evaluation (与因子相同的 IC/分组 评估流程)
```

每一阶段都是独立 Pipeline；可单独重跑。

## Checkpoint 与回滚

- `modeling/checkpoints/{model}/v{ver}/{epoch}.parquet`：trainer state 序列化。
- 任何 checkpoint 必须能复现：训练 seed、样本 hash、代码 hash 都写入文件元数据。
- 回滚操作：在 registry 写 `event_type='void'` 即可，文件保留。

## Lookahead 防护

`LookaheadGuardTrainer` 强制：

- 训练样本日期 < 推理样本日期。
- forward return 计算时间 < 推理写盘时间。
- 推理用到的因子产物必须在 `evaluation.summary` 中状态为 `production` 且生效日期 ≤ 推理日。

CI 跑确定性回放测试，确保不会在数据组装阶段引入未来信息。

## 与其他模块的边界

- `modeling/` 只读 `evaluation/` 与 `factors/` 产物；不允许直接 import `factors.compute` 或 `derived`.
- 训练 IO 走 `DataLoader`；checkpoint 写 `DataLoader.save`，不写裸路径。
- 高强度训练任务（多 GPU / 大模型）走 `apps/train/...` 入口，通过 trainer Protocol 与本模块协作；不在 `src/` 引 torch。

## 测试要求

- SampleBuilder 在缺因子、缺 label、mask 全 False 等边界的行为。
- 训练 / 推理时间隔离断言。
- 同 seed 同样本同 trainer 训练结果完全一致。
- 模型 manifest content_hash 稳定（与训练超参一一对应）。
