# YGO-Kito 全链路优化方案

<a id="order-18"></a>

## 实施顺序

顺位是唯一派工编号。点开事项可读实施入口、通过条件及本轮证据。项目行为以[统一设计书](../current/design.md)及其[跨模型交接](../current/design.md#从任务到正式对战的交接)为准。

2026-11-28 的历史基线如下。当时本机 `main` 与构筑树均为 `93569c5`，较 GitHub `main` 的 `ceccc15` 多 20 个提交。决斗树 `e7c2f26` 包含本机 `main`，其精确检出通过锁定 WSL CPU 白名单 1,691 项。统筹实施基线为 `3416fba`。独立认知树 `6bf7042` 保留历史实验，在用的 `axis_cognition` 随本机 `main` 交付。[GitHub main](https://github.com/K1tKaLL0s/YGO-Kito/commit/ceccc150c12c442c649f9d3a5865b758c8e934c4) · [决斗精确检出回执](../../../.cache/duel-completion-20261128/locked-cpu-e7c2f2673aa02553f8bf626641d9e7fd4b454f70/results.json)

2026-12-01 的软件收口在本机候选分支 `codex/backend-closeout-20261201`。本机 `main` 为 `93569c5`，构筑、决斗、统筹作者分支分别为 `c10e7d1`、`a76a384`、`d830646`。统筹及独立认知树各自的 15 项修改和 12 项未跟踪 WIP 已逐文件核对并另存。候选未发布或合入 main。本轮原始回执目录为 `N:/YGO-Kito/.cache/backend-closeout-20261201`。[作者树与候选清单](<N:/YGO-Kito/.cache/backend-closeout-20261201/candidate-manifest.json>) · [WIP 清单](<N:/YGO-Kito/.cache/backend-closeout-20261201/wip/inventory.json>)

本轮代码提交 `e31021a`（`e31021a12e7abe0986caba54282cc8be661843bb`）已通过完整锁定 WSL CPU 白名单（`1790 / 0 / 0 / 0`，耗时 `1539.82` 秒，`selected_source_clean: true`）及同提交独立正常原生冒烟（seed 7，`ok=true`，4 次响应、1 次通常召唤及 0 个回调错误）。此前 `dfd64d9` 的首次白名单录得 `1786 / 2 / 2 / 0`（已保全），经排查在 `e31021a` 一并修复：对齐顺位 06 首次构筑偏好消费后的 2 项课程旧断言、为 `tests/test_coordinator_work.py` CLI 子进程注入 `PYTHONPATH`、并将 Order 08 纯数学分配测试迁入无本机磁盘依赖的 `test_exact_axis_assignment`。本文档提交的最终精确检出复验结果见 `N:/YGO-Kito/.cache/backend-closeout-20261201/merge-check/results.json`；候选尚未推送远端或执行 GitHub Actions CI。[e31021a 白名单回执](<N:/YGO-Kito/.cache/backend-closeout-20261201/merge-check-e31021a/results.json>) · [e31021a 原生冒烟](<N:/YGO-Kito/.cache/backend-closeout-20261201/merge-check-e31021a/native-smoke.json>) · [dfd64d9 原始回执](<N:/YGO-Kito/.cache/backend-closeout-20261201/merge-check-dfd64d9/results.json>)

| 顺位 | 事项与验收 | 主责／协作 | 重要性／复杂度 | 状态 |
| --- | --- | --- | --- | --- |
| 01 | [时期原生规则进入库存与评价](#task-01) | 构筑／决斗 | 最高／高 | 专项通过。`c262236` 已包含于 GitHub `main`。 |
| 02 | [候选与独立参考的联合评分](#task-02) | 构筑 | 最高／高 | 专项通过。`a12ecc0` 已包含于 GitHub `main`。 |
| 03 | [五候选与参考计算复用、整副首次准入及反馈改牌分流](#task-03) | 构筑／统筹接课程、决斗接验证 | 最高／中高 | 通过。最终 SHA `ceccc15`：共用 Evaluation 输出卡位归因（已证无贡献 Main D 9→6、未决 1、区间 [6,7]），合格候选按 D 再 S 排序并把死位交给 S2 等张替换；2207 冷／热／暂停恢复三态等价，获选 `004fdeeb…` S 60.136722 仍过线（余量 +5.447）；实战反馈改牌与超时恢复 4/4，静态评分 0；W10 `1686/0/0/0`。CI [45174583488](https://github.com/K1tKaLL0s/YGO-Kito/actions/runs/45174583488)、[45178758577](https://github.com/K1tKaLL0s/YGO-Kito/actions/runs/45178758577) 通过，main 由 `8bcdfdb` 快进到 `ceccc15`。[实测](../../../.cache/order03-feedback-20261123/receipt.md) |
| 04 | [固定任务入口与旧批次恢复](#task-04) | 构筑 | 高／中 | 旧批次可按原版本在 CLI 和服务恢复，重新求值过期负绑定。定向 5 项通过。 |
| 05 | [多语需求进入构筑硬约束](#task-05) | 统筹／构筑 | 高／中 | 中英日的起手、单卡依赖、终场数量进入任务、候选硬检查、反馈和交付。冷恢复定向 51 项通过，两副 40 张牌表各重放八步，换任务后均保留待证。 |
| 06 | [双构筑模型消费同任务真实偏好](#task-06) | 构筑 | 高／高 | 课程入口消费首轮及反馈改牌偏好，定向 12 项通过。跨任务偏好与正式对局收益待验。 |
| 07 | [整数规划输入分组](#task-07) | 构筑 | 中／低 | 同一完整 2207 请求已对照分段计时，矩阵和牌表相同；整请求中位数旧 0.53900 秒、新 0.54594 秒。 |
| 08 | [轴匹配与并列计分](#task-08) | 统筹·认知 | 高／中 | 有理 IoU、命中成员数及稳定身份严格保序，M1 已接一对一匹配。冻结 b19 的 17 份有标注样本未改变成员 F1、IoU 或指派身份。 |
| 09 | [录像牌表与动作资料](#task-09) | 统筹·认知／决斗 | 高／中高 | 两席、别名、近重复和变体联动划分，29 局 58 席零跨集。真实录像的 34 个本席窗口全部对齐合法菜单和动作，6 窗有公开结算。监督收益待验。 |
| 10 | [成员概率批量解码](#task-10) | 统筹·认知 | 中／低 | 成员逐批一次 sigmoid 和一次主机传输。相同 CPU 与 b19 权重的 464,382 个成员概率最大差 1.20×10⁻⁷，标识、阈值与排序一致。 |
| 11 | [跨效果发现轴与机制包](#task-11) | 统筹·认知／构筑 | 高／高 | 自然提案、固定候选排序与给定单元可分别盲评。实际发布权重对两个有标注目标精确命中 0/2，跨机制能力和 D4 增益待验。 |
| 12 | [固定资源的可行分配](#task-12) | 构筑 | 中／中 | 真实请求的 4,673 次查询采用快速 Python 分配；一般图从 32 个需求起采用 SciPy，全部单选仍走 Python。512 张 3×3 图与穷举一致。 |
| 13 | [可复现的外部对手基线](#task-13) | 决斗／统筹 | 高／中高 | 冻结 Ice 随机流；宿主 BO3 首次完整复跑完成两局，原生决策分别为 74、251 次。外部对手正式资格与真实客户端主动换备待验。 |
| 14 | [基础连招的资源取舍](#task-14) | 构筑／决斗 | 高／高 | 同起手的确定路线与随机终端按统一资源分选线。2210 神碑在 30 秒预算内耗时 10.728 秒，128 样本与原生重放通过。六档短时限均收于预算内。实战选线收益待验。 |
| 15 | [可观察的对手阻抗](#task-15) | 决斗 | 中高／高 | 公开窗口阻抗接入实际渲染、投影与无界面证据契约。真实客户端渲染对照与选招收益待验。 |
| 16 | [合法策略与有界决斗搜索](#task-16) | 决斗 | 中高／高 | 候选已整合隔离推理进程复用、合法有界搜索和逐局用卡。与顺位 15 合验 45 项；独立胜率增益待验。 |
| 17 | [统筹的边际预算收益](#task-17) | 统筹 | 中／高 | 通用调度、限时保存/恢复、逐局复盘和反馈分流已核验。当前 CLI 重读 197 个席位窗口；正式课程等预算收益待验。 |
| 18 | [四角色 LoRA 与标准注入](#task-18) | 各角色归属树／统筹 | 中／中高 | 四角色全部或部分停用均能随整组快照冷恢复，实际有效权重逐张量相等。在线执行要求适配器启用；跨机制迁移待验。 |

<a id="handoff-18"></a>

## 接续与授权

2026-12-01 本轮授权限于后端软件工程，未设置额度上限。正式课程、GPU 长跑、外部付费服务及 PC 产品均挂起。以下为 11 月的派工及额度记录。

- 同时推进一个大项。当前项通过后更新本表对应行、提交和受影响的技术卡，核对用量及下一项派发。已派发的直接续用。下一项沿用户 2026-11-21 在「逐项审查设计与优化方案」的持续授权，由本机 YGO-Kito 项目的主进程使用 `gpt-6.2-sol`、`max` 创建并登记任务 ID。顺位 03 按 Gemini 提交及 11 月 23 日复核后的[收尾计划](#task-03)接续，任务 ID 为 `01a207a0-a019-71e0-9999-444cb931cbfc`。共享实现按机制修复，具名卡用于复现与回归。仅在同机制检索和对照确认故障只影响单卡时作单卡处理。
- 整个系列原授权为周窗从已用 0% 起累计 50 个百分点。顺位 03 此前获准从同一周窗已用 60% 起最多再用 10 个百分点。2026-11-23 用户明确追加本周窗顺位 03 的 8 个百分点，从派发前实读 82% 起算，当前停止线为已用 90%。该窗于香港时间 2026-11-28 13:41 重置。派发、较长执行阶段前及收尾读取实际用量，跨窗口分段累计，到线前保存进度。额度扩展专属顺位 03。正式课程、原暂停构筑、基础 CB 实跑与 `run-007` 沿各自授权和暂停点管理。Google Decisions API 与原先另议的第 19 项搁置。
- 按当前需求、实际调用入口和现有社区资产实施。代码变更遵循执行书要求。验收按本项的实测结果落档，只在本表维护当前状态。更新时替换过时的派工说明，旧文本由 Git 保留。需合入 main 的成果按[集成验收](#integration)办理。
- 2026-11-23 顺位 03 在 `ceccc15` 通过并合入 GitHub `main`。后续从各条记录的实际完成边界接续。正式课程、原暂停构筑、基础 CB 实跑与 `run-007` 沿各自授权和暂停点管理。
- 2026-11-28 用户指定开始实施统筹模型。[顺位 17](#task-17)三阶段的接线、隔离实测及集成阻塞已随统筹提交记录。

## 逐项实施与通过条件

<a id="task-01"></a>

### 01 · 时期原生规则进入库存与评价

时期内核执行锁定 Lua 与公共 helper。以 `MechanismCatalog.effect_records/effect_blocks` 定位同一效果，将对象、费用、区域、限制与时序送到库存检查之前；`ConstructionLayerAdapter.evaluate_inventory`、`reference_inputs` 使用同一规则、各自的实体。用相同机制的异主题正反例及一个真实候选或参考验证分配与用途确实变化。普通请求清空相应派生缓存后仍能得到同一结论，命中缓存时重新绑定本次请求与状态。社区接口及资源更新见[规则与资源](#rule-assets)。

实测覆盖电脑堺和天威的原生限制窗口、同一效果的前后处理和 2207 CUDA 构筑的规则回读。原专项定向 153 项通过。`c262236` 的早期 W10 结果保留在历史回执，后续随顺位 03 的 `ceccc15` 通过集成。[专项实测](../../../.cache/optimization-order-01-native-rules/receipt.md)

<a id="task-02"></a>

### 02 · 候选与独立参考的联合评分

在同一组可行规则前提下计算 Δ = S候选 − 0.8 × S参考。各副牌分别满足材料、硬约束、时序和次数。对齐规则命题、版本和窗口，按用途、实体、计分族与硬约束分量求界。下界 ≥ 0 时确认达到比例，上界 < 0 时确认比例不足；完整性、合法性及其他硬条件由 Gate 分别检查。用固定小分量的实际离散通道值，对照穷举、现有实现与 OR-Tools CP-SAT 的上下界、近似误差、可行赋值及总耗时。冻结跨主题配对和独立判据，供顺位 03 四档评估。[统一评分](../current/design.md#相关未知与结果完整性)

原专项 150 项通过。真实复活分量的 128 组赋值给出相同穷举与比较器边界，CP-SAT 量化误差在外扩范围内。神碑与随风旅鸟已冻结机制对照及独立策略回执，独立强弱均未获严格标签。`a12ecc0` 随顺位 03 的 `ceccc15` 进入 GitHub `main`。[专项实测](../../../.cache/optimization-order-02-joint-scoring/receipt.md)

<a id="task-03"></a>

### 03 · 五候选与参考计算复用、整副首次准入及反馈改牌分流

#### 11 月 23 日接手基线

- 从构筑树 `codex/construction` 的 `4f37c1d893226a8b7012909fad4252a1ed08f4d1` 接手。隔离检出复跑 15 项专项测试、6 项双入口原生回归和 2207 CUDA 热算均通过。保留现有召唤矩阵、潜伏者的素材竞争、四素材仪式与有界搜索、阿宙斯战斗及素材继承和 D/D/D 跨召唤链。构筑树保有 6 个 W16 未提交文件，统筹树保有在途训练工作。[专项测试](../../../.cache/gemini-order03-audit-20261123/unit.log) · [双入口原生回归](../../../.cache/gemini-order03-audit-20261123/native.log)
- 2207 原请求的获选牌表 v4 得分 `72.0901`，门槛 `62.0067`，YDK 三区读回 `40/15/15`。当前记录有 9 张额外卡未兑现。老老缺完整发动条件仍得分，开普勒破坏己方被计作破坏对手。两个换备方向均计入不同功能上的 39 张原 Main 与 9 张 Side 来源。原增量脚本直接传入换牌后的库存，并用版本字段模拟失效。实际 S2 编辑及实际规则变更仍待验收。[2207 详细结果](../../../.cache/gemini-order03-audit-20261123/cli/warm/result.json) · [Gemini 回执](../../../.cache/optimization-order-03-summon-scoring-20261122/receipt.md)
- 准入后的两处反馈缺陷可复现。实战反馈缺少比较器时会误放新版。比较拒用新版后，现役牌表与最后一条交接记录身份不一致，检查点无法加载。精确提交 W10 为 `1684/1685`，唯一失败与旧基线的固定任务恢复失败一致。CI 未验证，`main` 尚未合入。[误放日志](../../../.cache/gemini-order03-audit-20261123/duel-feedback.log) · [恢复日志](../../../.cache/gemini-order03-audit-20261123/duel-restore.log) · [W10](../../../.cache/optimization-order-03-summon-scoring-20261122/w10/results.json)

#### 收尾实施

1. **修正用途和强制影响。** 沿用现有 `P → V1 → V2 → S`、同名折算、主题权重和 80% 首次准入线。冻结 v4 作对照，v5 仍按自身阻抗 30%、兑现配套另加 20% 的已定政策单列验证。复用锁定 Lua、时期内核及库存分配。老老一类效果按整次处理核对前段发动条件和后段用途。开普勒一类效果正确区分己方与对方，己方强制损害只结算被影响的已计收益。每类覆盖缺条件、补齐条件或同机制异主题对照，候选和独立参考走相同规则，各自使用本副实张。[现行评分](../current/design.md#4-构筑评分与扣分)
2. **用实际卡位取舍改善建组。** 首次准入及重试沿 S2→S3–S5，每轮含原构筑最多五副。将已证缺配套或重复投入待查的卡位交给现有 S2，从完整时期池提少量等张替换。按同一整副评分和硬条件选择，保留必要伴生件、可用替代路线及有实际收益的多副本。换备沿用既有投影找方案，先手和后手各按本次选定的合法等张换入／换出牌表，复用整副评价计算净差。当局沿用原牌表时，换备增量为零。候选与参考同口径，换出带来的功能损失计入对应情境。接入时同步更新[第 4 章换备口径](../current/design.md#side-的完整情境增量)。
3. **补齐准入后反馈分流及恢复。** 硬条件不通过时退回优化。通过后，CB 反馈复核受影响路线，实战反馈沿课程／统筹的实际入口，在冻结驾驶策略和可比条件下比较新旧牌表。缺比较器、结果待定或比较不支持采用时保留现役及未解决反馈。候选、交接、验证状态和恢复游标保持同一版本，重启能继续待验证工作。覆盖同一副低于参考线的合法牌表在首次退回、反馈进入定向验证两种路径，以及硬条件拦截、缺比较器、比较拒用后恢复与验证成功。反馈路径的静态评分调用为零。[准入后的反馈改牌](../current/design.md#准入后的反馈改牌)
4. **复跑实际请求，完成集成。** 从原 2207 请求、完整时期池、原参考及既有权重走 CUDA CLI。完成一次真实 S2 等张编辑，保留采纳或退回依据。对照冷算、跨进程缓存、编辑增量与中断恢复的用途、S、区间、排序、Gate 和获选牌表，核对 YDK 三区、`selection.json`、`task.json` 与恢复游标。同语义参考只求解一次。用隔离夹具变更一条与用途相关的规则事实，对照受影响用途／候选及不相关项的复用。记录物化数、求解次数、耗时及峰值内存。[原请求参数](../../../.cache/optimization-order-03-reference-reuse/v87/cli_trial.py) · [正式构筑入口](../development/construction-admission.md)

#### 通过条件

- 原五副在 v4/v5 各给出总分、四候选裸分差、80% 门槛差和 Gate。保留三组等张对照，复验珍珠世界与圆桌的双向替换、古尖兵凯尔柏克换机械手猎犬。以原 2207 获选牌表复验无配套额外卡的等张编辑，再以有必要伴生件或有效复投的牌表作对照。支持、缺件和未决保持原口径。双入口保留召唤矩阵、跨召唤链、无回放及卡文解析开关的代表性回归。低于参考线也是有效结果，最终获选必须满足实际 Gate。
- 延用神碑与随风旅鸟的[预登记配对](../../../.cache/optimization-order-02-joint-scoring/holdouts.json)及同输入、同预算的 A 卡文／B 加静态 Lua／C 加有限原生证据／D 加联合求界。神碑之泉的回收与抽卡、知更鸟的追加通召保留独立机制证据。复用未受改动影响的已验证结果，针对受影响的机制与入口重跑。保留配对可判性、区间和耗时，超时样本为未决，独立强弱判据不足时记录证据缺口。
- W10 固定任务恢复按实际依赖解决。顺位 03 单独提交，保全 W16。若确认依赖 W16，单独提交可独立验收的固定任务恢复修复，归属[顺位 04](#task-04)并纳入精确集成候选。顺位 04 其余工作按原顺位推进。按[集成门槛](#integration)取得零失败、零报错、零跳过并记录 CI 与 main 状态。更新[顺位 03 实测回执](../../../.cache/optimization-order-03-summon-scoring-20261122/receipt.md)。静态 Gate 用于首轮构筑准入，用户原请求的竞技实力沿[既有正式能力验收](../current/design.md#正式能力验收)验证。正式训练与基础 CB 实跑按既有授权管理。

<a id="task-04"></a>

### 04 · 固定任务入口与旧批次恢复

**12 月 1 日集成核查。** 同一旧协议批次从 CLI 与服务恢复，重新计算可选粗图的旧负绑定，并核对候选顺序、已完成评价、Gate 和停止状态。固定任务、新版恢复及 RPC 共 5 项通过。[锁定 CPU 回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order04/locked-cpu.log>)

从 `construct_task` 和现有填卡入口区分必需路线、可选粗图与非法牌表。无明确 `route_goal` 的固定合法牌表遇到可选图不适配时，保留绑定原因并按实际库存评价。有明确路线或违反硬条件的牌表按原约束处理。用实际受影响的旧存档或按旧协议准确重建的兼容用例验证过期负绑定失效，同时保留有效评价、候选顺序、内部游标和暂停原因。覆盖新建、旧批次、CLI 与服务，检查 `layer_evaluation`、Gate 和停止状态。认领已有固定任务入口差异时按文件拆分，保全其他在途修改。[构筑服务与准入](../development/construction-admission.md)

11 月 28 日审计时，`b3f274b` 已接固定牌表粗图可选和实张评价。本轮在 `93569c5` 复跑 3 项固定任务及学习入口测试，覆盖本版评价暂停、JSON 恢复、游标与牌表身份。兼容的旧批次在非原生权威路径仍直接读回 `binding_errors` 并跳过对应候选。旧负绑定的重新处理，以及同一旧批次经 CLI 和服务恢复后的 Gate 与停止状态仍待验证。[填卡恢复代码](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_fill.py#L590) · [定向复跑](../../../.cache/optimization-status-audit-20261128/construction-tests.log)

<a id="task-05"></a>

### 05 · 多语需求进入构筑硬约束

**12 月 1 日集成核查。** 正式请求将可判定的起手、单卡发动所需的其他资源、具名终场及数量写入 BuildTask。候选、反馈和输出复用相同硬检查，组合路线的证据必须同时成立。首轮定向 25 项通过。锁定原生引擎分别以“劈穿壹世坏的弦声”和“冰结界”走六个合法步骤，观察到相应实例的实际终场位置。冷恢复修复后，植物族与龙族两副 40 张牌表各重放八步，原任务通过同一硬检查，改用另一任务均为 pending。追加定向 51 项通过。[首轮工程回执](<N:/YGO-Kito/.cache/backend-closeout-20261201/order05/REPORT.md>) · [具名终场原生见证](<N:/YGO-Kito/.cache/backend-closeout-20261201/order05/locked-native.json>) · [冷恢复定向](<N:/YGO-Kito/.cache/backend-closeout-20261201/order05-review/tests.log>) · [两副牌表重放](<N:/YGO-Kito/.cache/backend-closeout-20261201/order05-review/native.json>)

沿 `construction-interpret`、宿主时期、别名表和数量解析，把至少一条实际需要的起手、依赖或终场数量约束，从中英日原句传到正式任务、选牌和交付。以“最新”、多个可选时期、精确及至少数量、同卡异名核对三期请求，保留字段来源、歧义及缺少的输入。[需求解释接口](../tech-review/active/custom-methods/construction-intent.md)

11 月 28 日审计时，统筹树的 CLI 和工作目标 `construction_interpret` 已调用解释器，10 项定向复跑通过。三语样本保留时期、别名及数量来源。起手、单卡依赖、终场等丰富约束仍返回 `unsupported_for_construction`，测试明确验证这些样本的 `formal_request` 为空。待将约束接到 BuildTask、候选检查和交付回执。[解释器](../../src/ygo_kito/construction_request_intent.py) · [定向复跑](../../../.cache/optimization-status-audit-20261128/intent-tests.log)

<a id="task-06"></a>

### 06 · 双构筑模型消费同任务真实偏好

**12 月 1 日集成核查。** 课程的 consume_optimizer_slice → apply_feedback 区分准入时完整 S 比较与改牌后绑定版本的受控比较；同任务样本按身份幂等消费，软件回归在隔离边界验证。12 项定向通过。本轮未启动课程，跨任务留出及正式学习收益仍待授权验证。[课程入口定向回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/logs/order06-final.log>)

目标模型给骨架，优化模型提出编辑和顺序。首次准入阶段只从同任务、同政策、硬约束成立且完整 S 有严格顺序的两副自然候选生成偏好。软件阶段冻结权重，沿 `candidate_pairs` 和 `validate_pair` 验 `construction_quality_preference_v2` 的归属、去重和恢复。反馈改牌的偏好由当前版本的路线或受控对局比较产生。指定参考只作独立判断与允许的提示。隔离更新获准后，用 `consume_optimizer_slice → apply_feedback` 验证实际 optimizer step、非零参数变化和同设备续算。冻结骨架、卡池、五个候选名额与种子，在留出任务上比较模型提案与确定性提案的选择质量、有效 S 和成本；竞技收益另按相同驾驶、对手和座次配对。[学习设计](../current/design.md#8-模型评价与服务接口)

11 月 28 日审计时，`2b9e910`、`c7f3a4a` 的独立训练入口驱动实际 `construction_cycle`。2207 Colab v5 在两角色各更新 14 次，首轮检查点重载哈希一致。同任务留出每侧 4 个候选，模型／确定性最高 S 为 106.9736／103.5896，均达到 Gate。训练产物的 `cross_theme_eval` 为空，CB、决斗和统筹均未运行。课程 `consume_optimizer_slice → apply_feedback` 已接线，定向测试验证样本归属和幂等。课程侧实际参数更新、反馈改牌偏好的消费及跨任务留出仍待实测。[课程消费代码](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_learning.py#L158) · [Colab v5 汇总](../../../.cache/construction-colab-20261126/outputs/ygo-construction-v5/summary.json)

<a id="task-07"></a>

### 07 · 整数规划输入分组

在构造“区域 × 卡号”变量时同步记录区域与同名键对应的变量列，再按既有顺序生成稀疏矩阵。沿用 SciPy/HiGHS、完整候选池、三区共享禁限及编辑目标。用跨区同名额度、空组、冲突任务比对矩阵、上下界、目标、可行性及最优值；多解核对既定取舍。分别计准备、求解及整次真实请求耗时。[求解器档案](../tech-review/active/data-ai/scipy-milp.md)

11 月 28 日审计时，`2b9e910` 已把列分组接入 `solve_candidates`。本轮 5 项求解器回归全过，其中矩阵用例比较旧列装配、目标、上下界和跨区同名限制。现有跑分记录给出请求总耗时，仍缺同一真实请求在旧、新装配上的准备和求解分段对照。[求解入口](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/build_semantics.py#L381) · [定向复跑](../../../.cache/optimization-status-audit-20261128/construction-tests.log)

2026-12-01 在锁定 WSL CPU 上用同一 2207 `baseline_off` 正式请求交替运行旧、新装配各三次。12,237 张候选卡对应 24,474 列、11,819 行和 48,961 个非零项。矩阵、目标、边界、最优值和输出牌表均一致。准备耗时中位数从 0.10267 秒降至 0.10024 秒，HiGHS 求解从 0.39052 秒变为 0.39936 秒，整次求解请求从 0.53900 秒变为 0.54594 秒。本次未测得整请求加速。定向求解回归 5 项通过。[同请求分段实测](<N:/YGO-Kito/.cache/backend-closeout-20261201/order07/timing.json>) · [求解回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order07/targeted.log>)

<a id="task-08"></a>

### 08 · 轴匹配与并列计分

**12 月 1 日集成核查。** 候选使用项目已锁定的 NetworkX 整数加权匹配，把可约分 IoU 折算到共同整数分母，然后按命中成员数及身份的词典序打破平局。回归覆盖乱序、相同成员集的身份顺序、近并列和小图穷举。M1 按原命中条件一对一分配，Plan A 与 C 在 110 份开放、36 份跨牌表和 40 份泛化输入上复算，模型名次保持一致。b19 以原库存重建 34 份预测，17 份有轴真值，指派身份、IoU 与成员 F1 均相同；另 17 份缺轴真值，按掩码排除。[M1 对照](<N:/YGO-Kito/.cache/backend-closeout-20261201/order08/m1-comparison.json>) · [冻结 b19 对照](<N:/YGO-Kito/.cache/backend-closeout-20261201/order08/b19-summary.json>)

先按目标、作用域及分支排除不适格配对。一对一指派先最大化总 IoU，精确并列时最大化命中成员数，再以稳定身份打破平局。用明确约束或能证明保序的权值编码。三真轴反例中总 IoU 均为 2/3、成员 F1 却为 0.375 或 0.500；与小矩阵穷举核对多真轴、重复候选、空集、数量不等和输入乱序。复算冻结预测，对模型名次变化给出两套协议结果。

11 月 28 日审计时，`1b09c00` 已公开 `match_predicted_axes`。成本矩阵以浮点扰动表示次级目标，三组全相同的成员集合实际返回 `g0→p1 / g1→p2 / g2→p0`，身份排序预期为同下标相配。无规模上限的合成近并列样本中，函数选择 IoU 为 `15000/30001` 的候选，另一候选为更高的 `15001/30003`。M1 评估仍逐目标查找命中，现行候选指标没有消费新接口。须修正保序、接入评估并复算冻结 b19。[匹配实现](../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/src/axis_cognition/matching.py#L50) · [现用评估](../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/src/axis_cognition/evaluation.py#L221) · [反例复跑](../../../.cache/optimization-status-audit-20261128/matching-probe.log)

<a id="task-09"></a>

### 09 · 录像牌表与动作资料

**12 月 1 日集成核查。** 同局两席、规范别名、近重复与已知变体按相连关系划入同一分区，缺失 Side、未知卡及缺失的动作/结算均保留缺失标记。按文件编号取前 29 份真实回放，共 58 席、4 个关联组，58 席均缺 Side。跨分区的组和对局数均为零。[回放抽样](<N:/YGO-Kito/.cache/backend-closeout-20261201/order09/sample.log>) · [接口回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order09/tests.log>)

顺位 13 的真实录像复算 74 个响应，逐个指纹、事件、两席终局观察与胜方均一致。席位 0 的 34 个窗口全部对齐合法菜单与实际所选动作，其中 6 窗观察到公开结算，28 窗有完整事件范围且其间无公开结算。另一已关闭小局的 197 窗只有动作可验证，结算保留未知；跨局强行配对时纳入 0 窗。大样本覆盖率及监督收益待验。[动作与结算实证](<N:/YGO-Kito/.cache/backend-closeout-20261201/order09/actual-alignment/result.json>)

先从现有 YRP/SQLite 索引读取可识别 Main/Extra、数量和牌表身份，缺失 Side 和未知卡保留掩码。牌表共现用于生成待审认知候选。同对局、别名、近重复牌表、增删变体和比较两端成组划分。动作监督只取时期、内核、席位观察、合法窗口与结算能对齐的片段。比较同数据与预算下静态基线及增加动作监督的收益，报告覆盖、排除原因和可重放窗口比例。[YRP 资料](../tech-review/active/data-ai/yrp.md)

11 月 28 日审计时，`7d9e561` 的在用解析器读取 Main/Extra 和响应帧。P0 抽样 100 份 YRP2 全部通过解码。实际数据生成按牌表签名去重、按主系列分组。当前需要补齐同局两席、别名、近重复与变体的联动划分及缺失字段掩码。Mode A 读取帧长度和牌表，席位可见动作及结算真值仍待对齐；历史实验树已有只读 SQLite 索引与监督草稿。尚缺静态对动作监督的等预算对照。[数据生成](../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/src/axis_cognition/build_datasets.py#L287) · [实际解码抽样](../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/p0_diagnostics/artifacts/replay_benchmark.json)

<a id="task-10"></a>

### 10 · 成员概率批量解码

**12 月 1 日集成核查。** 从原库存重建 7 个历史测试组的 34 条记录，载入冻结权重 05af1921…，在同一 CPU 比较真实 predict_saved。464,382 个成员概率的最大绝对差为 1.1921×10⁻⁷，已标注成员输出最大差为 9.3133×10⁻⁹。标识、0.5 阈值、成员顺序及可比指标一致。逐记录交替旧、新入口的执行先后，累计 34 次 predict_saved 调用，各含模型前向与解码。旧路径合计 111.029 秒，新路径合计 107.167 秒。16 项定向回归通过。[输入重建与组身份](<N:/YGO-Kito/.cache/backend-closeout-20261201/order10/reconstruction.json>) · [冻结对照](<N:/YGO-Kito/.cache/backend-closeout-20261201/order10/summary.json>) · [成员回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order10/targeted.log>)

在 `predict_saved` 中对成员 logits 整批做一次 sigmoid 和一次主机传输，同一结果用于概率输出、0.5 阈值和成员顺序。基于顺位 08 的计分协议，在同设备及冻结 b19 预测上比较标识、概率误差、边界值、最终指标与耗时。

11 月 28 日审计时，`1b09c00` 已在 Plan C 运行时对 `cand_logits` 批量 sigmoid 和一次主机传输，覆盖候选级分数。历史 `predict_saved` 仍对每个成员分别两次调用 sigmoid。成员解码与同设备冻结对照仍待完成。[候选解码](../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/src/axis_cognition/runtime.py#L315) · [成员解码](../../../worktrees/ygo-construction/_publish_20261030/training/axis_generic/train_v3.py#L152)

<a id="task-11"></a>

### 11 · 跨效果发现轴与机制包

**12 月 1 日集成核查。** 盲评入口在推理前隔离标签、来源与机制组，区分自然召回、同候选排序及给定单元判断，并按成员、副本、分支和作用分别使用已有标注。实际冻结发布输入共有 4 例、2 个来源组，2 个标注目标来自同一机制组。在 top-10 预算下自然提案、规则排序、发布模型的精确轴命中均为 0/2。分支及作用缺真值的指标保留空值，后续仍需扩大独立标注、补做跨任务 D4 对照。[发布版盲评](<N:/YGO-Kito/.cache/backend-closeout-20261201/order11/release-smoke.json>) · [盲评回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order11/tests.log>)

沿 `analyze_deck` 将前效真实产出接到后效需求，跨 `function_ref` 检查区域、数量、费用、次数、手续及时序。D1–D3 分别表达最小路线、可替代启动／增强件和实际投入。盲评使用推理可得输入；自然提案的召回包含漏检，再在相同候选与预算上比较规则排序及 GNN。单独验 `assess_unit` 的给定单元判断。来源与机制分组留出，分别报告成员、副本、分支和作用。构筑侧 off／observe 保持基线，assist 只消费通过能力验收的版本；同任务合格卡池下核对召回增益、误召回、成本及硬条件。[认知专题](2026-11-14-cognition-design-and-training-proposal.md)

11 月 28 日审计时，`1b09c00` 实现跨效果连接、D1–D3、给定单元、副本变化及 D4 接口。本轮以发布权重复跑 6 项，覆盖匹配、候选级批量解码和新增机制接口。M1 Plan C 有规则／GNN 对照和 10 副真实录像复核。`f04c7aa`、`f560008` 的构筑消费者已接 D4。2207 的 off／assist 实跑两侧都过 Gate，后续 Colab v5 也实际使用 assist。需按本项协议补齐新增成员、副本、分支及作用的盲评，以及跨任务下的 D4 召回、误收和成本对照。[定向复跑](../../../.cache/optimization-status-audit-20261128/cognition-tests.log) · [M1 签收](../../../worktrees/ygo-construction/_publish_20261030/axis_cognition/docs/m1_signoff_report.md) · [构筑消费者](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_recognition.py#L477) · [2207 对照](../../../.cache/axis-cognition-2207-ab-20261125/ab_comparison_report.json)

<a id="task-12"></a>

### 12 · 固定资源的可行分配

**12 月 1 日集成核查。** 从真实请求记录 172 种固定图、4,673 次查询，最大 9 个需求、25 条边。按实际调用频率计，Python / SciPy 平均为 2.60 / 50.89 微秒。结合放大图的含构图计时，需求少于 32 或各需求最多一项选择时走 Python，其余优先 SciPy 稀疏匹配。完整枚举的 512 张 3×3 图与两种实现一致；定向 52 项通过。[真实查询](<N:/YGO-Kito/.cache/backend-closeout-20261201/order12/summary.json>) · [规模对照](<N:/YGO-Kito/.cache/backend-closeout-20261201/order12/scaling.json>) · [分配回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order12/targeted.log>)

三区计数、禁限及编辑幅度复用 SciPy/HiGHS。对已确定的若干消耗是否各有独立实卡，比较现行快速路径与稀疏二分图最大匹配；测瓶颈资源、多解、空需求、无解及随机小图，用穷举核对可行性、不同实体分配、短缺解释与构图求解总成本。时序、归还、替代支付及共享次数继续由库存系统处理。按实测决定保留的实现。[库存分配](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/multifactor/conditions.py)

11 月 28 日审计时，`2b9e910` 已为固定消耗存在性查询接入稀疏匹配，动态条件沿原求解。四项回归和额外空图检查通过，两版在 50 张固定随机小图上与穷举一致。本轮 Windows CPU 热测在 1–7 个需求及资源的小图上，SciPy 含 CSR 装配的中位用时约 113 μs，原 Python 路径约 7 μs。当前有 SciPy 时默认走稀疏路径。需用真实请求的图规模和成本确认默认方案。[定向复跑](../../../.cache/optimization-status-audit-20261128/construction-tests.log) · [小图计时](../../../.cache/optimization-status-audit-20261128/fixed-allocation-timing.log)

<a id="task-13"></a>

### 13 · 可复现的外部对手基线

**12 月 1 日集成核查。** Ice 执行器与私有选择分别冻结随机流；同一冻结 2207 小局两次均重放 74 个原生决策，轨迹摘要一致。300 秒 BO3 初次复跑暴露出 N 盘每次决策的文件校验成本。提交 `e04ff92` 将重复的路径遍历移出热路径，仍逐次核验 193 个 Python 模块及 829 份锁定来源。同一绑定各计三次，无分析器的墙钟中位数从 4.355 秒降至 0.550 秒，单次校验约快 7.9 倍。定向 9 项通过。真实社区客户端主动换备、外部对手资格和强度另行验收。[同源小局复跑](<N:/YGO-Kito/.cache/backend-closeout-20261201/order13/run-1/results.json>) · [旧校验墙钟](<N:/YGO-Kito/.cache/backend-closeout-20261201/order13-identity/before-wall.json>) · [新校验墙钟](<N:/YGO-Kito/.cache/backend-closeout-20261201/order13-identity/complete-wall.json>) · [完整性回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order13-identity/tests.log>)

在 `e04ff92` 的正式 CLI 上，同一冻结 BO3 计划完整执行两次。两次均完成宿主换备，第一局 74 次决策、第二局 251 次决策，逐局原生终局和重放通过，对应的两个轨迹哈希逐一相同。[双次逐局对照](<N:/YGO-Kito/.cache/backend-closeout-20261201/order13/cli-final/comparison.json>)

复用 Ice WindBot 执行器、冻结配置、原生终局和录像。用电子龙配对、四个种子、两个座次做回归，再按时期合法牌表、执行器能力及 BO3 换备验对手资格。ygo-agent 只在双方支持的卡、规则、合法菜单及席位观察交集上参与比较。列对手强度、配对结果、分对手置信区间及耗时。[WindBot 档案](../tech-review/active/infra/windbot.md) · [ygo-agent](https://github.com/sbl1996/ygo-agent)

11 月 28 日审计时，决斗树 `01e05af` 的 Ice 电子龙在锁定 2207 下完成四种子、两座次，8/8 正常终局及录像复核。工程策略 3 胜 5 负，胜率 Wilson 95% 区间 13.7%–69.4%，单局总耗时中位 113.15 秒。`fdb7c3e` 验证宿主 BO3 的有效换入、换出及两局录像。客户端实际主动换备和机器人随机源可复跑性仍缺证，回执的 `strength_qualified` 为 false。ygo-agent 仍按设计中的可比交集准入。[配对回执](../../../.cache/duel-order13-20261128/paired-2207-final-results.json) · [宿主 BO3](../../../.cache/duel-completion-20261128/ice-host-bo3/results.json)

<a id="task-14"></a>

### 14 · 基础连招的资源取舍

**12 月 1 日集成核查。** 正式入口按共同起手比较确定路线与随机终端，统一估计己方资源。2207 冻结路线以 64 样本复算，盲堆得分 1.6328125，确定融合为 1.0，所选主干与历史 8,192 样本一致。2210 神碑真实参考牌表从反馈硬检查进入，锁定原生主干实际支付十张里侧除外并抽两张。30 秒预算耗时 10.728228 秒，128 个终端样本的统一资源分为 1.0，原生重放通过。实战选线收益待独立对照。[2207 对照](<N:/YGO-Kito/.cache/backend-closeout-20261201/order14/legacy-recheck.json>) · [2210 参考牌表](<N:/YGO-Kito/.cache/backend-closeout-20261201/order14/real-extra.json>) · [工程回执](<N:/YGO-Kito/.cache/backend-closeout-20261201/order14/REPORT.md>)

截止时间覆盖源文件校验、采样循环和追加搜索。0.40、0.75、1.50 秒三档因剩余时间不足以承担锁校验，实际在 0.049 秒内返回。2、3、5 秒三档启动搜索，实耗分别为 1.949652、2.861392、4.755721 秒。六档均提交零个游戏动作，到期未决均排除出能力负例。9 个安全模块共 52 项通过。[启动预算](<N:/YGO-Kito/.cache/backend-closeout-20261201/order14/three-budgets.json>) · [已启动搜索](<N:/YGO-Kito/.cache/backend-closeout-20261201/order14/running-budgets.json>) · [定向回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/logs/order14-frozen.log>)

取得对应授权后，用首次准入牌表或通过硬检查的反馈版本核对起手和分段目标。唯一合法动作直接推进，关键分岔从同一起手、相同预算比较终场、手牌、已用次数及后续兑现。已知总体下的不放回盲抽用超几何概率，实际命中与支付进入后续状态。分别处理正常无路线、待定和中断，回执按候选及版本去重。对照首条合格路线和额外搜索，在留出起手测达成率、资源留存、引擎推进数以及关闭额外搜索后的收益。[CB 推演与反馈](../current/design.md#5-基础与进阶-cb)

11 月 28 日审计时，决斗树 `64138f1` 已把分段路线绑定到原生结算。2207 工程样本完成 3 段、19 次原生响应，打断样本经原生录像复核且无重复回执。`e3c7792` 在四组独立固定起手上比较首线和有界搜索，均未达到目标，分别提交 41／339 次动作。追加搜索的已发原生工作收尾使实测达到 20.67–22.53 秒。仍需在首次准入／反馈版本的代表性牌表上验证路线收益和时限。[分段证据](../../../.cache/duel-completion-20261128/cb-native-verified/construction-route.json) · [原生留出](../../../.cache/duel-completion-20261128/cb-final/holdout-results.json)

2026-11-29，统筹树 `498bc8e` 对 Gemini v5 原牌表完成正式入口核验。直出鲁莎卡和水仙堆 8 共享单雷诺起手。固定线按确定结果计分，盲堆复用终端样本取分，正式入口按同口径资源分下发盲堆。此项通过该牌表的赛前验证和分段交付，留出牌表和实战选牌仍待验。[计分与运行证据](../development/coordinator-model-group.md#2207-基础-cb-实测)

<a id="task-15"></a>

### 15 · 可观察的对手阻抗

**12 月 1 日集成核查。** 实际渲染只接受可见席位与同一合法窗口绑定的时间证据；投影及无界面观察保留不同来源，缺测保留未知。接口和有界决斗等共 45 项定向通过。客户端真实渲染一致性与对局收益待验。[定向回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/logs/order15-16.log>)

在给定时期、公开资源、席位可见窗口与平台下估计出手率，稀疏组回退粗分组。记录可辨时分别估计持有、可用、实际发动。在独立对局上与固定风险系数比较 Brier 分数、可靠性、罕见窗口样本数及选招收益。单独对照平台真实可见的等待迹象；对手暗牌及未公开菜单排除在输入外。[玩家视角](../tech-review/active/custom-methods/player-view.md)

11 月 28 日审计时，决斗树 `d584517` 已接公开窗口和稀疏回退。2207 留出 105 个窗口，罕见窗口 68 个，实际发动 5 次。Brier 为固定系数 0.08631、仅窗口 0.04581、加入无界面时点 0.04637。四对选招实验有两对改选，两路各胜一局。无界面时点贡献、客户端真实渲染等待的一致性和选招收益仍待实测。[校准与配对回执](../../../.cache/duel-order15-20261128/heldout-2207/results.json) · [决斗运行时](../../../worktrees/ygo-duel/_publish_20261030/docs/development/duel-decision-runtime.md)

<a id="task-16"></a>

### 16 · 合法策略与有界决斗搜索

**12 月 1 日集成核查。** 在统一候选核查复用的隔离推理进程、失效菜单回退与有界分支，并按真实使用统计材料、费用及当局有效换备。工程回归覆盖正常接口；独立策略、实战胜率收益及真实低频阈值仍需代表性样本。[决斗回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/logs/order15-16.log>) · [用卡与反馈](<N:/YGO-Kito/.cache/backend-closeout-20261201/order17-18/audit.md>)

复用现有动作评分、PPO 与局部 Expectimax。同牌表、对手、座次、合法菜单及预算下比较直接策略和关键窗口搜索，测改选动作、配对赛果、额外推进及 P95 响应时间。异步结果复核窗口、实体、已付代价、共享次数与合法菜单，失效时采用当前合法动作。扩大搜索的依据是独立收益及实测时延。[决斗规划](../tech-review/active/custom-methods/duel-planning.md)

决斗侧复用实际动作与原生结算记录，按当局实际牌表汇总己方卡片使用。验收覆盖换备后才进入统计、卡片作为素材或费用使用、一局内重复事件去重，以及已有构筑优化反馈触发时附上严重低频的卡和统计依据。[实战用卡反馈](../current/design.md#duel-card-use-feedback)

11 月 28 日审计时，`e7c2f26` 通过精确整组白名单及隔离原生 CUDA 验证。四对冻结小局的响应轨迹一致，搜索在 30 个窗口估计 134 条分支，额外引擎推进为 0。两路各胜一局，P95 为直出 43.31 ms、搜索 89.70 ms。一次当前轨迹 PPO 更新验证终局头参数变化和保存恢复。两局原生 BO3 用卡回执确认换备纳入和按局去重，达到低频阈值所需的样本尚缺。独立选择／胜率增益及与统筹合入待验。[配对数据](../../../.cache/duel-completion-20261128/isolated-full/paired-results.json) · [PPO 更新](../../../.cache/duel-completion-20261128/isolated-full/training-proof.json) · [BO3 用卡](../../../.cache/duel-completion-20261128/isolated-full/bo3-card-use.json)

<a id="task-17"></a>

### 17 · 统筹的边际预算收益

**12 月 1 日集成核查。** 当前 CLI 以新的隔离账本重跑 goal.submit、work.dispatch 与 goal.read，读回归档已关闭小局的 197 个本席决策窗口，终局胜方 1、原因码 1，目标完成；源索引副本前后 SHA 相同。专项另验依赖与优先级、同会话限时保存/恢复、实战用卡归入构筑调整或策略复盘。正式课程的边际收益和低频阈值仍待验。[入口与回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/order17-18/audit.md>) · [真实复盘](<N:/YGO-Kito/.cache/backend-closeout-20261201/order17-18/replay.json>)

2026-11-28 按用户本轮指令启动统筹模型。首阶段复用[统一设计第 7 节](../current/design.md#7-统筹模型)的课程派工入口，登记经宿主筛选的动作和额度方案。评分与选择写入 SQLite，执行回执关联同一次派工及已收回的评估结果。成对拟合要求同一决策输入、两条已执行结果和共同预算，现有概率登记继续对应原评估口径。[课程接入](../development/coordinator-model-group.md#课程逐候选派工)

11 月 28 日审计时，Windows CPU 定向回归 82 项通过。合成评估覆盖逐候选排序、权重回读、冻结结果回收、回执幂等以及重启后补收结果。附加联合测试因 Windows 目录访问被拒未通过该环境验证，锁定 Linux CI 待验。[定向回归记录](../../../.cache/coordinator-cycle-20261128/cpu-regression-coordinator.log)

第二阶段在现有台账增加版本化工作目标、依赖、待答、优先级、同级轮转和分资源额度。独立复盘和需求解释使用已有记录和解释器，冻结评估使用原租用入口。回执归入启动版本，同一冻结窗口的相同种子可引用已有结果。课程采集用卡并按候选职责审阅分流，正式赛果与战术复盘同源关联。已删除两份早期辅助评估重复脚本，课程辅助评估由 `model_auxiliary` 维护。[工作目标与复盘接口](../development/coordinator-model-group.md#工作目标与任务执行)

阶段验收的真实归档回读覆盖一个已关闭小局的 197 个已采样窗口，以及已验证 BO3 的两局用卡、按小局去重和换备纳入。用同批软件样例核对极端对策保留、正常低效槽位送构筑及操作问题派出复盘。真实低频阈值校准仍需要足量可比样本。[归档回读](../../../.cache/coordinator-work-20261128/archived-evidence.log)

11 月 28 日审计时，本轮 Windows CPU 定向回归 118 项通过。Windows 返回 WinError 1314，符号链接专项缺少创建权限。锁定 Linux CI 待验。[回归记录](../../../.cache/coordinator-work-20261128/cpu-regression-final.log)

第三阶段接入完整构筑、路线核查和固定牌表 BO1 训练。构筑复用可恢复会话并回收候选与 Gate，路线核查绑定原始牌序和证据摘要，训练以授权课程的实际小局和参数更新结算，保存前后策略的冻结窗口。课程可执行同场景的冻结对照，提交的终局回执归入原训练任务。[宿主工作入口](../development/coordinator-model-group.md#工作目标与任务执行)

第三阶段 Windows CPU 定向回归 128 项通过。归档原生回读复核了 197 个决策窗口和两局用卡，原索引未改动。锁定卡库下的 2207 路线重查保持输入牌序和证据摘要，旧静态回执归为待证据。完整 2207 卡池的隔离构筑接入了 12,329 张卡，在线时限到达时保存阶段候选和检查点，Gate 尚未评价。[定向回归](../../../.cache/coordinator-execution-20261128/cpu-regression-128.log) · [归档回读](../../../.cache/coordinator-execution-20261128/archived-evidence.log) · [路线重查](../../../.cache/coordinator-execution-20261128/native-route-review.log) · [完整卡池构筑回执](../../../.cache/coordinator-execution-20261128/native-construction-fullpool-console.log)

锁定 WSL CPU 对 `ea850bf` 精确检出运行 1,625 项，共 28 个失败、31 个报错及零跳过。对前一版本 `b5f38ab` 复跑全部 51 个涉及用例，覆盖原检查中全部 55 种不同失败表现，其余为白名单中的重复执行。统筹、构筑宿主及课程适配的 WSL 定向检查 71 项通过。全量白名单及主分支集成仍待通过。[锁定 CPU 收据](../../../.cache/coordinator-execution-20261128/locked-cpu-ea850bf61813728c79a8564e775a234eb641d9d9/results.json) · [前一版本对照](../../../.cache/coordinator-execution-20261128/prior-failures/comparison.json) · [WSL 定向检查](../../../.cache/coordinator-execution-20261128/locked-cpu-extra.log)

宿主增加独立参考牌表绑定后，`7160ac5` 精确检出的 WSL 定向回归 105 项、Windows 补测 27 项通过。完整卡池构筑将 `main-01-source-v1` 绑定为独立参考。搜索到期后继续收尾评分，首个候选累计枚举 1,205 个条件补全，最终在第 30 号检查点暂停隔离会话。四个候选的评分待完成，Gate 未评价，宿主可按原执行 ID 回读该暂停点。[参考配置验收](../../../.cache/coordinator-execution-20261128/locked-cpu-reference.log) · [检查点回读](../../../.cache/coordinator-execution-20261128/native-construction-referenced/paused-reload.json)

11 月 28 日审计时，在当前 main 的隔离索引试套统筹增量有路径和版本不兼容。补齐 Git 对象后，在已通过全量白名单的决斗提交 `e7c2f26` 上也确认了构筑、课程、接口及资料冲突，尚未形成通过全量门槛的合入候选。[main 兼容性回执](../../../.cache/coordinator-execution-20261128/main-compatibility-probe.log) · [决斗基线三方检查](../../../.cache/coordinator-execution-20261128/probe-duel-integration-complete-blobs.log)

真实收益采用同一冻结输入下已执行的任务对。宿主通过 `ranking.dataset` 导出双方完整且同预算可比的已判定回执。通过 `coordinator-rank-evaluate` 按硬目标划分拟合和留出任务，比较固定调度的每小时问题解决数、选择质量和等待时间。旧台账缺少等待测量时仍可导出拟合样本。[统筹模型](../tech-review/active/custom-methods/coordinator.md)

隔离实验采用两副工程牌表和 30 秒共同上限，实跑 12 个有原生终局的 BO1，形成 4 对任务。两对拟合，两对留出。留出按事前登记的先后手问题计，排序器取得 4 个结论且两次均选中优先方案，固定最小额度调度取得 2 个结论且两次均选择另一方案。排序器／固定调度的执行时间为 15.17／4.67 秒，平均排队为 1.03／5.10 秒。按本轮交替次序串行采集的实测执行和排队合计，每小时折算为 836／484 个结论。等待随采集次序变化，覆盖范围为一次与两次评估的额度选择。代表性工作目标和跨任务收益待实测。正式课程、原暂停构筑、基础 CB 实跑与 run-007 沿各自授权和暂停点管理。[事前协议](../../../.cache/coordinator-execution-20261128/native-ranking/plan.json) · [留出结果](../../../.cache/coordinator-execution-20261128/native-ranking/heldout-results.json)

2026-11-29 通用工作目标接入可执行候选评分。沿优先级、同级轮转、依赖和资源额度确定可派任务，保存目标内评分、所选工作、等待和执行时间。课程权重沿原协议恢复，通用工作权重由可信宿主加载。Windows 定向回归 25 项通过。[宿主入口](../development/coordinator-model-group.md#工作目标与任务执行) · [定向回归](../../../.cache/coordinator-finish-20261128/directed.log)

通用排序使用四份归档真实终局的席位决策记录，两份拟合、两份留出。每对预算 10 秒，比较定点复盘与整局复盘或需求解释。留出均使用事前固定的动作身份及备选菜单计数。排序器／申报顺序分别解决 4／2 项，执行 2.106／0.527 秒，平均等待 0.026／0.024 秒，按本轮串行采集折算为每小时 6,672／12,523 项。整局复盘对的两侧均解决 2 项，实测相差约 1.4 毫秒。另一对只有定点复盘产出目标答案。正常 CLI 在第五个归档目标重载权重，选取定点复盘并返回两项答案。该结果覆盖归档复盘和已有评估预算对照，正式课程上的跨任务吞吐仍待实测。[事前协议](../../../.cache/coordinator-finish-20261128/work-ranking/plan.json) · [留出计算](../../../.cache/coordinator-finish-20261128/work-ranking/heldout-results.json) · [CLI 重载回执](../../../.cache/coordinator-finish-20261128/work-ranking/reloaded-cli-receipt.json)

2026-11-29 的早期隔离试验从第 30 号检查点继续评分。在第 96 号检查点，首个候选记录 1,210 个未知条件，v30 评分器有 2^1210 种赋值待遍历，已访问 3,346 种且分数上界仍未知。会话按原检查点协议暂停。统筹宿主增加 `--work-seconds`，到期请求保存并等待检查点提交。一次 20 秒执行窗口实测用时 33.85 秒，原会话从第 101 号恢复并保存至第 102 号，四个候选及原任务身份保留。定向覆盖时限到期与原执行恢复。该隔离任务的 Gate 尚未评价。[评分规模](../../../.cache/coordinator-finish-20261128/2207-calculation-size.json) · [时限与恢复测试](../../../.cache/coordinator-finish-20261128/deadline-tests.log) · [宿主保存回执](../../../.cache/coordinator-finish-20261128/2207-bounded-receipt.json)

2026-11-29 后续指令使用 Gemini v5 双模型与 M1 Plan C v1.3.2 作为正式下游输入。冻结原牌表重新通过 S5，统筹记录路线核查完成，决斗报告就绪并接收按资源分选中的水仙盲堆主干。第 102 号检查点仍对应上面的隔离任务。早期八项复核及其预算限制各有回执。本次验证范围到赛前接续，边际预算收益与完整对战按各自实验验收。[运行入口](../development/coordinator-model-group.md#gemini-2207-发布交接) · [S5 回执](../../../.cache/model-integration-20261129/handoff.json) · [当前选线实测](../development/coordinator-model-group.md#2207-基础-cb-实测) · [八项复核](../../../.cache/v5-basic-cb-fix-20261129/verification.md)


统筹接收决斗附带的低使用率反馈，根据卡片在当前构筑的角色、对应局面及已观察机会，先剔除仍有价值的极端对策卡，再将有依据的卡位和所需功能交给构筑优化。用一张罕见窗口对策卡及一张有正常机会但持续低效的普通卡做同批对照，核对裁决及收到的改牌意见。[实战用卡反馈](../current/design.md#duel-card-use-feedback)

<a id="task-18"></a>

### 18 · 四角色 LoRA 与标准注入

**12 月 1 日集成核查。** 修复整组保存过程中误拒绝已停用角色。四角色全部或交错停用时，整组状态可在新对象冷恢复；各角色停用时的有效权重逐张量等于原基模，重新启用后逐张量等于原适配输出。活动课程入口继续要求启用。五项定向通过，采用冻结基模与非零适配器张量夹具。本轮未运行正式训练。跨机制等预算迁移独立验收。[整组回归](<N:/YGO-Kito/.cache/backend-closeout-20261201/logs/order18-disabled-after.log>)

保留四角色适配器和冻结基模的启停、保存与恢复。有新模型或适配器交换需求时，在一个角色的一组线性层上对照 PEFT。用相同低秩权重核对输出、停用后的基模输出、重载后下一步优化器与参数更新。对至少两套机制不同、未针对训练的牌组，以相同微调预算比较基模加适配与同结构随机初始化。按验证范围决定是否迁移。[LoRA 工程](../tech-review/active/custom-methods/lora.md)

`fdaefe4` 的 `AdapterSession` 已接 `lora-group-cpu` 与角色组恢复。四角色各完成两次实际更新，基模保持冻结，适配停用后输出逐张量恢复，原生对局可在恢复后复现。同预算的跨机制迁移对照待做。PEFT 的对照沿适配器交换需求触发。[M3d 工程实测](../reports/2026-10-23-lora-handoff-m3d.md) · [课程适配器](../../src/ygo_kito/course_models.py)

## 共用实现与验收

<a id="rule-assets"></a>

### 规则与时期资源

决斗树提供时期资源、原生执行与重放接口，构筑树负责结构化效果、库存、候选与评价，统筹树负责需求、认知、课程、共享依赖、CI 和发布。认知为构筑从完整时期池筛卡，使用实际发行日、当期禁表、勘误与别名，优化消费候选卡池。2207、2210、2610 截止分别为 2022-09-30、2022-12-31 和 2026-11-01（含日本当日正式 OCG 发售）。一个时期的运行依赖本期完整资产。资源清单绑定核心 ABI、Lua、构建选项、卡库、脚本及公共 helper、规则版本和本地修订。更新在 staging 核对传递依赖与兼容性，重建受影响记录，复验后原子切换；在途任务仍用所绑定的资源快照。[时期运行](../development/period-runtime.md) · [统一规则设计](../current/design.md#共享规则资产的版本)

三树分工直接落实到消费者：决斗维护 native／period_runtime 和合法动作接口，构筑维护 BuildTask、库存与 Evaluation，统筹维护 construction_request_intent、课程、认知与共享依赖。共享文件由其归属树维护，新接口由消费端接入验证。

静态层用 Tree-sitter 定位属性、注册、回调、常量和已有可靠摘要。动态召唤手续、选择、支付及结算复用锁定内核执行的原 Lua 和公共 helper。记录保留身份、别名、Clone 与共享次数、条件和限制作用域、费用阶段、对象或处理时选择、区域、数量及替代关系。SetTarget 是回调绑定，取对象要核对标志和选择；SetCategory 是元数据，chk==0 只检查可支付。多窗口共享收益只计一次。相关规则变化验证词典导出、真实入口读回、异主题正反例及实张分配。全池扫描用于资源覆盖，具体用途由配置、适用条件和库存决定。正式词典使用现有 `build_effect_block_dictionary.py`、`audit_card_library.py`、`check_card_library_repairs.py`。[效果字典](../tech-review/active/custom-methods/effect-catalog.md)

### 计算、恢复与性能

从正式 2207 请求启动时绑定 checkpoint、model-binding、environment、workspace、实际时期资源与原请求文本。使用 `scripts/run_construction.py --period 2022-07 --device cuda:0 --candidate-budget 5` 及原请求参数；独立输出落在 N 盘任务缓存，恢复用同一任务的 `--resume`。CLI 和服务都核对请求名额与实际物化数。

首次准入沿设计书的 P/V1/V2/S、D1–D3、K/E、主副轴、同名折算和 Side 净边际使用统一 Evaluation。覆盖 40–60 张 Main、零／少量／资源型 Extra、空与非空 Side，以及控制、陷阱、展开和混合构筑。按真实共同需求约束；同义拆分、Clone、跨区重复引用不得增加分数。每轮完整候选含原构筑最多五副；开发时间片保存活动游标，在线到期停止增加候选并排空当批，正式导出获选的一副。[构筑流程](../current/design.md#3-构筑流程)

缓存分开绑定效果记录（时期及脚本／helper／抽取器版本）、规则事实（状态、前提、席位、来源）、库存（牌表、区域、关系与实体）、统一评价及独立参考（范围、政策、主题和全部相关事实），模型表示另绑权重、设备及 dtype。语义相同才复用计算，为本任务重新绑定身份。规则变化从受影响的连通分量重算，共享次数、非线性计分族和跨区资源保持共同作用域；安全界剪枝及稳定取舍用小图穷举核对。持久缓存限容、原子写入，丢失可重算。gzip 检查点保存真实候选队列、分支、已完成分量和内部游标。区分无进展、资料缺口、正常失败、运行错误及用户暂停。

构筑在顺位 03 的完整请求核对整轮时延；认知在顺位 08、10、11 的冻结评估中核对批处理与预测消费，决斗在顺位 13、16 核对合法动作吞吐与尾延迟。GPU 批处理候选／编辑、同图查询与模型前向。固定形状数值聚合计入同步和传输再决定放置，AST、变长搜索与原生结算按实际宿主执行；决斗并行按独立进程隔离全局回调。相同模型、输入、dtype、预算及政策下比较冷／热整轮，分别报告输入准备、CPU 求解、GPU、参考、存档和总耗时、RAM／显存、同步次数。门槛附近核对结果和排序。认知使用绑定的独立环境和实验身份，开发、选模、校准及独立终验按来源／机制隔离。[CUDA 运行](../development/cuda-runtime.md) · [认知设计](2026-11-14-cognition-design-and-training-proposal.md)

<a id="integration"></a>

### 软件集成

已完成接口由提供方提交，消费方在真实入口验证。使用实际 main 与专项提交组成依赖完整的候选，在锁定 WSL CPU 环境运行 `OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 "$CPU_PY" -B scripts/check_merge_candidate.py --output "$VALIDATION_CPU_DIR"`。输出位于 N 盘项目独立缓存。精确检出白名单要求零失败、零报错、零跳过；定向测试和带工作区补丁的结果各自标明。合入 main 须有有效授权和最终提交 CI 通过。集成后在 main 复验受影响的生产调用、规则、评价、恢复与适用的 GPU 或跨树接口。按真实依赖交付，各项软件结果、main 集成和正式能力分别记录。[安全 CPU CI](../development/safe-cpu-ci.md) · [仓库协作约定](../../AGENTS.md)

### 正式课程与产品交付

1. 正式课程获准后按 2207→2210→2610 恢复原 CUDA 暂停边界，核对模型、优化器、RNG、资源、数据和游标。PPO 只用适合当前策略的采样，历史 bot／回放轨迹按其证据作独立监督。慢档至少 1,000 个完整大场，BO1／BO3 为 600／400。约 100 GPU 小时按现行设计分配并记录安装、空转、评估、失败和有效更新。20／50 局反馈按事前预测与实际有效观察触发。[训练与预算](../current/design.md#预算阶段与资源) · [课程恢复](../development/training-handoff.md)
2. 独立评估冻结模型、参考、对手、牌表、种子、座次与统计政策。2207 和 2210 各验至少 200 场外战 BO3 及 200 场强参考内战 BO3，含换备、分对手结果及 95% 置信区间。外战至少 60%，内战接近 50%。2610 按实际小局验先手严格高于 49%、后手严格高于 39%。内战容差、2610 配额和预测偏差窗口在相应阶段确定。四角色分别验证实际更新、恢复和跨机制迁移。[正式能力验收](../current/design.md#正式能力验收)
3. 统筹从集成版本运行 `deployment_prepare.py bundle / verify / preflight`，与构筑服务、社区客户端、引擎、资源、模型、依赖、许可和可回退版本一起交付。目标 PC 实机完成安装启动、真实请求与 YDK 读回、CB、对局和 BO3 换备、支持的回放、保存重启、资源更新及回滚。测冷／热启动、构筑 3–30 分钟目标、决斗动作约 1–3 秒目标、中位数、P95/P99、超时与内存。对外分发前核实各组件及数据许可；产品硬截止、UI 实施模型与分工在产品阶段确定。[部署操作](../development/deployment-preparation.md) · [产品与社区互操作](../current/design.md#10-上线前的-ygopro-接轨)
