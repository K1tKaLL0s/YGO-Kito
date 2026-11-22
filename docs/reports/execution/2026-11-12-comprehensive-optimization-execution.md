# YGO-Kito 全链路优化机械执行方案

2026-11-12 建立，11 月 19–20 日复核实际运行基线，11 月 21 日将大项的派发、预算和状态归入[总方案](../../plans/2026-11-12-comprehensive-optimization-plan.md#order-18)。

本轮范围、外部意见取舍与逐包验收见[全链路优化方案](../../plans/2026-11-12-comprehensive-optimization-plan.md)。行为规则以[统一设计书](../../current/design.md)为准。

## 本轮执行顺序

18 项的优先级、归属、当前任务与证据由[总方案的实施清单](../../plans/2026-11-12-comprehensive-optimization-plan.md#order-18)维护。顺位 02 在原请求上验证联合求界，并在调参前固定机制不同的留出配对及独立判据。顺位 03 的当前派工见[按既定目标评价整副牌的任务书](../../plans/2026-11-12-comprehensive-optimization-plan.md#opt-3-rules)。验收使用原五副牌，同一 2207 请求另核对获选 YDK 和恢复；成品可复现后接续原定四档对照。[近期交付与方法检验](../../plans/2026-11-12-comprehensive-optimization-plan.md#p0-evidence)

W00–W12 及 W07-B、W09-B 等是工作包。提交、回执和接续标题使用“工作包 W06（关联 W05）｜改动单元 16｜固定任务入口与旧批次恢复”的写法。以包内验收证据关闭工作包，以具体改动和定向结果关闭单元。历史目录沿原路径查阅，第 10 改动单元的旧回执只记录当时的一次 W10 集成验证。

后续任务遵循用户 2026-11-21 的[模型、额度与长期续接授权](../../plans/2026-11-12-comprehensive-optimization-plan.md#handoff-18)。

## 1. 执行合同

### 1.1 目标

本执行书的构筑专项交付 Lua 与结构化卡效、库存语义和统一评价、候选限制、参考与续算、构筑学习接线、GPU 批处理、认知预测消费、基础 CB 目标和结果接入，以及对应软件集成。采纳的做法按工作包实施，原构筑任务、现行评分与角色目标贯穿各包。

社区核心、卡片脚本和 helper 承担已实现的规则执行。静态抽取限定于可靠元数据与简单摘要；构筑自研集中于条件事实适配、库存组合、功能评分及学习。不再以不断增加 Lua 形状匹配和卡文特例作为默认修复路线。五份历史输入继续逐项交付，单个机制和真实闭环可以先验收、提交和集成。

实施路由：执行者进入任务归属树，完成本模块的实现、验证和提交；跨树调用由消费方接入。UI 实施模型及分工沿现有规则由用户决定。

### 1.2 工作树与文件归属

| 工作树 | 实际位置 | 负责内容 |
| --- | --- | --- |
| 决斗树：codex/duel | N:/YGO-Kito/worktrees/ygo-duel/_publish_20261030 | 决斗模型、规则执行、原生资源与回放、机器人和客户端互操作 |
| 统筹树：codex/coordinator | N:/YGO-Kito/_publish_20261030 | 统筹模型、需求解释、认知训练、课程编排、共享环境、集成与发布 |
| 构筑树：codex/construction | N:/YGO-Kito/worktrees/ygo-construction/_publish_20261030 | 目标/优化模型、结构化卡效、静态评分、候选、参考缓存和构筑服务 |

跨树工作包的 D / O / B 后缀分别表示决斗、统筹、构筑子项。

下表中的源码路径以 src/ygo_kito 为前缀。共享文件只由主责树修改，其他树负责自己的调用端：

| 主责树 | 文件/接口 | 其他树如何使用 |
| --- | --- | --- |
| 决斗 | native.py、native_assets.py、native_protocol.py、native_response_guard.py、period_runtime.py；configs/native-sources.lock.json、scripts/prepare_native_engine.py | 提供资源快照、时期资源及合法规则执行接口；构筑接入 BuildAssets，统筹配置运行 |
| 决斗 | duel_model.py、duel_planning.py、duel_effect_limits.py、effect_duel.py、normal_duel.py、course_game_adapter.py、bot_deployment.py；scripts/bot_deployment.py | 构筑提交 CB 目标，统筹接收对局/回放结果 |
| 构筑 | effect_lua.py、effect_records.py、effect_blocks.py、effect_mechanisms.py、effect_rulings.py、effect_count_limits.py；词典构建/审阅脚本 | 决斗与统筹消费同版效果记录，语义问题交回构筑树修复 |
| 构筑 | build_contracts.py、build_pipeline.py、construction_*；scripts/run_construction.py，以下需求解释文件除外 | 提供 BuildTask、Evaluation、候选、构筑状态及学习结果 |
| 统筹 | construction_request_intent.py、course_construction_request.py、coordinator.py、coordinator_model.py、coord_contracts.py、course_feedback.py | 将原文编译为任务并调度，构筑侧负责执行表达出的要求 |
| 统筹 | multifactor/、training/axis_generic/ | 维护现有认知 WIP、数据和训练；构筑树通过 construction_recognition.py 接入预测，决斗树提供真实重放轨迹 |
| 统筹 | owned_runtime.py、local_training.py、training_runner.py、course_models.py；共享依赖锁、CI、课程编排与 deployment_prepare.py | 模型算法仍由所属树维护，统筹接入接口和注册 |

测试和模块文档跟随实现归属；公共 CI 白名单、依赖锁和发布配置由统筹树接入各树提交的需求。每个逻辑单元完成后及时提交，按“提供方接口→消费方接入→main 集成”交付。单个共享文件的修改排成连续提交，避免多树同时改同一接口。

模型、数据、日志和生成物按项目存储规则使用 N 盘指定目录，各作业使用独立 run_id、输出与检查点。构筑从本轮实际源码位置加载。原生资产复用 N 盘承载的 WSL 原生目录，项目临时产物写入 N:/YGO-Kito/.cache 下的本任务目录。

### 1.3 所有工作包共同保持的不变量

| 编号 | 不变量 |
| --- | --- |
| I01 | 同一候选使用统一 Evaluation 贯穿比较、保留、反馈、学习和 Gate |
| I02 | 主题、硬条件、时期、资源和参考政策不可在失败后静默改变 |
| I03 | 每轮完整候选含原构筑最多 5；正式导出最佳一份，未决状态可恢复 |
| I04 | 语义缺失保留 unknown，待算范围保留 deferred，已证无关的分支从相应范围排除。偏好只用完整、可比较、硬条件成立的实际候选对 |
| I05 | 同事实共享变量；all/any、次数、数量和资源依赖保持原作用域 |
| I06 | 同输入的冷算、缓存、增量和恢复具有同一数学含义及准入结果 |
| I07 | CB 不改静态 S；未知/错误/中断不计正常失败次数 |
| I08 | 模型、数据、资源、优化器、RNG、游标和源码兼容绑定可追溯 |
| I09 | 训练、开发、校准与独立终验按实际来源关系隔离。指定参考用于独立评价与功能提示 |
| I10 | 历史回执、本地软件检查、真实引擎、GPU、CI 和能力验收分别报告 |

结果沿现有 reports 记录版本、变更和相应验证；已通过且未受新变更影响的结果直接复用。原生验证沿项目已有普通合法场景及 CPU 白名单，保持 ABI/响应保护和故障注入排除项。

## 2. 当前接续基线

以下是 11 月 19 日本地核查，沿用各回执所绑定的源码与资产。

| 基线 | 实际状态 |
| --- | --- |
| codex/construction | bc92c19，领先 main 28。改动单元 16 的 4 个程序文件在工作区，另有迁移相关的两份路径说明。以现场差异接续 |
| codex/coordinator | fbfbc6a，领先 main 4。统筹需求解释和 Tree-sitter 依赖已有提交，现行设计和认知开发另有工作区内容 |
| main / codex/duel | ba65e84。决斗树另有迁移说明，集成基线保持原提交 |
| 正式课程 | 用户暂停，已有 CUDA 恢复入口。正式边界的构筑目标／优化更新为 5／0，四角色的隔离参数更新与恢复已有 11 月 11 日回执 |

W03 直接使用 11 月 19 日 v37/b33、构筑 `bc92c19` 加改动单元 16 现场的回执。原参考未知 90，四候选 72／84／125／84，五副确定分均为空，四个实际 Gate 全部待定。逐副区间与 b31 完全相同。复算只经过冻结输入的库存评价和 Gate，单元 16 的旧批次停止／恢复仍须用 W06 入口验。旧 W10 候选 `3be7625` 为 1,658 项、24 失败、27 报错、0 跳过，当前组合仍待完整验收。[最新分值与问题归因](../../plans/2026-11-12-comprehensive-optimization-plan.md#23-运行证据与优化重点) · [本次复算](../../../../.cache/successor-review-20261119/assessment.json) · [单元 16 现场](../../../../.cache/construction-optimization-20261114/w16-fixed-task-entry/continuation.md)

2026-11-22，顺位 03 接续采用静态用途规范化 v66。普通 2207 入口从锁定素材手续读取实际配套，恢复原五副的三个墓地融合用途。指定路线及明确续办的查询继续使用原生回执。旧评分和 Gate 按版本失效，原牌表恢复后重评。工作牌表已完成选牌、换牌重评、参考复用及 YDK 读回，获选仍待正式总分及参考比较。`da95aa7` 的 W10 本地白名单核对 1,720 项，21 失败、6 报错与 v83 同签名。目标 main 为 `ba65e84`，待全绿验收与集成。[实测与待办](../../../../.cache/optimization-order-03-reference-reuse/v86/receipt.md)

2026-11-22，v67 把原生登记映射诊断移出库存覆盖和 Side 待评判断。五副原冻结采用同一政策出分，四个候选均满足 80% 比较。原 2207 请求首轮五副完成评估，获选 S 为 14.1693，独立参考 S 为 12.1670，压缩检查点恢复后两者身份及牌表一致。两组冻结留出还暴露现行档的实质漏读。W10 转入失败项修复，覆盖卡片发动限次、材料处理阶段、缺资源快速退出和静态构筑与路线状态的接口。[v87 逐项证据](../../../../.cache/optimization-order-03-reference-reuse/v87/receipt.md)

W10 本地精确检出 `d8a8895`，锁定 CPU 环境运行 1670 项，1 失败、0 报错、0 跳过。仅 W16 固定任务入口因缺少 `layer_evaluation` 失败。已保留 W16 补丁的工作树对应定向用例通过。main 稳定在 `ba65e84`，正式集成候选须另验。[精确白名单结果](../../../../.cache/optimization-order-03-reference-reuse/v87/w10-d8a8895/results.json)

## 3. 工作包执行顺序

11 月 21 日顺位 01 构筑专项为 `c262236`。v38/b34 下，独立参考及四候选实际未知为 90、70、82、123、82。参考的 90 条与 v37/b33 逐条一致。五副各只计算两种赋值，可供联合比较的完整赋值表均为空。四个 Gate 的三个原因仍在。正常 CLI 已实际导出经时期校验及三区读回一致的 40／15／15 牌表，其 Gate 仍待定。后续使用这个原请求追至评分和获选。[逐条复核与分派](../2026-11-21-frozen-rule-review.md) · [正常 CLI 导出回执](../../../../.cache/optimization-order-01-native-rules/cli-export-verification.json)

各工作包按实际接口推进。以下箭头表示完成相应链路所需的依赖，独立定向检查可以先做。

```text
立即接续   冻结真实请求、完整时期池和独立参考政策 → 正常入口定位影响用户结果的缺口
事实获取   W01 已有资源 → W02 元数据/依赖 + W03-D 原脚本执行 → W03-B 条件事实/库存
真实构筑   上述已接入事实 → W04 评分 / W05 复用 → W06 获选 YDK、可读回的三区和真实候选偏好
扩展与消费 历史难例逐项回归；W07-B 真实整轮对照 / W09-B 合法 CB 与反馈
认知接入   W08 现有能力接口与批准范围 → W08 构筑实际消费
软件集成   各成熟成果及实际依赖 → W10 main 软件验收
后续阶段   W06 真实样本及隔离更新授权 → 参数与恢复验证，可与 W10 余项并行
           已验软件、时期对手与恢复授权 → W11 正式课程
```

W03 的规则事实获取发生在评分需要时，复用已有正常规则执行，不以 S5 完整 CB 准入作为启动条件。W06 已完整真实任务的样本链、W07-B 固定输入对照和 W08 模式验证均按对应输入推进。W09-B 的首次准入及反馈验证入口见[构筑流程](../../current/design.md#3-构筑流程)。W10 按实际依赖分批集成，五份历史难例全部完成与全卡池静态解释完备不成为其他包的共同启动条件。

### W00：按三树分工整理改动与接口依赖

归属与交接：三树分别整理自己的修改；统筹树维护分工和集成次序。

目标文件/对象：三个现有工作树、各树未提交内容、README.md、docs/current/design.md、docs/plans/MASTER-CHECKLIST.md。训练配置和运行绑定按实际依赖核对。

关键接口：Git HEAD/merge-base/工作区差异、训练 binding、构筑 normalization_version / block_revision。

前置：沿用三个现有工作树及其当前作业绑定。

具体动作：

1. 各树查看本树差异，按模型/模块拆出逻辑单元；使用 Git 提交保存已完成部分，未完成部分继续在本树开发。
2. 统筹树厘清现行设计、认知开发和构筑实际依赖，按各自成果整理。构筑树接续候选和评分成果，决斗树提供当前使用的原生接口。
3. 构筑树需要新的需求解释时，接入统筹的对应提交并适配 ConstructionSession；统筹需要新的构筑状态时，只接入已完成接口。已有 merge 的父子关系用于判断哪些提交已经包含。
4. 活跃实验继续使用原绑定代码和 b19 数据，新语义实验使用自己的版本和输出。
5. 共享文件由表中主责树修改，成熟提交按依赖进入 main；各树按需要同步稳定集成版本，继续保留专项开发位置。

预期结果：三树职责清楚，树内改动规模受控，共享接口有明确提供方和消费方。

验证方法：查看本树差异和相关提交图，按 V1 检查实际同步涉及的模块与调用端。

通过标准：每项修改有唯一归属；已完成单元已提交；消费方明确使用所需接口版本；三树与当前实验保持可继续开发和恢复。

失败/回退：只退回发生冲突的接口接入，由主责树修正，其他专项工作继续。

### W01：锁定社区资源、辅助依赖和时期合同

归属与交接：决斗树提供资源接口，构筑树和统筹树分别接入。

目标文件：决斗树修改 configs/native-sources.lock.json、native_assets.py、period_runtime.py、时期资源清单及运行说明；构筑树修改 build_pipeline.py 的 BuildAssets 接入；统筹树接入课程环境配方。

关键符号：resource_hashes、verify_resources、PeriodBuildAssets、BuildAssets；资源快照与语义键优先沿用现有接口，缺少所需代次或失效信息时由决斗树在 native_assets.py 补齐。

前置：W00；当前 native-sources 锁仍明确是 smoke 锁，保留原用途。

具体动作：

1. 从现有实体资产读取 core/Lua/client/scripts/database 的提交与字节摘要，建立独立的正式资源组合清单；不修改旧 smoke 回执的含义。
2. 清单包含数据库、脚本全集、公共辅助库、核心 ABI、Lua/构建选项、禁表、发行边界、规则/勘误版本和本地修订。
3. 决斗树提供脚本加载清单；构筑树在 W02 生成 helper 调用依赖，交回资源清单记录。
4. 为 2207、2210、2610 分别核对发行和规则资料。选择一时期运行只依赖该时期完整资源，不因未使用时期未齐而阻断。
5. 资源快照保存经核验的数据库视图、脚本和 helper 字节，更新创建新代次，已有任务绑定原代次。2207 直接复用原时期的 CDB、百鸽日文发行日和禁表节，勘误按当期核对。W03 可直接使用现有合法执行与重放入口。资源复用优化保留各入口原有的完整性要求。

预期结果：构筑、认知和原生引擎能够指向同一有内容依据的资源身份，且可明确表达历史规则差异。

验证方法：V2 检查资源组合、脚本/helper/禁表/规则变化、缺文件和时期切换后的读取与失效。

通过标准：实际读取属于声明代次；语义变化正确失效；只加载所选时期，历史规则差异有明确处理。

失败/回退：继续使用上一完整资源代次，修复新代次的具体读取或绑定问题。

### W02：社区规则入口、有限静态抽取与统一效果记录

归属与交接：构筑树主责抽取器和卡库；统筹树接入其精确依赖到共享环境锁；决斗树通过 W03-D 提供现有原生执行，双方消费同版效果事实。

11 月 19 日在相同 2207 资源上调用 `MechanismCatalog.effect_records`，以下四张冻结回归卡均找到原脚本。表中列出各自缺失的信息及正反复核方式。同一接口覆盖异主题留出卡后，再用原牌表复验。b33 的全词典导出和真实入口读回仍按 V2 验收。[锁定脚本行、卡库别名与词典输出](../../../../.cache/successor-review-20261119/community-source-trace.json)

| 实卡与位置 | 现有词典和原脚本 | 需要交给库存／评价的事实及正反对照 |
| --- | --- | --- |
| 电脑堺悟-老老，卡号 86483512。四副共 75 条影响记录 | `c86483512.lua` 回执 `parsed`。脚本按等级或阶级判定对象并在回合结束重置，词典只给 `cannot_special_summon`、`while_applicable` 等字段 | 保留作用方、生效条件、两种合格对象及持续时间。固定发动前提，分别验证可召与受限对象，再对照两副牌中受影响用途和替代路线 |
| 机关傀儡-奇美拉人偶，97520532。候选 2、4 共 34 条 | `c97520532.lua` 为 `partial`，脚本把额外出发、机械族及超量资格放在同一限制内 | 从额外与其他来源分别核对合格及不合格怪兽，验证只在对应范围计影响 |
| 冰结界，34293667。候选 3 有 60 条 | `c34293667.lua` 为 `parsed`。词典只有 `turn_end` 等粗信息，原脚本按水属性筛选，并根据发动回合设置己方回合结束的重置 | 用水／非水与跨己方回合的正反场景核对窗口和持续时间，再回到用途评估 |
| 灰流丽，参考牌表的异画 14558128 | CDB 别名 14558127 已连到 `c14558127.lua` 并返回 `parsed`。脚本查询连锁处理类别，词典 `conditions.status=unknown` | 固定发动前提，用属于与不属于对应处理类别的窗口核对可应对范围。只将有来源的条件交给独立参考的用途评价 |

目标文件：effect_lua.py、effect_records.py、effect_blocks.py、effect_mechanisms.py、effect_rulings.py 和 scripts/build_effect_block_dictionary.py。共享环境同步实际消费的现有依赖锁。

关键符号：LuaEffectSource、MechanismCatalog.effect_records / effect_blocks、card_blocks、build_dictionary。

前置：W01 的资源读取接口；使用本地 mycard / Fluorohydride 脚本族。

具体动作：

1. 复用现有 Tree-sitter、数据库和资源读取，区分可直接提取的属性/注册信息、已验证的简单摘要及需要原生执行的动态行为。登记实际脚本与 helper 来源，不以所有动态分支解析成功作为词典生成条件。
2. 只补实际消费所需的词法作用域、常量/位掩码、GetID/cNNN、CreateEffect/Clone/RegisterEffect 关系及回调引用；保留已有有效摘要，修正具体错误。
3. 登记 condition/cost/target/operation/value 和 helper 的引用、实参及依赖。复杂手续、条件与处理交给原内核执行，不在 Python 中完整内联或重实现公共 helper。
4. 在现有记录中保留静态已知、动态待核和已取得的条件事实。沿 W03 接回对象、数量、区域、费用和处理结果；只有现有字段确实无法表达消费者需求时才扩展版本。
5. 对齐同一效果的卡文、Lua 注册与运行结果，避免 Clone 或多来源重复计数。先验证本次适配的正反例和不同主题实例；原有有效机制直接复用。
6. 用 V2 导出并从真实入口读回。全卡池遍历记录资产存在性、来源及覆盖状态，动态未解项明确转交，不计为已完成语义。正式词典切换继续遵循现有资产兼容流程。

预期结果：现有记录可以追溯到脚本和辅助函数；同一语义不在文本链和 Lua 链上重复计数。

验证方法：V2；覆盖本次实际改动涉及的正常/异常输入、Clone、作用域、helper 变更、chk==0、SetTarget 与 SetCategory 语义。沿用 c73956664.lua 等有效用例，验证未静态解释的行为能被 W03 接收。固定资源的全脚本计数用于覆盖审计，不转成全分支完备门槛。

通过标准：锁定来源、元数据、动态执行依赖和记录读回可用，同一效果只进入一套记录。原生已核事实能进入真实构筑消费者，未核事实有明确状态。公共机制复用与版本失效通过，不要求静态层证明所有分支。

失败/回退：保留当前有效词典，定位资源读取、表示或接口投影的具体问题；上游能执行而适配缺字段时补接口，不自动退回继续堆叠规则特例。

### W03：复用社区执行，接通条件事实、库存与真实评分

W03-D 由决斗树提供规则执行接口，W03-B 由构筑树将相应规则与库存相连。当前牌表评分与验收统一执行[顺位 03 任务书](../../plans/2026-11-12-comprehensive-optimization-plan.md#opt-3-rules)。下文保存 v37 至 v56 的原生接口接入步骤和验证记录，供具体局面的规则查询及相关回归使用。

v37/b33 候选端三份源卡曾缺少 `allowed_summons`。v38/b34 已闭合结算后特召限制的一类用途，参考的 90 条全部保留。参考涉及的 44 条效果中，43 条的注册对应关系仍为 `unresolved`。余项从[参考逐条清单](../2026-11-21-frozen-reference-audit.csv)及四候选的实际用途选机制，依次检查原脚本注册、局面所需前提、库存约束和最终评分。已有库存实张、费用、保护和正常重放继续复用。[构筑消费者](../../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_layer_flow.py)

本段从构筑树的 `scripts/run_construction.py`、`period_runtime.py`、`construction_fill.py`、`construction_layer_flow.py` 和 `construction_inventory.py` 追正式输入与消费位置。复用时期资产和原生决策接口，先在实际丢失事实的位置接线。若原生消息确实缺必要字段，定位 `native.py` 或 `native_protocol.py` 的对应消息，按上游意义作最小暴露。使用现有 ABI 与响应保护。

关键符号：NativeNormalEngine.next_decision / submit、run_effect_duel；MechanismCatalog.effect_records；InventoryDependencies.specs / processing_check / simultaneous_processing / summon_material_check / function_status；ConstructionLayerAdapter.evaluate_inventory；evaluate_functional_quality。

前置：W01 的现有可用资源及 W02 对应效果的身份/引用，不等待 W02 全量语义完成。原五份输入用于定位真实缺口，已有合法执行和重放接口用于事实获取。

具体动作：

1. 以原 2207 CLI 请求及工作牌表为输入，从候选或独立参考选一个影响实际用途的动态问题，例如按给定前提能否发动、可选哪些目标。用现有效果身份和原生菜单定位动作，复用已有合法前序或由适配器准备该查询的可达情境。尚未对齐印刷序号或未匹配完整 Lua 时，仍可向内核查询。只把能明确归属的观测写回相应用途。
2. 在正常的候选与参考评价中，用 `PeriodBuildAssets.engine_factory` 打开 `PeriodNativeEngine`，沿 `next_decision/submit` 提交合法选择，读取原卡片和公共 Lua 在对应席位实际产生的菜单与结算消息。已有匹配的回放可直接复用。逐种消息实现公共适配，卡号用于资源定位和样例断言。内核列出可发动、选到目标、费用支付与完成结算分别取证。一个未出现的菜单只说明该窗口，整副牌缺少必要资源的判断再由实张库存给出。
3. `ConstructionLayerAdapter.evaluate_inventory` 与 `reference_inputs` 使用相同的查询能力，各绑本副牌。对会改变目标、费用或实张占用的答案，在 `normalize_function_uses` 的相应库存检查前提供给 `InventoryDependencies`。把该次分配连同证据交给统一评分。v49 可调用的 `quality_evidence` 在 `_bind_mandatory_impacts` 之后合并，只能直接补不影响此前分配的事实。沿用任务、资源、牌表与证据身份，复用时还须匹配会改变答案的局面前提、席位和用途。
4. 用未预注入人工事实、清空对应派生缓存的正常请求验证。选取的动态问题须能沿回执追到新发生的原生查询、库存判断和 Evaluation。再次运行可读匹配证据，冷、热两次的事实、评分和 Gate 应一致。以已有四卡八窗口查共同发动前置，再以开发中留出的异主题正反例核对同一接口，确认无需新增卡号分支。换入一张配套或改动有效前提时，核对失效范围及库存变化。按原始卡组分别报告未决数、S、相对参考区间和实际 Gate。原生答案进入生产且相应回归通过后，删除被替代的重复规则。
5. 以原 90 条的标识、效果引用及脚本摘要为对照，保留四候选自己的影响和实张分配。每批交付列出哪些原记录解决、哪些只是标识或证据改变、哪些仍需何种局面。优先处理能改变原用途、硬条件或差值界的机制。固定输入复算后接原请求 CLI。下游遇到缺失条件时，W03-D/B 按同一条记录接回原规则，再交 W04 验证。五份未完成的评分保留在当前交接中。
6. 预算耗尽输出该规则查询的未决原因，真实引擎/资源错误保留错误。复用现有回执与恢复格式保存版本、前提、动作、结果和预算；缓存按资源及适用状态失效，原始任务和参考范围保持不变。

预期结果：上游已经具备的规则能力经公共适配直接进入构筑，首个真实阻塞闭合后即可推进候选与样本链。五份历史任务继续按原要求取得完整分数及参考比较，后续同机制卡复用该能力。

验证方法：V2、V3、V6。保存一次从原脚本执行到构筑事实、Evaluation 和实际候选比较的连通结果，核对反例、跨主题复用和相关资源失效。五份历史输入分别记录分数/区间、Gate、影响原因和新旧差异；在同版本下区分已解决任务与剩余能力。

通过标准：首段交付在一个原真实缺口上证明社区规则被执行、必要事实被构筑消费、开发时留出的异主题同机制正反例通过，相关调用已迁移。该交付可提交并供下游使用。W03 的历史能力余项逐份验收：原五份输入在相同政策及匹配资产下取得 complete=true、有限 S、四候选的参考比较及实际 Gate 原因；达到和低于 0.8 都是有效结论。未完成余项时只关闭已完成单元，W03 保持未完成，不因此冻结其他工作包。

失败/回退：定位执行接口、条件投影、库存关系或评分消费的具体断点。若原生现有接口确实不能提供所需信息，记录缺失能力并调整该接口方案，不继续无限补静态分支。失败只暂停依赖此事实的任务，其他有效闭环继续；回退资源或适配时同步失效相关派生结果。

v53 完成原始回放与可重分配结算证据的分离。构筑 `6388324` 从原保留消息归属付款与结算，并把已验证的起手、正常前序、费用、实体与作用范围接到三个库存投影。无关牌合法换备、缺实际起手副本、复合手卡支付和额外区同机制留出通过。已结算但缺投影、尚未准备窗口、路线缺自己的配套分别保留证据和原因。正式请求工作牌表 Δ 下界为 +1.717，冻结候选 2、3 的 0.8 比例可判通过。S3 完整性、S5 和首副准入继续按原条件。下一个单元从 v53 的完整未查队列及原证据续跑，先处理对候选或参考必要用途和准入影响最大的窗口。[v53 回执](../../../../.cache/optimization-order-03-reference-reuse/v53/receipt.md)

构筑 `375e3a8` 将待查和截断查询接入正式 CLI 的 `--native-query-resume`。前一切片的原始回放按任务、实张库存和锁定资源读取，继续用原每副 100 步。已消耗步数、队列、已观察证据和游标进入 S3 检查点。候选与参考按各自评分政策排序。S5 核对两端条件适用、静态完整性和 0.8 差值。正式及冻结独立参考消费复合手卡响应证据，四候选已查完原队列。当前接续单元按锁定 Lua 注册规范化共同目标和支付，接回各配置的实际库存关系。[v54 回执与原始计数](../../../../.cache/optimization-order-03-reference-reuse/v54/receipt.md)

v55 在已匹配的 Lua 注册中核对无额外过滤的场上目标。两次原参考分政策在普通 S3 各由 263 到 259，三种库存用途转为支持。正反例以实际对象域与原生窗口验收。[源码、对照及原始事件](../../../../.cache/optimization-order-03-reference-reuse/v55/receipt.md)

构筑 `165495a` 以实际登记、目标查验和已结算执行补入原 S3。两参考政策各解除 8 条，冻结候选 2 解除 4 条，明确实际卡组目标不足。锁定内核执行通常召唤后有对象及缺对象的正反例。对新绑定登记仍需看本副库存、所需前置及未覆盖的选择。W03 继续按共同故障覆盖原请求和五份冻结牌表。[v56 执行书](../../../../.cache/optimization-order-03-reference-reuse/v56/execution.md) · [v56 实际用途及回执](../../../../.cache/optimization-order-03-reference-reuse/v56/receipt.md)

### W04：统一评分和防刷分

归属与交接：构筑树主责，向统筹交付统一 Evaluation。

现状与接续：统一评价主体、相关差值与主题权重已有实现。以最新语义入口补形态、引用身份和无关分支的消费对照。

目标文件：construction_quality.py、construction_layers.py、construction_relations.py、construction_theme.py、construction_layer_flow.py、construction_learning.py。行为依据为统一设计书第 3、4、8 节。

关键符号：evaluate_functional_quality、EvaluationComparisons、functional_delta、FunctionalUse、quality_order、candidate_pairs。

前置：W03 已接入的对应事实；P/V1/V2/S、主题权重、K/E、Side 和 0.8 参考政策保持现行规则。不等待其他动态机制全部处理。

具体动作：

1. 让静态摘要与社区执行适配进入同一事实及功能入口。统一处理身份和功能族：同义重述、Clone、重复投影不增分；真实不同收益独立。
2. 使用同一价值函数计算四阶段，D1—D3 仅作相邻解释；共享库存/次数导致的真实损失只扣一次。
3. 实现所有入口对主副轴权重、同名递减、规模、Side 方向和引用的同一投影。
4. 相关未知按同一事实赋值计算差值。参考依自己的牌表、事实和适用图独立求值。区间确认分数条件时 Gate 仍检查完整性与硬条件，偏好仍使用双方完整且硬条件成立的 S。对可选分支的限制分别核对无关和实际损害已计用途的两种情况。
5. 在原五副上记录整副分数、四个独立差值界和联合差值界。共享规则需对齐版本、命题和窗口，各自手牌、材料、时序与共享次数按牌组分别分配。按用途与实体、计分族及硬约束的依赖拆分，小分量穷举核对。每次区间变化指出依据；若还跨过零，记录哪项前提或哪项保守界挡住决定。处理完一类规则后回到原请求复算。
6. 把已存在的零/少额外、资源型额外、空 Side、控制/陷阱/混合形态纳入同一规则，不加固定形态惩罚。

预期结果：评分含义可解释且不能通过文字拆分、换区、重复引用或主题改名刷分。

验证方法：V4；沿用现有公式案例，三通道损失 1.321928、Main 1/1.9/2.8、Extra 1/1.8/2.6、P−S 与相邻差值一致。加入同义拆分、配套删除、共享次数、数量限制、主副轴反转、Side 跨区、CB 状态变化和 40/60 张形态对照。

通过标准：评分不变量及跨形态对照通过。相同输入下 CLI、服务及课程消费同一评价语义，排序、保留、Gate、反馈及学习引用正确。确认范围、相关未知、明确缺件和计算待续各有正确状态，参考与候选使用相同政策及各自事实。

失败/回退：定位并修复产生差异的公式或投影。

### W05：计算内容缓存、参考复用与增量求解

归属与交接：构筑树主责评分缓存和求解；决斗树完成原生资源复用，统筹树消费任务回执。

现状与接续：同 catalog 卡效记录生成 5→1 的对照、参考计算、关系分量复用与 gzip 续算已有局部证据。补同语义任务跨运行复用和真实任务实际失效边界。

目标文件：构筑侧 effect_mechanisms.py、construction_inventory.py、construction_layer_flow.py、construction_quality.py、construction_relations.py、construction_checkpoint.py、construction_progress.py 和 construction_fill.py。现有原生资源快照由决斗树维护。

关键符号：MechanismCatalog.effect_records / effect_blocks、InventoryDependencies.specs、ConstructionLayerAdapter.reference_inputs / evaluate、evaluate_functional_quality、EvaluationComparisons、_fill_with_existing。

前置：W03、W04 对应的可用接口；统一公式和事实身份固定，旧检查点有独立恢复来源。不等待五份历史任务全部闭合。

具体动作：

1. 缓存不可变卡效、规格和 helper 摘要；使用者需要修改时复制，不返回共享可变字典。
2. 使用总方案的各类语义键和模型输入键，与 task/candidate 回执身份分离。条件性执行结果还绑定实际状态、前序条件、卡号及其别名、脚本/helper、规则版本与用途范围。命中后重新建立当前任务的合法回执。
3. 已完成参考内容跨同语义任务复用，当前任务重新绑定回执。仅变 run_id、日志位置或切片预算时继续复用。环境、主题、Side、政策、事实或资源变化时失效相关计算。旧批次和新批次中的负绑定结果按实际事实版本核对，可复用的已评结果、候选顺序和真实游标继续接续。
4. 建立事实—用途—资源依赖图，合并等价条件，传播确定/矛盾约束；只重算换卡影响分量。
5. 先容量与匹配排除，再用经证明的安全界剪枝。共享次数、资源与非线性族聚合保持同一求解范围。用小规模穷举核对结果，完整候选按 W06 分别评价。
6. gzip 检查点保存活动游标、分支和必要引用，派生缓存单独存放并支持重建。
7. 持久化缓存限制容量、格式版本和原子写入，失败的写入不替换旧完整项。缓存是性能部件，不是唯一事实源。

预期结果：同一参考不重复计算，相邻候选只计算变化范围，存档大小与活动工作相关。

验证方法：V5；冷算/命中/改一张卡/改 helper/改主题/改 Side/改禁表/仅改 run_id 逐项比较；记录解析次数、参考完整计算次数、受影响分量和资源分配步骤。中途正常暂停并恢复，另移走可重建缓存验证等价重算。

通过标准：冷算、缓存、改卡增量和恢复的分值、边界、排序及准入一致。同语义的完整参考只求解一次，相关输入变化正确失效，依据真实游标接续。对实际任务记录冷／热耗时、参考调用次数、重算范围、分配步骤和存档大小。

失败/回退：关闭有问题的缓存层，保留任务存档并回到冷算。

### W06：五候选、停止条件和优化学习

归属与交接：构筑树主责；统筹树在调度端接入构筑状态和结果。

已有五份上限、保留赢家和偏好绑定。改动单元 16 的入口修正有 1＋88 项定向检查。旧批次的失效绑定属于 W06 的兼容验收，11 月 20 日实查的四份带批次存档均无此类记录。[五份存档核查](../../plans/2026-11-12-comprehensive-optimization-plan.md#entry-checkpoints)

目标文件：build_pipeline.py、construction_candidates.py、construction_fill.py、construction_layer_flow.py、construction_progress.py、construction_learning.py、construction_service.py、construction_controller.py、autonomous_construction.py、scripts/run_construction.py 和相应定向测试。真实训练消费入口使用 scenario_course.py 已接的调用。

执行入口为 `construct_task`、`_fill_with_existing`、`ConstructionLayerAdapter.evaluate`、`advance_construction`、`export_candidate_artifacts`。候选上限沿用 ROUND_CANDIDATE_LIMIT、candidate_limit、goal_candidates、edit_candidates、retained_limit。软件核验使用 `candidate_pairs` 和 `validate_pair`，实际更新使用 `consume_optimizer_slice`。

现有构筑工作区保有单元 16 的入口修正。正常任务使用 W04、W05 的相应版本和已有候选限量。先在顺位 03 从同一个正常请求执行下列第 3、4 步，以已能读回的牌表核对完整 S、Gate 和获选。遇到待定即按 W03/W04 的具体原因续解。第 1、2 步在顺位 04 按受影响的真实存档或明确的旧格式用例执行。

具体动作：

1. 仅当旧存档确有负绑定时，在 _fill_with_existing 核对其规则版本与错误性质。对无 route_goal 的固定牌表任务重试合法候选的可选粗图绑定，失败时按实际库存评价并保留 graph_binding_unresolved。保留真正的牌表验证错误和明确路线任务的绑定要求。按 W05 使随语义变化而过期的负绑定结果失效。
2. 以受影响存档的隔离副本或按旧协议构成的兼容用例，从 construct_task 验旧批次中可绑定的候选及被旧负绑定挡住的合法候选，再验资源事实变化。核对 Evaluation 身份、未评候选顺序、实际 Gate 与停止原因，完成改动单元 16 并提交。
3. 骨架补全、首次生成、换卡、恢复及宿主入口共用候选限制，在物化前选定最多 5 份完整牌表，含原构筑。CLI 保留原 2–32 配置读取与实际预算上限，回执标明 requested/effective。复用模型批量排序生成提案，按统一评价处理最终取舍。
4. 从 `scripts/run_construction.py --request … --period 2022-07` 提交事先固定的原请求，沿宿主 `selection.json` 与 `task.json` 追到当轮 Evaluation、S4 和 S5。成功时仅交付选中的 `deck.ydk`，用匹配版本的社区客户端或其现成的 YDK 读取入口，逐区核对 Main／Extra／Side 卡号及数量，附获选理由、完整 S、适用的参考比例及 Gate。张数已齐的工作牌表保留实际评价状态。开发时间片续算，上线到期排空当前 S3–S5，待评队列、已评败者证据和停止原因可恢复。
5. 权重冻结时，从同任务真实生成的两个不同候选沿 `candidate_pairs` 取样，调用 `validate_pair` 核实双方硬条件、完整 Evaluation、任务、事实、政策、优化轮次和严格顺序。保留 `construction_quality_preference_v2` 收据及双方身份，恢复后检查不重复。这一步适用于无明确 `route_goal` 的 CB 前候选。保持完整合法池，指定参考只做独立 Gate 比例与允许的功能提示。同分、未决、已消费分别记录。[样本与训练入口源码](../../../../worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_learning.py)
6. `consume_optimizer_slice` 通过 `apply_feedback` 更新优化模型。取得真实样本、对应版本可复现且隔离更新获准后，才在独立 CUDA 存档运行此入口。确认样本仅消费一次、实际 optimizer.step、非零参数变化与同设备恢复，再按留出原任务比较更新前后的排序、有效 S 和成本。该试验可与其余 W03/W10 工作并行，正式课程另按 W11 接续。

预期结果：每轮资源有界，输出清楚，完成/未完成都能正确恢复并进入下一项有效工作。

验证方法：V6。统计真实 materialize 调用，覆盖新建、原构筑、实际恢复、重复候选、硬条件失败、输入预算 2/5/32、同分及上线期限。利用现有 selection 与 calculation_resume 定向用例验证新旧档，并在可完整评价的真实任务中保存 Gate、停止原因及样本回执。

通过标准：每个入口在物化阶段遵守 5 份上限，合法候选在当前与旧档中可真实续算。同一批比较后交付最佳，未完成阶段按实际状态输出。成功交付的 YDK 三区读回一致，Gate 与实际停止原因可核对。两个真实候选的首对合格偏好能在冻结权重时留存、去重和续接。实际更新及其恢复在获准后单列。

失败/回退：从本轮检查点接续原候选与反馈计数。

### W07：GPU 批处理与完整任务性能

归属与交接：W07-D、W07-O、W07-B 各自在所属树实施，统筹汇总端到端指标。

现状与接续：W07-B 已有真实 CUDA 推理，以及在组出 4 份新牌表前批量评价换卡方案的记录。当前补真实完整任务的端到端对照。下表其余两个子项按所属阶段接续。

| 子项 | 目标文件 | 具体工作 |
| --- | --- | --- |
| W07-D 决斗树 | duel_model.py、duel_planning.py、native.py、course_game_adapter.py | 决斗推理/更新批处理、原生对局进程复用、动作延迟 |
| W07-O 统筹树 | coordinator_model.py、multifactor/graph_network.py、multifactor/graph_training.py、training/axis_generic/train_v3.py | 统筹批处理、认知同图多查询、训练/开发评价吞吐 |
| W07-B 构筑树 | build_model.py、construction_model.py、construction_fill.py、construction_recognition.py、construction_quality.py、scripts/run_construction.py | 候选和编辑批处理、预测接入、固定形状评分聚合 |

关键符号：prepare_inference_device、模型批量 forward、train_v3.predict_saved / evaluate_rows；保持现有网络布局和检查点合同。

前置：各模型沿现有 CUDA 配方先做固定输入批处理；构筑整轮对照使用 W05/W06，认知变更使用独立实验版本。

具体动作：

1. 保持现有模型分工，复用候选和编辑批量前向，定位实际逐条调用和传输瓶颈。适合合并的查询集中入批，权重常驻 GPU，模型中间表示绑定 checkpoint。
2. 汇总统计后再回 CPU，减少逐样本同步和数据搬运；使用现有内存限额分批，不任意放大 batch 导致 8 GB 级设备溢出。
3. 有足够并行量的固定形状评分聚合用相同输入比较 CPU 与 GPU，计入搬运及同步。选择结果一致且全链路更快的路径。AST、变长规则求解和原生结算沿现有宿主执行。
4. 首先保持原 dtype；任何混合精度或编译单列比较，门槛附近采用明确一致的数值路径。
5. 决斗树按独立进程复用原生资源，适配 _ACTIVE 和全局 callback 的进程边界，并保存各自任务。
6. 分别记录输入与解析、CPU 求解、GPU、参考、存档、适用 CB 和端到端的冷／热耗时、CPU/RAM/显存与同步次数。相同输入、模型、合法池、候选预算及评分政策下比较。固定输入对照可先做，真实整轮使用 W05/W06 完整任务证据。

预期结果：真实完整构筑和认知评价节省时间；规则与模型计算的设备归属清楚。

验证方法：各树执行自己的 V7 子项，使用相同输入比较完整结果、时间、峰值 RAM/显存和恢复；集成后测真实构筑及对局。

通过标准：模型实际在指定 CUDA 设备执行，同任务最终选择和 Gate 一致，分数符合原精度合同。对采用的批处理取得真实任务的净收益证据并报告尾延迟。聚合无净收益时保留 CPU，记录实测结果。

失败/回退：所属树回退具体批处理、精度或并发改动，保留原运行配方。

### W08：认知资料、自然候选和训练闭环

归属与交接：统筹树主责认知模块，延续本树已有 WIP；构筑树提供语义及漏检案例、接入预测；决斗树提供可重放的状态/动作轨迹。

本轮构筑接入：已有 off/observe/assist。用 construction_recognition.py 的 assist_fact_view 与 recognized_mechanism_cards 核对版本、能力、任务及牌表绑定，经现有 construct_task 或构筑服务确认预测是否进入候选。off/observe 在同输入下保持构筑决定一致。启用合格预测后，以已核实的相关候选为分母，在相同任务、卡池、候选预算和种子下比较召回、误召回、硬条件及耗时。增强验收要求在该能力范围取得实际召回增益。暂缺合格预测时保存模式与接口证据，基础构筑继续使用已有规则事实。

独立认知采用[认知专题设计的 D1–D3](../../plans/2026-11-14-cognition-design-and-training-proposal.md#11-已确认的设计决定)。b19 已训练及收尾，原实验和权重保留。整牌发现的输入应与真实服务一致。

目标文件：统筹树修改 training/axis_generic/replay_sources.py、replay_supervision.py、neuron_holdout.py、full18_sources.py、full18_annotations.json、prepare_v3.py、readiness_v3.py、train_v3.py、automatic_v3.py，以及 multifactor/axis_candidates.py、splits.py、training.py、graph_training.py；构筑树修改 construction_recognition.py 的消费接口；决斗树维护现有重放执行入口。

关键符号：full18_sources.materialize、splits.build_leakage_groups、freeze_partitions、train_v3.predict_saved / evaluate_rows / fit、graph_training.train_accumulated；原 fixed 18 项和 CandidateBudget。

前置：W00；既有 b19 实验不变，新事实版本依赖 W03。旧独立材料一旦被用于诊断，后续作为历史回顾保留。

具体动作：

1. 冻结当前 b19 的源码、配置、资料和消费历史，保留其正常完成结果；不在运行中换卡库、标签、早停或环境。
2. 复用 YRP 结构和 SQLite 身份索引，分别记录可解码牌表、响应结构、可重放状态和动作标签。
3. 依统一效果记录为审阅的路线、机制包成员、必要数量及实际投入生成新版本标签，保留不同替代角色及其适用条件。
4. 用规则生成与实际 analyze_deck 一致的自然候选，核对跨效果组合、素材分配和手续覆盖，小型 GNN 排序并判断作用。人工完整 seed 与给定单元查询单列，增加审阅过的同机制近似负例和有效替代正例。用相同候选预算比较规则和学习排序。
5. 同对局、别名、Main/Extra 近重复、增删变体和比较两端同组；Side 未知保持未知。历史回顾与新独立留出分开。
6. 继续现有弱监督、掩码重建和等槽比较；原 self-supervised weight=0.1 的实验不被新配置覆盖。新方法调整使用新实验身份并保留公平比较。
7. 合并同图查询和批量预测。按来源、机制家族与时期制定留出，固定开发与选模政策。先开发选模，再用预留组校准，最后独立评估。素材能匹配到实际规则版本、合法窗口及结算时才作为动作监督。

预期结果：固定 18 项完整报告，含 raw/calibrated/applied、来源组数、类别覆盖、自然候选召回、端到端误差和历史变化。

验证方法：V8；来源连通分组检查、真实录像抽取对照、已知缺口复现及修复、有效标签/掩码、自监督有限损失、CUDA 实际更新、保存恢复。独立评估仅消费预先冻结材料。

通过标准：按实际自然输入分开报告候选召回、成员与数量、功能作用和接收适配，候选漏检计入端到端分母。固定 18 项实验保留原协议作历史对照。新版本检查独立来源与机制隔离、实际更新和恢复，逐能力通过后交构筑消费。

失败/回退：定位资料、候选、网络或校准中的具体原因，保留原实验结果，新改动使用新版本。

### W09：需求编译、基础 CB 与四角色反馈

归属与交接：统筹树编译任务与调度，构筑树生成 CB 目标并消费反馈，决斗树执行规则验证与对局。

现状与接续：构筑已有基础 CB 目标、规则回执和课程消费接口。W09-B 当前接通目标与结果，使用现有执行器，完整新版 CB 的逐步动作策略和进阶推演沿设计后续实施。

| 子项 | 目标文件 | 交付 |
| --- | --- | --- |
| W09-O 统筹树 | construction_request_intent.py、course_construction_request.py、coordinator.py、coord_contracts.py、course_feedback.py | 正式需求、调度状态、预算和反馈事件 |
| W09-B 构筑树 | construction_logic.py、construction_controller.py、construction_fill.py、basic_cb_inference.py、construction_progress.py、construction_learning.py、construction_service.py、construction_course_evidence.py | 对原需求的执行、起手与分段目标、候选 CB 回执及目标/优化样本 |
| W09-D 决斗树 | effect_duel.py、duel_planning.py、duel_model.py、course_game_adapter.py | CB 规则执行、对局结果及决斗更新 |

关键符号：ConstructionSession、coordinator 的需求解释和任务构造、consume_optimizer_slice、现有 20/50 观察与触发消费接口。

前置：需求编译先行；完整构筑—CB 接续依赖 W04、W06 和决斗执行接口。W08 按认知接口就绪情况接入，基础构筑流程继续运行。20/50 反馈政策在使用前确定。

具体动作：

1. 把已支持的中/英/日主题、主副轴、启动/依赖和终场语义编译成同一正式任务；保留原句到字段的来源。
2. 对 plant 需求等“已识别词义但 formal_request=null”的情况，补齐正式结构表达及宿主校验。
3. 统筹树保留原文与字段来源，缺少关键意图时提出最小问题；宿主执行结构化任务。
4. W09-B 在相应授权下接受首次准入的牌表，以及已通过硬检查、待定向复核的反馈版本。以当前牌表及规则版本提出起手和分段目标，沿 infer_basic_cb 与合法执行接口核对实际副本、费用、因果、供给和结算。区分已核实主干、依赖随机结果的接续、确认无有效路线和预算／证据不足。记录本候选的路线或停止回执。
5. 用 record_reference_attempt 与 record_basic_cb_attempt 分别保存静态参考与 CB 尝试。CB 两次正常完成仍无有效路线回 S2，待定和中断按原状态恢复。静态参考不足的第 2、3、4 次实施分层功能提示。完成、恢复和重复回执使用原身份去重。
6. 根据已验证的起手和目标取舍、真实动作分岔、可归因于牌表的缺口，分别生成目标模型、相应动作策略或优化模型可消费的证据。改牌监督使用当前版本的路线或对局比较。样本归属、版本和恢复核对由各自消费方完成，构筑实际更新按总方案 §7.2 验证。
7. W09-O/W09-D 在后续沿事前预测与实际表现明显偏低的 20/50 条件接对局反馈，保留调度、决斗与构筑的职责。规则调度和无搜索 PPO 作为现行 MLP、局面估计及推演功能的分项对照。

预期结果：用户目标有完整正式表达，候选、验证和学习闭环相连。

验证方法：V6、V9。使用现有三语入口对照等价需求及不同作用域。用通过 Gate 的真实候选验基础 CB 正常成功及回执绑定，覆盖正常无路线、预算待定、重复回执与恢复的分支。反馈改牌另按[软件验收不变量](../../current/design.md#软件验收不变量)验证硬检查、定向验证入口及静态评分零调用。课程阶段另验四角色实际更新及预测反馈。

通过标准：W09-B 从原任务、当前候选到合法 CB 回执与构筑反馈可复现，成功、确认失败和未知分类准确，两个计数与恢复无重复，目标和优化样本进入对应消费端。其余角色的实际更新与对局调度按所属阶段分别验收。

失败/回退：由字段或接口的主责树修复，沿原需求与任务版本接续；错误反馈只撤回相关派生结果。

### W10：软件完整验收与当前设计归一

归属与交接：三树各自验证、提交模块成果，统筹组织按依赖集成到 main。

现状与接续：第 10 改动单元的旧候选完整检查失败。改动单元 11–16 的定向进展按受影响范围复用，以最新实际合并候选重做 W10 验证。

目标文件：各树维护本模块测试与文档。统筹维护 scripts/check_merge_candidate.py 共享白名单、MASTER-CHECKLIST、统一设计和集成记录。影响构筑和决斗接口的变化由对应模块同步。

前置：各逻辑单元完成即可陆续集成；最终软件验收使用所需工作包已接入的 main 版本。

具体动作：

1. 各树完成模块验证并提交，统筹接入新的明确检查项到共享白名单。
2. 按真实依赖，从 main 和构筑头选择依赖完整的成熟单元。统筹 `fbfbc6a` 与构筑 `f2917d7` 的补丁等价，只纳入一次。核对实际请求／时期接口、依赖锁和消费者，按授权分批集成，统筹独立工作区内容留在原归属。旧 7 项 CLI 超时按既有 WSL 依赖复核条件处理。
3. 对实际合并后的 main 先验证已交付机制的“社区执行 → 构筑事实 → 评价 → 候选/样本”闭环及恢复，再按接口完成跨形态构筑、参考、GPU、认知消费和适用的 CB／反馈。五份历史输入逐项列真实结果，未完成能力继续归 W03；阶段集成不等待这些余项全部完成，也不将部分集成标成整个 W10 最终验收完成。使用各包有效证据，只重跑受版本绑定或集成行为影响的检查。
4. 文档随实现直接修订，删除已替代的重复逻辑和失效入口。
5. 记录实际 main 集成提交、白名单、正常引擎、GPU、恢复及 CI 结果。认知增强、真实参数更新和正式能力按各自的实际范围与授权单列。

预期结果：软件能完成已声明的构筑链路，接口、当前设计和实现一致，剩余训练/产品阶段单列。

验证方法：V1—V9 及本文件第 5 节关闭矩阵。

通过标准：依赖完整版本的明确 CPU 白名单零失败、零报错、零跳过。main 实际集成版本通过已声明构筑侧软件范围，工作包的真实任务、规则和设备证据可定位。正式课程及后续模型能力各用对应验收，现阶段的认知可用性独立列出。

失败/回退：退回出问题的集成提交，由所属树修复后重新接入；其余成果保留。

### W11：正式 GPU 课程与独立能力验收

归属与交接：统筹树编排课程和预算；决斗树负责 PPO/驾驶及对局采样；构筑树负责目标/优化学习和候选；各树维护自己的更新与恢复。

目标对象：统筹树的课程配置、local_training.py、training_runner.py、course_models.py、continuation/DataIndex 和验收配方；决斗树的 duel_model.py、course_game_adapter.py 及对手；构筑树的 build_training.py、construction_learning.py 与构筑课程接口；各角色检查点。

前置：正式课程具备 W10 对应运行版本、时期资产、课程恢复绑定和训练恢复授权。内战容差、2610 配额映射及反馈统计政策在各自使用前确定。授权的隔离学习对照用其独立存档，按 W06 验证。

具体动作：

1. 正式恢复获准后从 `2207-course-006-cuda` 接续，保留课程计数。复用已构造的 Ice WindBot 与 `CyberDragonExecutor` 的冻结对手配置、两种座次、内核终局与重放核验。既有 16 局配对为 `no_strict_label`。时期资格、对手强度、换备 BO3 与其他维护来源各取对应证据，再用于相应课程或独立验收。[实际对手与对局回执](../../../../_local_cpu_20261027/reports/gpu-course-20261111/2207-course-006-cuda/runtime-evidence/observed-course-evidence-006/comparison.json)
2. 按 2207→2210→2610 完成现行慢档课程，区分完整大场与 BO3 小局；同一资源/驱动下评构筑，更新驱动后统一重评。
3. PPO 只消费符合当前策略要求的采样；历史 replay/bot 轨迹用于单列监督/蒸馏。真实引擎和动作窗口证据齐全后才生成动作标签。
4. 按累计实例 GPU 小时记录安装、空转、评估和失败耗时，沿统一设计的约 100 GPU 小时上限及初始分配。已获准的运行异常或耗尽预算时保存可恢复边界并核对实例停止、实际计费和续接状态。用合格样本、更新和实际吞吐证据判断改配需求。
5. 冻结模型、参考、对手、牌表、种子和统计政策后做独立终验。2207 和 2210 各按冻结对手完成至少 200 外战、200 内战 BO3，分别报 95% 置信区间、座次、换备和分对手结果。2610 按实际小局的先后手核对其独立阈值。预算内样本不足则保存已有权重、实际结果和缺口。
6. 用至少两套未针对训练且机制不同的卡组核对迁移，公平比较基模+LoRA 与同结构随机初始化，并披露间接见过的来源。

预期结果：完成课程、四角色学习、独立能力评价和泛化比较。

验证方法：V9、V10；独立样本、95% 置信区间、对手分组、先后手、平局、失败和超时分类。

通过标准：达到现行训练量和独立验收要求，2207/2210 外战/内战与 2610 先后手指标分别达标，更新与恢复成立。

失败/回退：保存课程边界，按资料、构筑、驾驶或调度原因交回对应树修复；预算调整单独决定。

### W12：PC 产品、社区更新和发布回滚

归属与交接：统筹树负责联合打包与产品编排；决斗树负责引擎、机器人和客户端互操作；构筑树负责构筑服务及导出。

目标文件：统筹树修改 scripts/deployment_prepare.py、发布配置、宿主集成及必要 UI；决斗树修改 scripts/bot_deployment.py、src/ygo_kito/bot_deployment.py 和客户端运行接口；构筑树修改 construction_service.py、scripts/run_construction.py 及导出接口。文档跟随相应实现。

关键符号：prepare_bundle、verify_bundle、preflight、现有 Executor 和 JSON Lines 接口；拟扩展联合 release manifest。

前置：W10 的 main 集成版本；UI 实施分工及发布内容确定，能力评价采用 W11 结果。

具体动作：

1. 统筹从 main 集成提交制作源码包，接入决斗/构筑交付的资源和模型，联合清单绑定提交、依赖、ABI、语义、时期、布局及恢复范围。
2. 统筹汇总实际分发组件的许可证、来源和对应源码提供安排。
3. 决斗树接可独立安装与更新的社区 YGOPro 执行端，沿等价玩家观察和合法动作接口处理超时、非法选择和连接中断。构筑树完成服务与导出，统筹接产品入口，外部 LLM 和 DSH 沿可选接入方案。
4. 在目标 PC 安装、导入资源与模型并启动，走通真实构筑、社区客户端加载 YDK、适用 CB、正常对局、BO3 换备、读取支持的回放、保存、重启恢复和回滚。界面显示后端实际状态。
5. 资产更新走 staging→差异解析→兼容检查→语义/构筑核对→原子切换，不自动跟踪上游 HEAD；保留上一联合版本。
6. 报告 PC 冷/热启动、动作中位数/P95/P99、构筑时间、RAM/显存和超时，同步检查质量与恢复。

预期结果：一个可复现安装、能完成任务、可更新及回滚的正式交付组合。

验证方法：V11；在干净目标安装位置使用真实发布包操作，不用开发目录启动成功代替发布包验收。

通过标准：联合包功能、恢复、互操作、性能和发布组成通过；具体对外发布按用户授权执行。

失败/回退：切回上一完整源码/资源/模型组合，问题交由相应树修复。

## 4. 验证方法与命令定位

在实现归属树运行相应检查；跨树接口在消费端验证，最终端到端检查使用 main 集成版本。

| 编号 | 方法/入口 | 必须保留的证据 |
| --- | --- | --- |
| V1 | scripts/check_merge_candidate.py 的显式 CPU 白名单，按待集成版本的 MODULES 运行 | 绑定提交、锁与环境，failures/errors/skipped 均为 0。远端 CI 另记 |
| V2 | effect_records、effect_blocks、effect_lua 的定向验证和词典导出读回；动态依赖交给 W03 | 锁定范围、脚本/helper、静态与执行事实来源、重要字段、冲突和影响卡片；覆盖计数不冒充静态完备 |
| V3 | 现有合法 effect-duel 或重放执行原脚本，经公共适配接入库存与统一评价；同五份历史输入逐项对照 | 原真实缺口、执行/适用条件/构筑消费及同族正反例，版本、预算、动作结果；各历史任务的实际 S 或区间、参考比较及 Gate |
| V4 | tests.test_construction_functional_quality、test_construction_layers、test_construction_theme、test_construction_inventory、test_construction_relations 等相应明确案例 | 公式、权重、损失、形态、共享变量和反刷分结果 |
| V5 | 定向 cold/warm/incremental/resume 对照，测试同事实与不同事实的键 | 值/边界/决策、命中、求解次数、重算范围、正常恢复 |
| V6 | tests.test_construction_selection、test_construction_cli、test_construction_service、test_construction_workflow、test_construction_calculation_resume 及实际 CLI／服务 | 实际物化数、获选 YDK 三区及其 S4/S5、旧档和事实变更、恢复及停止原因、冻结权重下的真实偏好与去重 |
| V7 | 既有 CUDA 环境的冻结输入对照和真实全链路计时 | 设备、dtype、完整结果、各阶段时间、内存、显存和同步次数 |
| V8 | tests.test_construction_recognition 及构筑实际入口。独立实验使用现有数据和训练入口 | off/observe/assist 行为、实际预测版本、召回与误召回。独立实验另存来源／机制组、分项指标、实际更新及选模／校准／终验隔离 |
| V9 | 现有基础 CB、构筑反馈与正常规则执行入口。训练阶段用独立存档验证 | 当前候选、合法动作／结算、确认失败与待定、反馈归因和去重。实际训练另记参数、留出选择及同设备恢复 |
| V10 | 按冻结课程和独立评价配方执行 | 完整大场、小局先后手、置信区间、对手/参考隔离及 GPU 小时 |
| V11 | deployment_prepare bundle/verify/preflight 加真实 PC 产品操作 | 实际包、安装启动、完整任务、互操作、保存恢复、回滚和性能 |

V3 使用[原始静态输入包](../../../../.cache/construction-optimization-20261114/w02-effect-family-audit/historic-static-inputs.json)、[11 月 19 日复算方法](../../../../.cache/successor-review-20261119/recheck.py)和[五份基线结果](../../../../.cache/successor-review-20261119/assessment.json)。相关实现变化后，沿该方法在 N 盘项目缓存下的独立目录使用本次实际检出及其文件身份、同一时期资源和原牌表复算受影响输入。11 月 19 日的结果作为只读基线对照。核对原脚本／helper 的合法场景、构筑取到的条件、库存用途及同一 Evaluation。参考单独计算，四个候选由 `construction_gate` 报 `status`、`outcome` 和原因。该固定输入实验与 W06 的真实生成、旧档恢复及停止原因分别验。

CPU 白名单使用与 requirements/ci-cpu.txt 匹配的既有 WSL 环境。CPU_PY 指该会话内可供子进程使用的解释器，VALIDATION_CPU_DIR 指 /mnt/n/YGO-Kito/.cache 下的本任务输出。工作目录是待验证的实际候选或集成检出，CLI 子进程依赖沿[已核实的 WSL 复核条件](../../../../.cache/construction-optimization-20261114/w10-main-candidate/W10-main-candidate-receipt.md#cli-超时复核)加载。

```bash
OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 "$CPU_PY" -B scripts/check_merge_candidate.py --output "$VALIDATION_CPU_DIR"
```

词典构建从构筑树运行，输出使用新的 N 盘目录。大写参数取对应资源清单：

```bash
python -B scripts/build_effect_block_dictionary.py --assets NATIVE_ROOT --output NEW_DICTIONARY --report BUILD_RECEIPT
python -B scripts/audit_card_library.py --assets NATIVE_ROOT --dictionary NEW_DICTIONARY --mirror EXISTING_CDB_MIRROR --output NEW_AUDIT_DIR
python -B scripts/check_card_library_repairs.py --live NEW_AUDIT_DIR/live-blocks.jsonl.gz --review REVIEW_DIR --output REPAIR_OUTPUT_DIR --audit-summary NEW_AUDIT_DIR/summary.json
```

NEW_DICTIONARY 是 SQLite 词典；--live 接收导出的 gzip JSONL。EXISTING_CDB_MIRROR 使用已有卡库镜像，NEW_AUDIT_DIR 使用新目录；REVIEW_DIR 含 all-confirmed-findings.jsonl 和 additional-confirmed-findings.jsonl。该步骤检查结构回读，语义检查见 V2/V3。

获准的真实构筑验证从实际验证检出启动，WORKSPACE 对应同一源码。NATIVE_ROOT 指 N 盘承载的 WSL 原生资源目录 /home/chaos/.local/share/ygo-kito/native，NEW_OUTPUT 指独立 N 盘验证目录。在线模式使用 --mode online --seconds SECONDS。

```bash
/home/chaos/.local/share/ygo-kito/cuda312/bin/python -B scripts/run_construction.py --checkpoint CHECKPOINT --model-binding MODEL_BINDING --environment ENVIRONMENT --workspace WORKSPACE --native-root NATIVE_ROOT --period PERIOD --request "$REQUEST_TEXT" --output NEW_OUTPUT --mode development --device cuda:0 --candidate-budget 5
```

首副交付将 PERIOD 设为 `2022-07`，REQUEST_TEXT 设为已固定的真实请求，其余占位参数取对应版本。复读 `selection.json`、`task.json` 和获选 YDK，对照 S4/S5 与停止状态。隔离批次沿自身 `--resume KERNEL` 续接，获单独 CB 授权时使用 `--basic-cb`。正式构筑、run-007 和正式课程沿各自暂停边界接续。[构筑运行与输出](../../development/construction-admission.md) · [真实 CLI 与导出函数](../../../../worktrees/ygo-construction/_publish_20261030/scripts/run_construction.py)

认知训练从统筹树使用当前实验保存的 config 和 handoff 命令，新语义资料使用新 config/run。决斗运行从决斗树加载代码，各角色的输出目录独立。

发布源码包的现有命令：

```bash
python -B scripts/deployment_prepare.py bundle --workspace WORKSPACE --output SOURCE_BUNDLE
python -B scripts/deployment_prepare.py verify SOURCE_BUNDLE
python -B scripts/deployment_prepare.py preflight --workspace WORKSPACE --config DEPLOYMENT_CONFIG --output PREFLIGHT_RECEIPT
```

打包由统筹维护，WORKSPACE 对应 main 的候选集成版本。资源/模型联合清单在 W12 中接入。

## 5. 完成标准与责任树

| 问题 | 责任包 | 完成标准 | 责任树 |
| --- | --- | --- | --- |
| 重复预检/循环 | W01、W05、W06 | 资源代次复用，续算推进，同一缺口无重复计算 | 决斗资源、构筑求解、统筹调度 |
| 暴力计算 | W03、W05 | 结果一致，分量/分配步骤减少，完整评分完成 | 构筑 |
| 五候选/只留最佳 | W06 | 含原构筑实际物化 ≤5。获选 YDK 三区与完整评价、实际准入对应，未决可恢复 | 构筑 |
| 参考重算 | W05 | 同语义参考一次求解，变化正确失效 | 构筑 |
| GPU | W07-B、W08、W11 | 构筑批处理用完整任务核对收益。认知和正式训练各自验证实际更新和恢复 | 各模型所属树 |
| 社区规则复用与卡库适配 | W02、W03 | 原脚本/helper 的执行事实被真实构筑消费，原失败机制闭合、跨主题复用；历史能力逐项交付，覆盖统计与语义完备分开 | 构筑适配、决斗执行 |
| 评分和防刷分 | W04 | 统一 Evaluation、公式及各形态通过 | 构筑 |
| 认知 | W08 | 构筑消费合格能力并验证候选召回。独立训练使用自然输入与分项评价 | 统筹主责，构筑消费，决斗提供轨迹 |
| 项目归一 | W00、W10 | 三树专项提交、共享接口接通、main 集成与单一设计入口 | 三树各自交付，统筹组织集成 |
| 需求和学习闭环 | W06、W09-B、W09-O、W09-D | 原目标、当前候选 CB、分类反馈和真实候选样本去重。实际消费更新、同设备恢复及留出表现按授权分别验证 | 统筹→构筑→规则执行，各模型消费各自反馈 |
| 能力验收 | W11 | 训练量、独立胜率/区间和预算达标 | 统筹编排，三树训练 |
| 正式上线 | W12 | 联合包、安装/恢复/互操作/回滚及许可 | 统筹发布、决斗互操作、构筑服务 |

## 6. 日常协作与交接

每项任务分别记录工作包和改动单元，并附归属树、目标文件、依赖提交、实际调用入口及验收证据。提供方完成接口后及时提交，消费方接入后验证自己的调用。共享文件由主责树维护。

集成按成熟逻辑单元进行，跨模块冲突只交回相关双方处理。独立工作继续推进，已有有效检查直接复用。交接时给出实际提交、剩余改动、运行位置和下一项任务，沿现有 AGENTS.md 执行对话及权限规则。

软件、训练、能力和 PC 发布按各自完成标准交付，三棵专项树始终保留其开发职责。
