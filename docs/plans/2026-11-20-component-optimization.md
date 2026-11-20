# YGO-Kito 前 18 项优化方案

2026-11-20。沿用逐项复核的原编号。当前实施范围是构筑及其使用的共用资源。认知训练、决斗和统筹的条目写明何时值得投入。第 19 项按用户决定搁置。本次已完成退役资源清理、存档核查和需求入口验证（6 项定向测试通过），其余为优化方案。

[技术档案](../tech-review/README.md) · [统一设计](../current/design.md) · [总方案及各包验收](2026-11-12-comprehensive-optimization-plan.md) · [机械执行方案](../reports/execution/2026-11-12-comprehensive-optimization-execution.md) · [认知专题及已确认的 D1–D3](2026-11-14-cognition-design-and-training-proposal.md) · [原编号及轴匹配实算](../../../.cache/design-review-20261120/技术与设计逐项复核.md)

## 首次交付改从真实构筑请求出发

11 月 19 日，2207 时期池有 12,237 张卡。对珠泪独立参考及四副候选用同一版本 v37/b33 复算，未知记录分别有 90、72、84、125、84 条，五副均无确定的最终分 S，四副候选的静态准入判定（Gate）均待定。四个候选的 365 条未知中有 169 条关联三份特召限制脚本。一个限制会在多种用途上重复出现。这个计数能定位评分受影响的位置，无法据此推出有 169 项规则待编写，也无法估算修一张卡会让多少牌表合格。[冻结评价](../../../.cache/successor-review-20261119/assessment.json) · [卡库、别名、脚本与词典取证](../../../.cache/successor-review-20261119/community-source-trace.json)

11 月 20 日只读打开以下五份内核存档，核对各自保存的候选批次。这里的“固定任务入口”属于构筑工作包 W06 的改动单元 16，与本文第 16 项“固定资源匹配”是两件事。

| 实际存档 | 修订及待评批次 | 对旧负绑定的观察 |
| --- | --- | --- |
| [珠泪正式试跑](../../.cache/tear-formal-fresh-20261112/output/kernel.json.gz) | 修订 28，4 副，顶层停止原因为 `user_pause` | `binding_errors={}`，有队列和游标 |
| [completion](../../.cache/construction-handoff-20261112/2207-gpu-completion/kernel.json.gz)、[scoped-effects](../../.cache/construction-handoff-20261112/2207-gpu-scoped-effects/kernel.json.gz)、[theme-priority](../../.cache/construction-handoff-20261112/2207-gpu-theme-priority/kernel.json.gz) | 修订分别为 7、4、7，各有 2 副 | 三份的 `binding_errors` 均为空 |
| [recheck](../../.cache/construction-handoff-20261112/2207-gpu-recheck/kernel.json.gz) | 修订 3，无待评批次 | 这份存档没有负绑定可供迁移 |

改动单元 16 曾复现“40 张怪兽”任务被可选的“交换 LP”粗图挡在评价之前，留下 1 项定向检查和 88 项相邻检查。保留已查实的入口修正。旧批次兼容只在读到相关旧记录时进入第 2 项，或在 W06 验收时以准确重建的旧格式覆盖。上述存档与五副冻结评分属于不同流程，两者没有给出用旧绑定修复解释评分未知的依据。[改动单元 16 原始接续记录](../../../.cache/construction-optimization-20261114/w16-fixed-task-entry/continuation.md)

1. 开始前确定一个已登记的真实 2207 请求、完整时期卡池、任务硬要求、资源版本及原有参考政策，经 `scripts/run_construction.py --request … --period 2022-07` 从正式构筑入口运行。有指定参考就独立评价，无指定参考就沿用既有政策。固定输入以后，依次查出哪个原生规则已经有答案，在哪一层丢掉了它。
2. 以产生阻塞的规则能力组织工作。优先复用已有卡库与时期索引、原 Lua、公共 helper、规则内核、合法菜单与已有动作重放，再接到现有库存分配及评分。开发样本按共用接口取材，另留不同主题、从未参与开发的同机制卡，测正例、反例及前提改变。“老老”和“灰流丽”保留在历史回归里。
3. 在原请求上交付一副获选 YDK，复读主牌、额外和副牌张数及卡号，附完整 S、实际 Gate、获选理由和停止原因。若仍未决，回到第一个影响本次决定的真实缺口。原珠泪五副沿 W03 独立验收。达到和低于参考门槛均为有效历史判定。正式课程仍处于原暂停点。[现有构筑验收](2026-11-12-comprehensive-optimization-plan.md#102-工作包剩余交付与验收)

## 可以直接简化的部分

### 1. 多语需求解释

沿用 `construction-interpret`、宿主时期、别名表和数量解析。先打通一条实际需要的扩展约束，例如起手或终场数量，从原话、正式任务、候选筛选一直核对到最终说明。歧义和暂未支持的字段沿既有输出返回。用含“最新”、多个可选时期、精确与至少数量、异名同卡的中英日同义请求对照，复验原三期正式请求。Qwen 试验已清理。11 月 20 日正式命令对“2207 珠泪”给出 2022-07、珠泪哀歌和待补的正式任务类型。Google 辅助方式见后文。[结构化合同](../tech-review/active/custom-methods/construction-intent.md) · [入口测试](../../tests/test_construction_request_intent.py) · [退役记录](../tech-review/archive/2026-11-qwen-local-intent.md)

### 2. 固定任务进入统一评价

沿 `construct_task` 和现有填卡入口按原请求区分必需路线、可选粗图与真正的牌表错误。完整合法牌表遇到可选图不适配，继续使用实际库存评价，并记下哪条推断缺依据。恢复时仅重评受旧语义影响的负绑定，保留原候选顺序、已评身份、游标和暂停原因。验三种输入，即新建固定任务、含新旧或有效与过期绑定的旧批次、有明确路线或非法牌表的反例。普通存档应照常读回。恢复测试用隔离副本，核对结果包含实际评价和停止原因。[现有入口修正](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_fill.py) · [W06](../reports/execution/2026-11-12-comprehensive-optimization-execution.md#w06五候选停止条件和优化学习)

### 3. 候选与参考少做重复计算

提交换卡差异后再物化，每轮含原构筑最多五副。复用已有词典记录、同语义参考计算与受影响用途索引。缓存至少区分有效时期资源、政策、牌表、用途及会改变答案的状态前提，恢复时另绑当前任务的回执身份。先在同一真实轮次比全量冷算与命中缓存，再改一条相关规则检验必要失效。对比分值、区间、Gate、排序、物化数、墙钟耗时及峰值内存。已有 404→4 副和 1.209→0.685 秒是合成结果。[构筑与库存档案](../tech-review/active/custom-methods/construction-inventory.md) · [既有工作量和计时](2026-11-12-comprehensive-optimization-plan.md#23-运行证据与优化重点)

### 4. 求解前只扫一次变量表

构造“区域 × 卡号”变量时，同步记录区域及 CDB 同名键对应的变量列，再按既有顺序生成稀疏约束。复用 SciPy/HiGHS、现有候选池、三区共享禁限和编辑目标。用多个区域共用同名额度、空组和冲突任务，逐行核对旧新矩阵、上下界、目标、可行性及最优值。多解时对照合法性和既定选择策略。分别计矩阵准备、求解及整次请求的耗时，现有求解器计时在准备后才开始。[约束构建](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/build_semantics.py) · [求解器档案](../tech-review/active/data-ai/scipy-milp.md)

### 5. 认知成员概率整批解码

`predict_saved` 已经按批做模型前向。同一成员 logit 目前为了写概率及判阈值两次执行 sigmoid 和标量转换。整批算一次概率，转回主机一次，使用同一结果判 0.5 和生成成员顺序。对冻结的 b19 原始预测复核标识、概率误差、0.5 边界和最终指标，再在同设备计评估耗时。无需训练新权重。[解码入口](../../training/axis_generic/train_v3.py) · [PyTorch 调优指南](https://docs.pytorch.org/tutorials/recipes/recipes/tuning_guide.html)

### 6. 先使用录像中可辨认的牌表

已有 153,512 个 YRP 条目、103,722 个去重牌表身份。先从已有索引读可识别的 Main/Extra 及数量，来源、对局和近重复牌表成组划分，缺失 Side 或身份不明的卡保留未知。牌表和共现可以生成待审的认知候选。需要训练具体动作时，才对相应片段匹配核心、时期、席位观察和合法菜单。与同数据同预算的静态基线比较加入动作监督后的收益，同时报告卡表覆盖、能重放的窗口比例和排除原因。[YRP 档案](../tech-review/active/data-ai/yrp.md) · [认知训练资料](2026-11-14-cognition-design-and-training-proposal.md)

## 仍需完善设计的自研部分

### 7. 同一规则事实供候选和参考分别使用

共同条件按规则版本和适用范围保存一次。每副牌再决定哪张实卡、哪个用途、何时受限及能否替代。在同一可行条件下计算候选 S 与 0.8 倍独立参考 S 的差值。正负边界、评价完整性、牌表合法性和原任务硬要求在 Gate 中分别检查。对同规则、不同库存的两副牌，核对实际受影响的用途、替代后的分值及差值区间。Side 按同一方向比较换入前后完整配置，保留净损失。可共享的事实应收窄有依据的区间，无见证的情形继续留未知。[统一评分设计](../current/design.md) · [功能评分档案](../tech-review/active/custom-methods/functional-scoring.md) · [库存与评分实际消费](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_layer_flow.py)

### 8. 跨效果发现轴和机制包

项目已确认最小路线、可替代启动或增强件以及实际投入分别表达。沿原 `analyze_deck` 入口，将前一步实际提供的资源接到下一效果的需求，例如“检索融合牌 → 有可用素材 → 本窗口可融合”。允许合法地跨 `function_ref`，逐步核对区域、数量、费用、共享次数和时序，预留搜索预算与未展开原因。先比同预算下自然提案能召回几个正确包，再在完全相同的候选上比较确定性排序和 GNN。独立的 `assess_unit` 可检验给定单元。b19 的 9 个正情境只有 1 个精确自然提案命中，来源均衡召回 8.33%，且输入提供过 UnitSpec。下一次盲评从输入移除答案成员，按来源及机制留出，报告成员、副本和分支。[故障定位](../reports/2026-11-14-cognition-core-diagnosis-and-remedy.md) · [候选扩展](../../src/ygo_kito/multifactor/axis_candidates.py) · [已确认设计](2026-11-14-cognition-design-and-training-proposal.md)

### 9. 构筑双模型用同任务的真实偏好训练

目标模型给骨架，优化模型给编辑及顺序。仅从同任务、同政策下满足硬条件、经过完整统一评价且 S 严格可比的两副自然候选提取偏好。分别保存候选身份、比较依据和消费过的样本，平局保留原结果。正式暂停点两个角色的更新数为 5／0。先核实真实样本可去重、续接，再在已允许的隔离工程条件下验参数确实更新。留出新任务上用相同骨架、卡池和五个名额，比较确定性换卡和模型提案能获得的最高有效 S。若评价竞技收益，另做固定驾驶、对手、种子及座次的配对对局。[构筑模型档案](../tech-review/active/custom-methods/construction-rankers.md) · [偏好入口](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_learning.py)

### 10. 基础连招比较合法分岔的资源取舍

复用已能在内核核实的同调、超量路线与重放。唯一合法动作直接推进。有意义的分岔从同一起手和预算各走一条，记录终场、手牌、已用次数及下一段可兑现的资源。明确总体、命中张数且等概率不放回的盲抽，用超几何概率，实际命中、支付和共享次数进入后续状态。以“直走首条合格路线”为基线，在留出起手上比较达成率、资源留存、后续实际兑现与内核推进数，再测关闭额外搜索时学到的策略还能保留多少收益。[CB 档案](../tech-review/active/custom-methods/basic-combo-search.md) · [分段路线及预算](../current/design.md)

### 11. 把对手阻抗估计与实际可观察行为对齐

先估在某时期、公开资源、席位可见窗口和平台下的实际出手率，稀疏组回退到更粗分组。“持有”“能用”“选择发动”分别建模，只有记录能区分这些状态时才分别估计。用现有固定风险系数作基线，在独立对局上检查 Brier 分数或可靠性分组、罕见窗口样本数及选招收益。再单独加入各平台确实向玩家显示的等待迹象做对照。对手真实手牌及未公开菜单不会进入策略观察。[现行风险估计](../../src/ygo_kito/duel_planning.py) · [席位观察](../tech-review/active/custom-methods/player-view.md) · [OpenSpiel 对局和观察](https://openspiel.readthedocs.io/en/latest/concepts.html)

### 12. 合法菜单上的直接策略先与有界搜索对照

复用现有动作评分、PPO 和局部 Expectimax。用相同牌表、对手、座次、合法动作屏蔽和预算，比较直接策略与只在关键窗口加搜索。记录实际改选的动作、配对结果、额外推进和 P95 响应时间。异步返回时核对窗口、实体、已付代价、共享次数与合法菜单，失效就使用当前已算出的合法动作。只在独立对局中观察到值得其时延的增益时扩大搜索。OpenSpiel 的合法动作／状态推进和 MaskablePPO 评估时复用相同掩码的做法均可直接借鉴。[现行决斗规划](../tech-review/active/custom-methods/duel-planning.md) · [OpenSpiel 示例](https://openspiel.readthedocs.io/en/latest/concepts.html) · [MaskablePPO 评估](https://sb3-contrib.readthedocs.io/en/master/modules/ppo_mask.html)

### 13. 统筹只学习可比较的增量预算收益

依赖、权限、固定优先级和同级轮转沿用原调度。只在同目标下有多个可做任务时，预测下一笔同等预算用在哪里。例如，再打一组对局与再核实一个关键分岔对同一目标分别贡献多少。沿现有 SQLite 保存事前预测、投入和回收结果。未执行选项的收益留空。用可重复的相近状态做配对预算实验，留出任务按单位时间解决的问题、后续选择质量和等待时间同固定调度比较。37 次更新说明通道工作，优势由这项对照判定。[统筹档案](../tech-review/active/custom-methods/coordinator.md) · [调度及证据设计](../current/design.md)

## 可以直接复用的成熟技术

### 14. 把原始规则执行接入库存和评价

- 身份与范围沿用当期 CDB、异画别名、发行日、禁限及真实任务资源清单。按本地与证据相符的核心和脚本版本定位原效果及其 helper。`SetTarget` 注册回调，`SetCategory` 提供元数据。两者都不足以独自证明特定窗口可发动或已经处理成功。[项目规则资产档案](../tech-review/active/backend/ygopro-card-scripts.md) · [同族引擎的 SetTarget 文档](https://projectignis.github.io/scrapi-book/api/functions/Effect/SetTarget.html)
- 动态规则走已有 `NativeNormalEngine.next_decision/submit` 或 `run_effect_duel`，优先重放已有合法前序。原脚本及公共函数处理条件、费用、选择和结算。针对真实缺口提问，例如“当前限制生效时，给定召唤能否实际提交并处理”或“这条连锁允许本席位在此窗口响应吗”。记录前提、动作、合法选项、作用方、持续范围和观察到的结果。阴性样本要有匹配的阳性对照，排除无资源、错时机、错席位。原生接口提供推进、消息和查询。单一局面只支持该前提下的结论。若目前消息取不到所需信息，先找已有查询或同一内核的最小只读暴露，继续保留未观测状态。[本机核心与脚本提交标识](../../configs/native-sources.lock.json) · [上游核心接口](https://github.com/Fluorohydride/ygopro-core/blob/master/ocgapi.h) · [项目原生入口](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/native.py) · [现有合法重放](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/effect_duel.py)
- 上游的 `Auxiliary.UrsarcticSpSummonOperation` 已集中注册同系列的特召限制、适用玩家与回合结束重置。`Auxiliary.damcon1` 已结合 `Duel.GetOperationInfo` 和玩家当前受到的效果判断特定连锁。这是两种可复用的入口形态。让使用它们的原脚本在相应内核状态运行，就能观察共同机制。不同脚本自定义的判定仍要按其实际回调执行。[mycard 公共 Lua 实现](https://raw.githubusercontent.com/mycard/ygopro-scripts/master/utility.lua)
- 消费端复用 `MechanismCatalog.effect_records/effect_blocks`、`InventoryDependencies`、`ConstructionLayerAdapter.evaluate_inventory` 和 `reference_inputs`。当前候选路径先调用 `_bind_mandatory_impacts`，随后合并可调用的 `quality_evidence`。补证若会改变可用实体、合法召唤或费用，必须先进入库存／限制判定，再将同一分配结果供最终评分。仅在末尾补一条证据会保留过期的分配。参考用自己的实际库存独立绑定。若当前脚本与所问历史时期有出入，按当期 OCG 卡文、裁定或勘误核实来源。[实际消费次序](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_layer_flow.py) · [OCG 官方问答](https://www.db.yugioh-card.com/yugiohdb/faq_search.action?request_locale=ja)
- 采用条件是同一实现能处理未参与开发的异主题卡和反例，且改变一个真实候选或参考的资源分配、用途、约束范围或 Gate 理由。逐个迁出已被覆盖的 Python 特判。卡号仅用于索引与测试，既有两张点名卡回到原牌表回归。Project Ignis 将同调手续集中在共用脚本，其组织方式可借鉴，引入实现要先核对同一内核接口和时期。[Project Ignis 同调公共脚本](https://github.com/ProjectIgnis/CardScripts/blob/master/proc_synchro.lua) · [本项目真实未知基线](../../../.cache/successor-review-20261119/assessment.json)

### 15. 轴匹配用 SciPy，先规定并列解的计分

认知环境的 `linear_sum_assignment(maximize=True)` 能处理矩形指派。既有 b19 的 9 个有轴情境各仅有一个真轴，与旧实现的配对及指标逐项一致。三个真轴的合成例却给出了 IoU 总和同为 2/3、成员 F1 分别为 0.375 和 0.500 的两种最优解。建议保留原协议的历史结果。新协议按目标、作用域和分支先排除不适格配对，主目标仍为最大总 IoU。精确并列时最大化命中成员总数，再以稳定身份打破剩余平局。用多目标指派的明确约束或可证明保持次序的权值编码，避免任意浮点扰动。小矩阵穷举交叉验证，覆盖多真轴、重复候选、空集、两侧数目不同及输入顺序变化。真有模型名次变动时报告两种协议的分数。仅在用到认知评估的环境引入该库。[项目匹配器](../../src/ygo_kito/multifactor/metrics.py) · [具体反例](../../../.cache/design-review-20261120/技术与设计逐项复核.md) · [SciPy 1.15.3 矩形指派](https://docs.scipy.org/doc/scipy-1.15.3/reference/generated/scipy.optimize.linear_sum_assignment.html)

### 16. 有明确数学结构的子问题交给现有求解器

三区计数、禁限和改牌幅度继续用已有 SciPy/HiGHS。另把“若干确定消耗是否各有一张独立可用实卡”拿来对照稀疏二分图最大匹配。已有快速路径的总需求量上限为 64，并能报告缺口。用瓶颈资源、多个最优分配、无解、空需求及随机小图，与穷举核对可行性、已分配的不同实卡和短缺解释，再量构图和求解总成本。带时序、归还、替代支付和共享次数交回原库存逻辑。收益不足时保留现行短实现。第 4 项优化的是建矩阵，两项可以独立决定。[现有资源分配](../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/multifactor/conditions.py) · [SciPy MILP](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.milp.html) · [SciPy 稀疏匹配](https://docs.scipy.org/doc/scipy/reference/generated/scipy.sparse.csgraph.maximum_bipartite_matching.html)

### 17. 对手与决斗基线复用 WindBot 和 ygo-agent

已有 73 个 Ice WindBot 执行器实际构造。电子龙对两个候选、四种子、两座次的 16 局 BO1 已到终局并核对重放，原结果无严格偏好。先复用这组条件作回归。按时期合法牌表和执行器能力另选对手，做配对种子、交换座次并单独验 BO3 换备。ygo-agent 的作者列出了支持牌组、策略对战环境和回放能力，只在双方支持的卡、规则、合法菜单与席位观察交集上做独立比较，报告牌组范围、强度、胜率区间与耗时。单个对手的同分不能证明构筑等强。[本地 WindBot 档案](../tech-review/active/infra/windbot.md) · [Ice WindBot](https://github.com/IceYGO/windbot) · [ygo-agent 作者文档](https://github.com/sbl1996/ygo-agent)

### 18. 保留可恢复的四角色 LoRA，有交换需求时试 PEFT

先保留已经验证启停、冻结基模、保存和恢复的四角色入口。出现新模型接入或外部适配器交换需求时，从一个角色、一组现有线性层开始，用 PEFT 的目标层注入做对照。相同低秩权重下比较输出，停用后还原基模输出，重载后比较下一步参数更新及优化器状态。四角色的基模身份和课程恢复继续由项目登记。在两套陌生机制牌组上另以等预算比较基模加适配和随机初始化，观察真正的迁移收益。单凭库支持 LoRA 不足以投入四角色重写。[项目四角色工程证据](../tech-review/active/custom-methods/lora.md) · [PEFT 自定义模型与目标模块](https://huggingface.co/docs/peft/en/developer_guides/custom_models)

## Google Decisions API 的最小试点

Google 在 11 月 11 日发布 Gemini Decisions API，模型名为 `gemini-decision-1`。同一份输入上可提交多道相互独立的判断、选择或量表题。响应给出选项概率或评分及置信度，可直接供程序分流。单请求上限 1,000 道题、共享输入最多 262,144 tokens。每道题的提示及选项计入输入，不产生输出 tokens。免费层对输入免费，Google 的价格表标示免费层数据可用于改进产品。项目有效限额以 AI Studio 显示为准。官方可用地区清单截至本次核对未列香港，若实际使用地为香港，不能把免费层列入可用预算。[官方发布](https://blog.google/innovation-and-ai/technology/developers-tools/gemini-decisions-api/) · [模型规格](https://aistudio.google.com/docs/models/gemini-decision-1) · [价格与数据用途](https://aistudio.google.com/docs/pricing#gemini-decision) · [项目限额](https://aistudio.google.com/docs/rate-limits) · [支持地区](https://aistudio.google.com/docs/available-regions)

| 试点 | 输入与问题 | 返回值的用途及本地对照 |
| --- | --- | --- |
| 优先试第 14 项的资料分流 | 同一份可分享的公开卡文或规则摘要，独立判断是否涉及召唤资格、次数、响应窗口等。非互斥类别各问一道。互斥选择带“其他／信息不足” | 按分数给已有待核记录排序，优先人工查原脚本及合法窗口。用已由规则或人工核定、按机制留出的样本，比关键词检索与原队列每小时能核实几项、漏掉多少。规则答案回到原引擎 |
| 有余力再试第 1 或第 8 项 | 对合成的多语需求从既有字段候选中选意图，或对公开描述中的两个操作判断可能的供需关系 | 只供需求复核或认知候选排序。分别同结构化解析、确定性关系检索比较。保留拒判、置信度分组和假阳性。正式任务、成员金标和准入继续由各自消费者确认 |

建议第一轮只做资料分流。以本地命令读取现有待核列表，去重，只发送可分享的公开材料与预定问题。本地按模型、问题版本、来源及输入摘要复用结果。通过官方 `client.decisions.create` 或 `POST /v1beta/decisions` 调用，记录实际请求量、输入 tokens、耗时、覆盖及核实成本。免费额度用尽或返回 429 时保留本地待核顺序，待额度恢复再试。以单独的免费层项目控制支出。用冻结盲评选取可采用的阈值，只有同等复核预算下找对更多真实缺口才扩面。本次没有向该 API 发送样本，实际项目额度和本地收益均待实测。[API 输入与输出合同](https://aistudio.google.com/docs/decisions-api) · [官方限额说明](https://aistudio.google.com/docs/rate-limits)

## 已清理的退役资源

2026-11-20 从项目实际检出删除 50 个文件，合计 388,158 字节。Qwen 试验专用评估脚本、两份 JSON 和服务日志共 4 个，其空试验目录已移除。旧记录指向的 E 盘 GGUF 和专用 llama.cpp 运行时在检查前已不存在。按 11 月 9 日正式退役清单，在旧认知审查备份删除 28 份、三个实验目录删除 8 份、活动缓存删除 10 份孤立字节码。混合备份中其余 20 个文件逐一比对 SHA-256 一致。现行源码、模型权重、原始标签和训练暂停档各有现用或可追溯用途。[逐文件清理回执](../../../.cache/design-review-20261120/退役资源清理回执.json) · [认知原退役清单](../../.cache/axis-generic-review-20261109-01/cleanup-manifest.json) · [Qwen 退役记录](../tech-review/archive/2026-11-qwen-local-intent.md)
