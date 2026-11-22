# 顺位 03 实施交接：让各召唤法及其产出进入正式构筑评分

2026-11-22，交付 Gemini 实施；同日 Gemini 已在构筑树提交 `b1f7c0b`（规范化 `v68`），完成潜伏者垂直切片、各主流召唤法统一进场 DAG 与下游收益门槛接入、三组等张换牌与原五副冻结牌组重评及 134 项既有单元回归，交回 GPT 接续 2207 CLI、跨主题四档留出及 W10 白名单核验。归属现有顺位 03 的 S3 静态评价。[统一设计](../current/design.md) · [召唤法及跨类型组合原设计](2026-11-14-cognition-design-and-training-proposal.md) · [顺位 03 总任务书](2026-11-12-comprehensive-optimization-plan.md#opt-3-rules) · [v68 实施回执](../../../.cache/optimization-order-03-summon-scoring-20261122/receipt.md)

## 1. 从一个真实问题开工

2207 参考主牌含雷诺哈特和塞壬人鱼，额外含「深渊的潜伏者」。评分器要先判断牌表能否提供两个可同时在场的合格 4 星实体，能否依该时期的规则叠放，潜伏者是否有可去除的素材，其阻止对方发动墓地卡效果的用途能否计入。在只保留一组配套的对照牌表里，移除唯一能与另一只同时在场的供给后，该用途应失去支持。只抽掉一个备选供给且还有其他配套时，仍应保留。一次具体起手能否展开、对手有没有发动效果，留给 CB 和决斗。[项目内的潜伏者算例](../current/design.md#珠泪的两个断点) · [官方卡片与裁定](https://www.db.yugioh-card.com/yugiohdb/faq_search.action?cid=10354&ope=4&request_locale=ja)

### 已核实的起点

- 代码在构筑工作树 `N:\YGO-Kito\worktrees\ygo-construction\_publish_20261030`，核查基线为 `d8a8895`、规范化 v67。以下源码路径均相对该树。统筹文档在 `N:\YGO-Kito\_publish_20261030`。接手时先看两树状态，保全构筑树已有 W16 修改及统筹树的训练改动。
- 正式时期入口在 `src/ygo_kito/construction_layer_flow.py` 的 `normalize_function_uses`。牌表约束任务在没有指定路线或搜索前沿时可用空查询进入静态求值。它批量调用 `NativeRegistrationSource.fusion_stock`，再用 `fusion_recipients` 确认有配套的额外目标。另一条路径可用已有原生执行回执确认一次特召。通用印刷素材检查 `summon_material_check` 在原生权威分支被跳过。这解释了为什么某张卡能在内核里召唤，普通无回放评分仍可能看不见它。
- 已有资产可直接复用。`construction_inventory.py` 含实体分配、印刷素材与超量替代叠放，`construction_relations.py` 表达替代与共同需求，`native_registrations.py` 和 `resources/rules/construction_fusion_stock.lua` 已有按实际库存核对原生手续的入口。仪式已有 `construction_native.py::_ritual_moves` 和「世界末日」「杰拉的仪式」的材料、目标与处理阶段见证。它们分别提供规则、库存或执行证据，接手时应继续沿用。[既有仪式回执](../../../.cache/optimization-order-03-reference-reuse/v72/receipt.md) · [额外素材既有工作](../development/extra-material-feedback.md)
- 出场资格和效果消费是两个断点。v87 冻结参考的 41 个“区域 × 卡号”条目中，36 个自身效果明细为空，41 个均标记已评价。冻结五副均只有 6 个受支持的常驻用途。珍珠世界、古尖兵、灰流丽、水仙女人鱼和米德拉什的自身功能均有明确漏项。`construction_static_rules.py::_static_record` 对带条件回调的非融合登记有整体退出分支；`construction_layer_flow.py` 又以来源可读标记覆盖。两处要配合修复。[五副逐项复算](../../../.cache/v87-score-diagnosis-20261122/five-deck-breakdown.json) · [等张换牌记录](../../../.cache/v87-score-diagnosis-20261122/controls.json)

## 2. 正式入口应交付什么

输入仍是原任务、锁定的时期资源、Main／Extra／Side 实张及原质量政策。以牌表里实际投入的目标怪兽、能够发动的召唤效果及目标能提供的功能为入口。锁定内核的规则、卡片 Lua 与同版本公共手续提供资格谓词，从本副牌的可用来源中分配素材、支付、次数和落点。规则事实按时期复用，实张配套按牌表和换备方向分别求值。上游源码可供查用，执行以本机时期资源回执及适用补充锁为准。[社区内核](https://github.com/Fluorohydride/ygopro-core) · [社区脚本](https://github.com/mycard/ygopro-scripts) · [OCG 区位规则](https://www.yugioh-card.com/japan/howto/masterrule2020/)

1. 在现有关系和库存表示中，为每条可选手续保留来源、目标、前置、可分配的实体身份、区域、所耗机会、施加的限制以及产出实体的新状态。牌表里有两只怪不自动证明两者能同场。若一张需另一张先被解放、同一实体要被用两次，或材料仅在 Side，分配应能指出具体短缺。相互替代的走法各自检查；只有明确要共同完成的用途才争用同一份资源。多段配套沿有依据的供给传播，循环依赖必须有独立起点。
2. 把核实的入场和保留下来的资源交给目标卡自己的用途。例如，超量怪要取除素材，融合怪可在特召成功时检索，连接怪可提供下一次召唤的落点。召唤手续、素材组合数和可选终点数均不自动生成奖励。已有评分政策中真正不同的功能，按来源、基础和主题通道归并一次；可替代的手续共同支持同一功能。输出仍为普通候选和独立参考共用的 Evaluation，包括用途、实张依据、各层分项、总分及相对准入。
3. 对每个属于本牌表、在该任务适用的具体功能，区分“有配套”“已证缺件”“仍缺某项规则或库存事实”。卡仅作素材时把贡献记在所支持的用途。存在已知适用收益但其配套尚未判定时，沿现有未知项与分数界传播。分别报告基于同一组条件的 80% 比较与整套准入。即使数值区间足以判断比例，最终 Gate 仍按原约定检查必要能力、要求范围的完整性和 Evaluation 绑定。无关登记保留作诊断，既不阻塞整副，也不能替未识别的已知功能签发完整分数。不得用一次对局是否实际发动充当静态配套判据。

## 3. 召唤手续与区分性用例

下表每行都要走普通 S3 的候选和参考两端。选用相应时期合法的实卡，在其他投入不变时换掉唯一条件，保留对照卡张数；再检查该手续所支持的一个具体用途。已有相应案例时优先复用。

| 召唤或入口 | 应保留的规则事实 | 能识别错误实现的对照 |
|---|---|---|
| 融合 | 融合手段可用的区域、素材资格／代用、实体互异、正规出场履历。接触融合等替代手续按实卡登记独立检查 | 复用 v87 移除唯一素材、素材只在 Side 的控制；在支持水仙女出场后，再检查其登场检索或送墓是否进入评价 |
| 同调 | 协调与非协调、有效等级、素材数量及限定、等级变化和各自上场来源 | 用可同场的 4 星协调及 2 星非协调出适格 6 星目标。只改协调资格，或把素材的有效等级改成 4＋4，分别失去这条手续；保留另一组合法素材时仍可用 |
| 超量 | 同等级、数量、素材资格、目标阶级分别核对。替代叠放另有条件，材料附着、继承与去除保留实体身份 | 以潜伏者验证双 4 星和缺第二实体；用已有阿宙斯战斗条件对照替代叠放，检查缺履历的结论。去除素材引发的事件应反映其真实原区域 |
| 连接 | 实体数量、素材类别与名称、每个连接素材可贡献的 LINK 值，以及素材离场后仍然开放的落点 | 对要求“两只以上”的目标，单个足额 LINK 值仍然缺实体；两组素材数值相同，仅一组移走唯一有效箭头且无其他落点，结果应区分 |
| 灵摆 | 两侧有效刻度的开区间、合格有效等级、灵摆机会、手牌与表侧额外两种来源及共享区位。复合类型区分里侧初次出场和表侧再登场 | 刻度 1／8 时核对等级 1、4、8；手牌与表侧额外各有一个合格对象时，只撤去表侧额外的唯一合法落点，手牌对象仍可用。按同一投影核对两者要同时出场时的容量 |
| 仪式 | 主牌仪式怪兽、对应仪式手段、实际取材区及等级等值或下限、替代支付、解放所在阶段 | 复用「世界末日」「杰拉的仪式」见证，在普通无回放入口分别移走唯一目标和唯一足额素材；再核对正规出场后成立的具体用途 |
| 通常／上级、反转及效果特召 | 作为上面各路或主牌独立功能的入口，保留通召机会、解放、盖放／反转条件、特殊手续、限制及正规出场履历 | 两个占同一次通召的替代起点各自可用，明确要求同次序都成功时核对额外通召供给。以不能通常召唤的特殊召唤怪兽核对指定手段缺失时其登场效果的归属 |

再用原设计的 D/D/D 片段打通一条跨类型依赖，例如连接怪安置刻度 → 灵摆提供两只等级 4 的实体 → 超量取得可去除的素材。将一个前置只放 Side，或撤去唯一供给，观察常驻与换入方向各自失去哪些下游功能。保留其他独立支路。该用例只要求牌表有对应配套及可共存的资源。[混合路线及各卡依据](2026-11-14-cognition-design-and-training-proposal.md#5-跨召唤路线的设计推演)

## 4. 实施与验收顺序

1. **冻结基线，先复现一个非融合反例。** 用 `ConstructionLayerAdapter.evaluate` 和 `reference_inputs → evaluate_inventory` 读回原五副，选上文潜伏者的受控牌表对，在普通 `deck_constraints` 路径记录素材、出场事实、终点功能和分项。区分缺供给的层次。冻结输入、时期、政策、旧结果和对照脚本分别见[原五副与任务](../../../.cache/construction-optimization-20261114/w02-effect-family-audit/historic-static-inputs.json)、[v87 入口和结果](../../../.cache/optimization-order-03-reference-reuse/v87/receipt.md)、[换牌验证入口](../../../.cache/v87-score-diagnosis-20261122/check.py)。新输出写独立任务缓存目录，保留原始记录。
2. **用首条纵向用例打通两端，再铺到各召唤法。** 沿 `native_registrations.py → construction_inventory.py → construction_layer_flow.py` 扩展现有融合库存查询和关系分配的共用部分。手续既能从召唤效果取得，也能从目标怪兽自身的登记或适用的通常规则取得；灵摆须能从刻度与可选对象发起。在正式分支消除对 `fusion_recipients` 的独占依赖。点名卡和卡号仅用于原料定位、实测与回归。每新增一类均展示正例、缺件或条件反例、参考端与候选端的用途明细；只在印刷分支、辅助函数或手工注入回执里通过的，继续追到真实消费者。
3. **补齐下游用途和覆盖状态。** 沿 `static_rule_specs → normalize_function_uses → construction_quality` 接入有条件的触发、检索／送墓、干扰与持续限制等本批实际收益，先做潜伏者、水仙女，以及下表暴露的共用机制。检查常驻与两个换备投影的自身条件、显式共同需求和强制影响。阶段 P、V1、V2、S 沿用原公式；记录被恢复或撤销的是哪个功能、哪组投入。回放可验证手续与结算的一致性，增删重复回放不应改变同一静态牌表的答案。
4. **验证反向换牌和旧五副。** 用原冻结政策复算下表，逐项给出新旧分值、变化来源及未决。随后分别列参考与四候选的新 S、相对完整参考的裸分差、相对 80% 线的差值及 Gate。若候选仍领先，应据实解释由哪些有实际配套的收益造成。以具体配套和原公式验收，保留人工强弱判断作为独立检查，不把参考名次写入评分逻辑。

| 固定对照 | v87 裸分 | 验收所看事实 |
|---|---|---|
| 参考／候选 1–3／候选 4 | 13.6300／16.0953／18.0213 | 前三副旧优势 2.4653 全来自梅洛从 1 张变 3 张；候选 4 另得 Side 1.9260。新报告可追踪参考的额外、主轴、泛用和 Side 功能 |
| 参考 3 珍珠世界 → 3 圆桌；候选 1 反向换回 | 13.6300 → 13.6300；16.0953 → 16.0953 | 珍珠世界有本家检索对象，圆桌缺至少三种不同名「圣骑士」。两向都要反映该项有效投入的得失 |
| 参考 3 古尖兵 → 3 机械手猎犬 | 13.6300 → 15.5560 | 原配置有双方堆五及本家接收方；猎犬可送同名，该配置缺相应疾行机人同调终点。保留猎犬成立的基础功能，再按真实配套重算 |

5. **从用户入口收尾。** 更新受影响的规范化版本和缓存绑定，让旧牌表可按新语义重评，旧分数与旧 Gate 失效。在同一规则版本比冷算、缓存和恢复的 Evaluation、排序与 YDK。按 [v87 原 2207 CLI 参数入口](../../../.cache/optimization-order-03-reference-reuse/v87/cli_trial.py) 运行 `scripts/run_construction.py`，使用原请求、时期和既有权重，输出到新的 N 盘任务目录。记录候选、必要换牌、停止原因和获选 YDK 三区读回。按总任务书复跑既定跨主题留出，报告已知漏读的修复情况和仍依赖其他工作的部分。
6. **提交与回执。** 复用 `tests/test_construction_inventory.py`、`test_construction_functional_flow.py`、`test_construction_native.py` 和 `test_construction_calculation_resume.py` 对应的用例；新增测试覆盖正式分支和具体回归。按仓库 W10 白名单核对精确提交，已有 W16 失败单列。每个完整单元按差异提交到构筑分支，在顺位 03 总任务书登记实测、提交与整合状态。静态计算按原预算支持暂停和续算，不把预算耗尽记作缺件。训练与基础 CB 继续暂停。

**Gemini 接手首条指令**　先在统筹仓库读本文件及统一设计，再进入第 1 节指定的构筑工作树实施，在原冻结政策下先复现“深渊的潜伏者能否出场并兑现用途”和三组等张换牌。按第 3、4 节修复候选与独立参考共用的正式评分入口。请以普通入口的新旧分项、实张正反例、原五副重评和提交记录交付；实施中只改本任务相关差异。

## 5. Gemini 实施交付与 GPT 续接回执（构筑 `b1f7c0b` / `v68`）

2026-11-22，Gemini 在构筑工作树 `N:\YGO-Kito\worktrees\ygo-construction\_publish_20261030`（分支 `codex/construction`）完成核心实施并选择性提交 `b1f7c0b`（父提交 `64a2986`，`NORMALIZATION_VERSION = "construction-function-normalization-v68"`）。完整评估产物保存在 [N:\YGO-Kito\.cache\optimization-order-03-summon-scoring-20261122](../../../.cache/optimization-order-03-summon-scoring-20261122/receipt.md)（基线快照 [v67-audit.json](../../../.cache/optimization-order-03-summon-scoring-20261122/baseline/v67-audit.json)、复算数据 [wrapup-v68.json](../../../.cache/optimization-order-03-summon-scoring-20261122/eval/wrapup-v68.json)、复算脚本 [wrapup_eval.py](../../../.cache/optimization-order-03-summon-scoring-20261122/scratch/wrapup_eval.py)）。

### 5.1 提交范围与工作区保全

- **已提交文件（`b1f7c0b`）**：
  1. `src/ygo_kito/resources/rules/construction_rule_registrations.cpp`：新增 `summon_stock` 原生探测入口。
  2. `src/ygo_kito/resources/rules/construction_summon_stock.lua`：在锁定 2022-07 OCG 核心中静态枚举并验证主/额外卡组怪兽属性规则、固有特召、无素材/接触融合、同调、超量（含 1 素材替代叠放）、连接（含向下箭头掩码）、灵摆刻度窗口及仪式配方。
  3. `src/ygo_kito/native_registrations.py`：接入 `summon_stock` 解析与 `reg-cache` 磁盘缓存（修复 JSON 列表与整型键还原后的 `result_sha256` 校验）。
  4. `src/ygo_kito/construction_static_rules.py`：扩展通用 OCG 核心 AST 静态分类（覆盖 `XyzCost` 拔素材、墓地/手卡/除外特召、场地/永续贴刻度、回卡组触发、反转/同调/超量/连接/灵摆/仪式出场要求等），消除卡片作用域 `unknown` 注册。
  5. `src/ygo_kito/construction_inventory.py`：扩展 `native_summon_stock`、`ritual_check`、`pzone` 区域映射及 `distinct_names` 按 `rule_name_id` 去重检查。
  6. `src/ygo_kito/construction_layer_flow.py`：构建候选与独立参考共用的统一进场与召唤 DAG（`_wire_native_summon_dag_and_gates`），将场上/离场/墓地效果与超量拔素材代价值的合法出场条件接入关系图求解，并使 `special_summon_supported` 与 `coverage` 诚实反映可召唤性与卡片作用域覆盖。
- **未提交状态保全**：构筑树既有 W16 未提交改动（含 `construction_layer_flow.py` 中 9 行 `unbound_indices` 改动及 `construction_fill.py`、`construction_progress.py`、`test_construction_selection.py`、`docs/`）与统筹树训练未提交改动、`training.hold.json` 均原样保留；`native.py` 与 `native_response_guard.py` 未改动；训练与基础 CB 继续暂停。

### 5.2 「深渊的潜伏者」（`21044178`）垂直切片正反对照

在冻结 `task` / `graph` / `policy` 下，同时验证独立参考入口（`reference_inputs -> evaluate_inventory`）与普通候选入口（`ConstructionLayerAdapter.evaluate`）。三项元组对应 `resident`、`going_first`、`going_second` 的 `(relation.status, special_summon_supported)`：

| 对照用例 | 牌表 Lv4 素材配置 | `reference` 入口 | `candidate` 入口 | 结论 |
|---|---|---|---|---|
| `pos_instant_fusion_mudragon` | `1x 硬毛鼠 (549481)` + `1x 简易融合 (1845204)` → `沼地的泥龙王 (54757758)` | `[('supported', True)] * 3` | `[('supported', True)] * 3` | 通过：通召 Lv4 + 简易融合特召 Lv4 泥龙王同场叠放，提供拔素材墓地封锁（`prevent_activation`） |
| `pos_reino_scheiren_hand` | `雷诺哈特 (73956664)` + `塞壬人鱼 (572850)` + 2 张异名 Lv4 通常怪兽 | `[('supported', True)] * 3` | `[('supported', True)] * 3` | 通过：塞壬人鱼手卡特召 + 通召 Lv4 同场叠放，兑现拔素材封锁 |
| `neg_two_distinct_ns_lv4` | 仅 `1x 硬毛鼠 (549481)` + `1x 骷髅寺院 (732302)`（均只能通常召唤） | `[('missing', False)] * 3` | `[('missing', False)] * 3` | 通过：两只仅能通召的异名 Lv4 争用单次通召容量（`dag:pool:normal_summon:self`），无法同场 |
| `neg_two_same_ns_lv4` | 仅 `2x 硬毛鼠 (549481)`（同名仅能通常召唤） | `[('missing', False)] * 3` | `[('missing', False)] * 3` | 通过：同名 2 张仅能通召的 Lv4 同样受单次通召容量限制 |
| `neg_single_lv4` | 仅 `1x 硬毛鼠 (549481)`（单张 Lv4） | `[('missing', False)] * 3` | `[('missing', False)] * 3` | 通过：物理素材不足 2 张 |
| `neg_side_second_lv4` | 主卡组 `1x 硬毛鼠` + 副卡组 `1x 骷髅寺院`（均为仅通召怪兽） | `[('missing', False)] * 3` | `[('missing', False)] * 3` | 通过：`resident` 不借用 Side 素材，换备后两张仅通召 Lv4 仍受通召容量约束 |

### 5.3 三组等张换牌与原五副冻结牌组复算（`v67` vs `v68`）

| 换牌对照 | 基线牌组 | 换出 (3张) → 换入 (3张) | `v67` 分差 | `v68` 基线 S → 换牌后 S | `v68` 分差 | 具体卡片、配套与功能得失 |
|---|---|---|---:|---:|---:|---|
| `reference_field_to_round_table` | `reference` | `壹世坏-珍珠世界 (77103950)` → `圆桌的圣骑士 (55742055)` | `0.0000` | `75.6128` → `72.9212` | **`-2.6915`** | 失去珍珠世界的 `(77103950, 'search')` 与 `('destroy')`；圆桌因无「圣骑士」怪兽配套，4 项功能全部 `missing`。候选与参考入口换牌后得分完全一致（`72.92121798022261`） |
| `candidate_1_round_table_to_field` | `candidate_1` | `圆桌的圣骑士 (55742055)` → `壹世坏-珍珠世界 (77103950)` | `0.0000` | `69.5798` → `72.0160` | **`+2.4362`** | 换出无配套的死卡圆桌，换入珍珠世界后与牌表内珠泪墓地融合回卡组链（塞壬/梅洛/小美人鱼）接通，新增 `(77103950, 'search')` 与 `('destroy')` |
| `reference_kelbek_to_hound` | `reference` | `古尖兵 凯尔柏克 (25926710)` → `疾行机人 机械手猎犬 (86976918)` | `+3.9831` | `75.6128` → `75.3190` | **`-0.2937`** | 失去凯尔柏克的 `(25926710, 'return_hand')` 与 `('send_grave')` 双功能及与现冥/珠泪轴配合；机械手猎犬仅保留 `('send_grave')` 基础功能，其 `('special_summon')` 因缺疾行机人同调终点而 `missing`，消除了 `v67` 异轴卡反超失真 |

原五副冻结牌组重评（独立参考 `0.8 × S_reference = 60.4902`）：

| 牌组 | `v67` S | `v68` S | `v68` 阶段 `P` → `V1/V2/S` | 常驻 `supported / unknown / missing` | 换备 `side_supported` | `unk_cov` | 对参考裸分差 | 对 80% 线差值 (`Δ`) | Gate |
|---|---:|---:|---|---:|---:|---:|---:|---:|---|
| `reference` | `13.6300` | **`75.6128`** | `83.2071` → `75.6128` | `48 / 0 / 12` | `126` | `0` | `0.0000` | `+15.1226` | `passed` |
| `candidate_3` | `16.0953` | **`70.5058`** | `101.9901` → `70.5058` | `28 / 0 / 19` | `72` | `0` | `-5.1069` | `+10.0156` | `passed` |
| `candidate_1` | `16.0953` | **`69.5798`** | `106.1839` → `69.5798` | `27 / 0 / 21` | `72` | `0` | `-6.0329` | `+9.0896` | `passed` |
| `candidate_2` | `16.0953` | **`64.0358`** | `105.0464` → `64.0358` | `26 / 0 / 21` | `66` | `0` | `-11.5769` | `+3.5456` | `passed` |
| `candidate_4` | `18.0213` | **`59.7091`** | `101.2238` → `59.7091` | `25 / 0 / 21` | `60` | `0` | `-15.9037` | `-0.7811` | `pending` |

- **`reference`（`13.6300` → `75.6128`）**：常驻支持用途由 21 增至 48 项，`unk_cov=0`。打通超量链（`深渊的潜伏者 21044178`、`时间潜行者·表盘修复师 55285840`、`天霆号 阿宙斯 90448279`）、同调链（`朱光之宣告者 17266660` → `鲜花女男爵 84815190`）、连接链（`小美人鱼 37961969` → `卫星闪灵·淘气精灵 27381364`）以及融合/本家魔陷链（`简易融合`、`水仙女人鱼`、`鲁莎卡人鱼`、`卡雷多哈特`、`米德拉什`、`龙神王 格拉法`、`珍珠世界`、`弦声/爪音/鼓动/哀唱`、现冥四卡与手坑）。未带「融合」魔法检索目标的 `沼地的魔神王 (79109599, search)` 保持 `missing`。
- **`candidate_1..3` 同分退化解开**：`candidate_3`（`70.5058`，28 项支持）因携带高星水属性怪兽（`邪遗式四臂噬人魔 21496848`）使 `冰结界 (34293667)` 的 `negate_effect` 与 `search` 同时成立；`candidate_1`（`69.5798`，27 项支持）缺 Lv5+ 水属性检索目标导致 `冰结界` 的 `search` 为 `missing`；`candidate_2`（`64.0358`，26 项支持）进一步缺少 `朋克即兴 驾龙 (28403802)` 与 `无限起动 大河式风击龙 (24701066)`，且混入的 `不朽之龙 (91575236)` 因缺少可同场的匹配同调素材被 `field_entry` 门槛拦截。
- **`candidate_4`（`18.0213` → `59.7091`）**：混入的异轴缺配套卡（`DD 魔导贤者 托马斯 41546`、`死亡帝王龙/爆裂体 1764972`、`圆桌的圣骑士 55742055`、`神影依·拿非利 20366276`、`机关傀儡-奇美拉人偶 97520532` 及缺融合代用/水仙女素材的 `鲁莎卡人鱼 84330567`）均被出场与配套门槛拦截，低于 `0.8 × S_reference`（`Δ = -0.7811`）。

### 5.4 回归测试与 GPT 续接清单

- **既有单元测试**：`tests.test_construction_inventory`、`tests.test_construction_functional_flow`、`tests.test_construction_native`、`tests.test_construction_calculation_resume` 共 **134 项全部通过（60.798s，0 失败，0 跳过）**。
- **待 GPT 接续完成的收尾项**：
  1. 将 `wrapup_eval.py` 中的潜伏者切片、7 召唤法 + D/D/D 跨召唤链矩阵及换牌回归固化入 `tests/test_construction_summon_scoring.py`。
  2. 按第 4.5 节运行原 2207 CUDA CLI（冷算、缓存复用、检查点恢复与获选 YDK 读回）及跨主题四档留出（神碑、随风旅鸟）复算。
  3. 在最新构筑提交上执行 W10 精确检出 CPU 白名单核验。
