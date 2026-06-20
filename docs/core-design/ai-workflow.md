# AI 因子开发工作流

定义 AI（代码作者）+ 人类（orchestrator + 审核者）共同推进因子 / 派生研发的协作规范与四道闸门。流程稳定、可审计、可复跑。

## 角色

- **AI**：写 derived / factor / model 代码与 manifest；起 PR；附带证据（黄金哈希、cost 预估）。
- **Human**：审 PR，决定 promote / void；处理 quarantine 与 lineage 冲突。
- **CI**：自动跑闸门、注册事件、触发 shadow backfill。
- **Runner**：按调度跑物化作业，写 registry 事件。

人不直接 push main；AI 不直接 promote 因子。所有动作走 PR 与 registry 事件。

## 标准开发链路

```text
1. 选题            (Human 给 AI 目标和约束)
2. 派生草拟        (AI 写 @derived + tests)
3. 派生 PR + CI    (闸门 1~3) → registered(shadow)
4. 派生回填        (Runner: shadow → 完整覆盖)
5. 因子草拟        (AI 写 @factor + tests, 引用派生)
6. 因子 PR + CI    (闸门 1~4) → registered(shadow)
7. 因子 shadow     (Runner 跑 N 天)
8. 评估通过        (Human 审 evaluation summary → promote)
9. 进入训练池      (modeling 自动选 production 因子)
```

## 四道闸门

CI 必须全部通过，PR 才能合并。

### 闸门 1：黄金哈希 dry-run

- AI 在 PR 附带 `golden/{name}.json`：固定日期 + 固定 universe + 固定 RNG seed 下的输出 hash。
- CI 重跑同样输入，比对 hash。不一致 → 拒绝。
- 用途：防止"看起来一样的代码改了行为"。

### 闸门 2：成本预估

- AI 在 PR 描述里附 cost 表：覆盖日期范围 × universe × 字段数 × 估算 IO / CPU。
- CI 用 `apps/devtools/estimate_cost.py` 校核；超过项目预算阈值（默认：单 PR 全量回填 < 200 GB IO 或 < 8h CPU）需要二级审核。
- 用途：防止 AI 提交"会跑半年"的因子。

### 闸门 3：lookback 覆盖断言

- CI 模拟 ContextBuilder 求解：对每个 `DailyDep` / `FactorDep` 检查现有 derived 覆盖能否满足 `window` + 起算日。
- 不足 → 拒绝，给出建议命令（先回填依赖）。
- 用途：防止注册一个永远跑不起来的因子。

### 闸门 4：shadow-run 窗口

- 合并后自动进入 shadow：写盘到 `03_Factors/01_Shadow/{name}/v{ver}/`，evaluation summary `status='shadow'`。
- 至少 `MIN_SHADOW_DAYS`（默认 20 个交易日）通过后才允许 promote。
- promote 由 Human 通过 `apps/devtools/promote.py` 触发 → registry 写 `promoted` 事件，runner 之后写到 `03_Factors/02_Production/{name}/v{ver}/`，modeling 自动纳入。

## PR 模板

```
## 摘要
- name / version / kind / 输出 namespace
- 解决的问题 / 假设 / 预期收益

## 依赖
- derived 引用列表与版本
- factor 引用列表与版本
- schema 改动（如有）

## 证据
- golden/{name}.json 路径
- cost 估算表
- 单元测试覆盖说明
- shadow backfill 计划

## 验收
- [ ] CI 全绿
- [ ] mypy 通过
- [ ] import-linter 通过
- [ ] 黄金哈希一致
- [ ] cost 在阈值内
- [ ] lookback 满足
- [ ] 新增字段已注册 schema
```

## 人审 checklist

- 命名是否清晰、版本是否合理。
- 是否复用已有派生 / 算子而非重复造轮子。
- 是否引入未注册的外部依赖。
- 是否在 PR 描述里写清"假设 / 预期"。
- shadow 期间的 IC / 覆盖率是否达标。

## 失败处理

- shadow 期 IC 显著为负或 ICIR 不达标：自动降级为 `quarantine`，由人决定 void。
- 派生 backfill 失败：CI 不阻断，但 registry 记 `run_failed` 事件，人介入。
- 版本冲突或环检测失败：PR 直接拒绝，给出冲突路径。

## 文档与代码协同

- 任何新增 module / 行为变更必须先在 `docs/core-design/<name>.md` 留痕。
- 因子 / 派生不需要写文档，但 manifest.notes 必填。
- 重大决策（如增加新数据源 / 新撮合模型）需要在 `docs/core-design/` 增加新文件并在 `docs/index.md` 登记。

## 安全约束

- AI 在 PR 中不允许引入 `os.system` / `subprocess` / 自定义可执行脚本入因子 compute。
- AI 不允许直接读 / 写 `apps/`、`adapters/` 以外的配置；通过 PR 评审改动这些目录。
- 任何"自动 promote / 自动 void"必须由 Human 配置开关，不允许默认开启。

## 与其他模块的边界

- 本文档定义流程，不定义具体实现；CI 工具、闸门脚本进 `apps/devtools/`。
- 与 registry 的关系：闸门事件统一写入 `99_Registry/events/`，作为审计来源。
