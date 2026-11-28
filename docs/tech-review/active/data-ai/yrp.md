## YRP 录像与单席位资料提取（YRP1 / YRP2、LZMA1）

- 所属分类　数据与模型
- 当前状态　概念验证(PoC)
- 开源协议　解析代码自研，录像及素材依来源
- 风险等级　高
- 审查周期　每月
- 日期记录　首次引入未留确日（最迟 2026-11-11 已可核查） ｜ 最近审查 2026-11-20 ｜ 下次复审 2026-12-20
- 技术简介　YRP 录像提供实际牌表、席位和部分可解码的响应帧。

### 1. 具体内容与实现方法

- 具体内容　`read_replay` 解析头部与受支持的布局，按 LZMA 属性解压并读取席位与 Main/Extra。单席位牌表可用于静态认知，回复帧还需对齐规则及合法菜单才可标为动作。
- 实现方法　解析结果保留录像摘要和两席 Main/Extra，现用数据生成按数量签名去重、按主系列划分。关联划分及可见动作证据按顺位 09 验收。[录像资料方案](../../../plans/2026-11-12-comprehensive-optimization-plan.md#task-09)

### 2. 实践案例 / 预计实践效果

已有资料登记 153,512 个 YRP 条目、103,722 个去重牌表身份。b19 采用部分录像牌表，回执 `behavior_semantics_used=false`。 [认知数据使用说明](../../../../docs/development/axis-generic-software-v3.md)

### 3. 本项目内预期实现成果

取得可追溯的真实构筑样本。能与版本及合法窗口对齐的资料才进入动作监督。

### 4. 已有实现与后继技术

- 已有实现　[现行录像解析器](../../../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/src/axis_cognition/replay_pipeline.py) · [在用数据生成](../../../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/src/axis_cognition/build_datasets.py) · [玩家可见轨迹隔离](../../../../src/ygo_kito/data_isolation.py)
- 已知局限与风险　头部时间重复、未知卡号、规则版本和帧对齐都会影响历史推断。仓库自身的 JSON 重放使用另一种格式。
- 后继/替代技术　先核对版本与席位，再增加可独立回读的动作窗口。未能对齐的素材仍可按已证实字段使用。

历史 b19 资料的 SQLite 读取与动作候选草稿位于认知实验树的 `training/axis_generic/replay_sources.py`、`replay_supervision.py`。

### 5. 变更日志

| 日期 | 变更类型 | 变更内容与原因 |
| --- | --- | --- |
| 2026-11-11 | 最早可核记录 | b19 准备批已使用部分录像牌表。读取器与动作监督配置在本地认知工作区。 |
| 2026-11-20 | 首次建档 | 按项目来源核对版本、使用范围及现存证据。 |
