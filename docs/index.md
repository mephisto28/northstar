# 文档地图

Northstar 项目的全部设计文档入口。所有规范文件保持中文、每篇 < 150 行、面向长期稳定。

## 入口与总览

- [architecture.md](architecture.md)：项目定位、分层、九条总原则、目录约束、技术栈、硬约束。改动需求前先读这里。

## 核心模块设计（core-design/）

按依赖方向自内而外排列：

- [domain.md](core-design/domain.md)：领域模型（`DatasetKey`、`Frequency`、`EntityType`、`Calendar`、`Universe`、`TimeAxis`、`PanelBlockDense`）。所有模块共用。
- [data-contract.md](core-design/data-contract.md)：数据契约层（`SchemaRegistry`、`FieldSchema`、`DatasetSchema`、`DataRequest`、`DataLoader` Protocol）。
- [tick.md](core-design/tick.md)：tick 不规则事件流契约（`TickBlock`、`TickLoader`）与 tick→1m 日内派生（`@intraday_derived`）。
- [storage.md](core-design/storage.md)：存储接口、artifact URI、loader/sink 边界和后端路由原则。
- [derived.md](core-design/derived.md)：tick→daily 派生作业框架，`@derived` 装饰器、`DerivedSink` Protocol。
- [factor.md](core-design/factor.md)：因子声明与生命周期，`@factor` 装饰器、`DailyDep` / `FactorDep` / `IntradayDep`、DSL 糖。
- [context.md](core-design/context.md)：`ContextBuilder` 的依赖求解、daily 缓存、命名参数注入策略。
- [execution.md](core-design/execution.md)：`Pipeline`、batch/live runner、`Clock` 与 `DataSource` 注入点、执行模式选择。
- [evaluation.md](core-design/evaluation.md)：评估输入输出契约，IC、中性化、分组、shadow vs production 状态。
- [modeling.md](core-design/modeling.md)：训练样本生成、objective、trainer 接口，只消费 evaluation 产出。
- [backtest.md](core-design/backtest.md)：回测引擎 = `BatchRunner` + Clock + 撮合 + 资金账户。
- [live.md](core-design/live.md)：行情 feed、风控、broker 适配 Protocol，与 backtest 共用 Pipeline。
- [registry.md](core-design/registry.md)：manifest、事件日志、DuckDB 视图、AI PR 注册流程。
- [observability.md](core-design/observability.md)：结构化日志字段、关键指标、tracing 钩子。
- [ai-workflow.md](core-design/ai-workflow.md)：四道闸门、PR 模板、人审 checklist。

## 阅读顺序建议

第一次接触：`architecture.md` → `domain.md` → `data-contract.md` → `derived.md` → `factor.md` → `context.md` → `execution.md`。这条线覆盖核心计算流。

接外围功能时按对应模块单独读。

## 执行计划（exec-plans/）

里程碑级需求与落地计划，一般来说不需要查看。与core-design不同，可以详细、可以含时间表与验收清单，但接口必须与 core-design 已冻结的契约一致。
- [001_mvp.md](exec-plans/001_mvp.md)：端到端最小可运行版本（OFI 派生 + 因子 + 评估）。

## 数据资产（databases/）

- [files.md](databases/files.md)：filesystem / 对象存储的目录、命名、旧文件暂存和本地 demo parquet 约定。
- [clickhouse.md](databases/clickhouse.md)：ClickHouse 承载日频面板、日频派生、日内聚合的表结构与读写映射。
- [mysql.md](databases/mysql.md)：MySQL 承载低频元数据、dataset manifest、instrument master 和任务状态。

## 写文档约束

- core-design 单文件不超过 150 行，超过先拆。
- exec-plans 不限行数，但要包含背景、范围、不在范围、里程碑、接口冻结、测试、验收、风险。
- 不要在多处重复同一规范，引用为主。
- 不写实现细节，写契约与边界；具体实现走代码与测试。
- 新增模块前先在本 index 里登记一行，再写 core-design 文档。
