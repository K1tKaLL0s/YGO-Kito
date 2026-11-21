## 统一功能评分与基础 CB 准入（construction-quality-evaluation-v4-functional-log2 / construction-before-cb-v3）

- 所属分类　自研方法
- 当前状态　概念验证(PoC)
- 开源协议　项目自研，仓库未声明统一对外开源许可证
- 风险等级　高
- 审查周期　每月
- 日期记录　首次引入可核记录 2026-11-08 ｜ 最近审查 2026-11-21 ｜ 下次复审 2026-12-21
- 技术简介　统一 Evaluation 用相同单位评价候选和指定参考，并决定是否具备进入 CB 的静态条件。

### 1. 具体内容与实现方法

- 具体内容　单项正分取 `log2(1+x)`，普通 Main 用途按实际 Main 张数缩放有效份。主题加权、共同条件和强制影响逐步修正，Side 按方向情境计增量。未知给出区间。
- 实现方法　每副牌绑定自己的 Evaluation、库存和方向前提。同一版本下的共同规则用相同键，分量的条件边界沿统一比较器计算 `S_candidate − 0.8 S_reference`。分量保留同一功能族的对数聚合、替代证明和强制影响。Side 保留同一赋值下的换入前后净差。Gate 独立核对比例、完整性、合法性和硬条件。

### 2. 实践案例 / 预计实践效果

11 月 19 日的 2207 独立参考有 90 项未知，区间 0–177.55。四候选分别有 72、84、125、84 项未知。五份均 `scope_complete=true`、`complete=false`、`score.value=null`，四个 Gate 均为 `pending / semantic_unimplemented`。 [现行调用与旧路径清理](../../../../docs/reports/2026-11-09-construction-module-code-review.md) · [工程阶段记录](../../../../docs/reports/2026-11-10-construction-w1-w4-completion.md)

11 月 21 日，v39 / b34 同五副输入的参考区间为 81.58–175.55。四组差值为 [−32.75, 108.30]、[−28.06, 111.31]、[−35.37, 117.44]、[−34.74, 110.52]，比例和 Gate 仍待定。鲁莎卡人鱼的复活在参考和候选 4 验证正反窗口。该分量的离线 CP-SAT 与穷举、现行比较器同界，预制表后的求解耗时较高。生产沿现有公式和比较器运行。[五副复算](../../../../../.cache/optimization-order-02-joint-scoring/frozen-comparison.json) · [CP-SAT 计时与误差](../../../../../.cache/optimization-order-02-joint-scoring/cp-sat-results.json)

v54 在 S3 记录已结算规则的共同来源、合法窗口及本副牌应用。S5 与 0.8 差值分别记录候选和参考的静态完整性及原硬条件。原工作牌表的差值范围从 [1.717, 87.705] 收窄到 [1.717, 84.624]。两套政策各自的参考消化同源回执，四个冻结 Gate 仍待定。[正式与冻结对照](../../../../../.cache/optimization-order-03-reference-reuse/v54/receipt.md)

预计实践效果　统一候选排序、准入和学习所依据的分值口径，保留共同缺口的不确定性，减少由不同评分规则产生的矛盾偏好。

### 3. 本项目内预期实现成果

向每副牌返回可复算的分数、损失或有依据的区间。差值界可以先确定比例条件。静态完整性和原任务硬条件仍决定准入与是否生成质量偏好。

### 4. 已有实现与后继技术

- 已有实现　[构筑分量求界](../../../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_score_bounds.py) · [评分器](../../../../src/ygo_kito/construction_quality.py) · [Gate 与参考状态](../../../../src/ygo_kito/construction_progress.py) · [层间调用](../../../../src/ygo_kito/construction_layer_flow.py)
- 已知局限与风险　区间上界或范围遍历完成不能作为获选分数。参考与候选的约束及证据必须独立绑定。
- 后继/替代技术　优先补齐实际阻塞 Gate 的用途条件，在相同输入和政策下比较区间收窄、原因变化和硬条件。

工作区补证　五副原始结果见 `N:/YGO-Kito/.cache/successor-review-20261119/assessment.json`，源码为 `bc92c19` 加当时的 W16 工作区。

### 5. 变更日志

| 日期 | 变更类型 | 变更内容与原因 |
| --- | --- | --- |
| 2026-11-08 | 引入记录 | 11 月 8 日生产接线报告记录 v4 候选路径，11 月 9 日完成旧七项路径清理。 |
| 2026-11-20 | 首次建档 | 按项目来源核对版本、使用范围及现存证据。 |
| 2026-11-21 | 联合求界 | 构筑 `a12ecc0` 落地分量求界、共享规则和独立投影。实测接续见[顺位 02 回执](../../../../../.cache/optimization-order-02-joint-scoring/receipt.md)。 |
| 2026-11-21 | 证据与准入 | v54 将同源规则、实际适用条件及独立实张分配接到 S3 和 S5。 |
