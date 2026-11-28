# 全本地原生卡池静态规则审计、评分账本防逃逸与 D4 候选池修复报告

日期：2026-11-26  
工作树：`N:\YGO-Kito\worktrees\ygo-construction\_publish_20261030`（分支 `codex/construction`，基线 `c7f3a4a`）  
定位：针对早期 Colab v3 构筑产出（`130.20` 杂牌堆虚高分）溯源出的全池静态提取、评分账本与 D4 筛选系统性缺陷，在全本地原生卡池（`15,071` 张数据库卡片 / `13,572` 个 Lua 脚本）实施通用机制级修复、重评、真实 2 轮 WSL CUDA 构筑验真与四套 CI 全量验证。全过程零单卡特判、不改禁碰文档、不推送远端/不合并 `main`。

---

## 1. 根因汇总与通用机制修复

### 1.1 静态规则与位掩码提取（`effect_lua.py`、`construction_static_rules.py`、`construction_inventory.py`）
- **复合/子类型 `type` 位掩码污染（Bug 1a/1b）**：新增 `_type_mask_query`（仅基础类型非空子集 `{1,2,3,4,5,6,7}` 保持 `type`，单比特子类型发射 `type_all`，多比特非基础掩码展开为单比特 `any`）；修复 `_selection_query`、`_builtin_card_query`、`_extract_filter_expr`、`_not_type_mask_predicate` 与 `_merge_queries`（合取 `and` 时仅对 `type_all` 按位或，绝不对 `type`/`race`/`race_any`/`attribute_any` 按位或）；在 `construction_inventory.matches()` 对越界 `type` 掩码强制全位匹配兜底。
- **早退守卫反转与自排除丢失（Bug 1c & Bug 2）**：修复 `_extract_filter_query` 对 `if <cond> then return false end` 早退守卫未取反的反转缺陷（德摩根律 `_extract_negated_filter_expr` + 末尾 `return` 解析）；保留 `not c:IsCode(...)` 与 `GetID()` 绑定 `id` 为 `{"predicate": {"not": {"field": "card_ids", "value": [...]}}}`。
- **硬阻抗误报与漏报修正（Bug 4）**：加固 `_is_self_protection_target`、`_is_self_protection_continuous`、`_is_battle_only_rule`；移除 `EFFECT_SET_ATTACK_FINAL` 到 `negate_effect` 的误映射；改用词边界正则 `\bEFFECT_DISABLE(?:_EFFECT)?\b`；阻止 `_coarse_capability_record` 将 `utility_only` 回升为硬阻抗；`_append_derived_operations` 卡组盲除严格要求 `Duel.GetDecktopGroup`，融合素材 `Duel.SendtoDeck`（`REASON_MATERIAL`/`REASON_FUSION`）不再误标 `return_deck(opponent)`（全库 `18 -> 0`）；修复 `CATEGORY_DISABLE` + `EFFECT_DISABLE` 群体无效被 `EFFECT_CHANGE_DAMAGE` 吞没为 `continuous_utility` 的缺陷（`54693926 冥王结界波` 恢复 `negate_effect`）。
- **静态前置条件与离场负面代价补齐（Gap 2A/2B/2C & Round 4）**：实现原生 `card::is_summonable_card()` 语义（`29` 个 `IsSummonableCard` 脚本，如 `混沌领域`）、`Duel.{Synchro,Xyz,Link}Summon` 额外目标与调整前置需求、融合目标过滤条件（`filter2` 写入 `selector_query` 与 `extra` 需求，消除 `雷龙融合` `unknown`）、`Duel.SelectTarget` 非平凡对象保留及 `Duel.AnnounceCard` 猜错分支不误发盲堆（`真实之名`）；新增 `_is_field_self_removal_drawback` 将强制阶段离场自回手/自回卡组负面代价（灵魂灵摆、接触融合、强制阶段自回手等，`-29` 项 `PHASE_END` 自离场）归为 `continuous_utility` 而不计正收益，并在 `construction_inventory.py` 补齐灵魂/同盟/二重/反转/卡通子类型选择器。

### 1.2 评分账本与 Side 严格化（`construction_quality.py`、`construction_layer_flow.py`）
- **`slot_ledger` 尊重 `FunctionalUse.contributes`**：非贡献用途（`own_destruction` 自伤、仅对方抽卡）不计 `uses.supported`、不授予 `scarce_support_supply`，仅含非贡献/缺失用途的卡归为 `proven_no_contribution`。
- **无效果通常怪兽与稀缺供给可达性**：已评估的非效果非灵摆怪兽在零用途、零稀缺供给、零未定价且无召唤路线引用时记为 `proven_no_contribution`（保留未评估与效果怪兽的 fail-closed 安全阀）；`_scarce_support_cards` 过滤 `category=="source"` 与自引用，仅采纳 `contributes=True` 的受支持用途并校核区域可达性。
- **不可召唤额外怪兽不充当路线素材**：`summon_route_evidence` 对原生召唤 stock 执行不动点可达性检查，排除依赖不可召唤额外卡的场上/墓地素材选项；`credit_route_materials` 对 `zone == "extra"` 仅在自身路线成立或受支持特召指向时记贡献。
- **类别自循环去重与 Side 防逃逸**：`_is_self_only_category_loop` 排除多卡名牌组中仅靠同名副本满足的类别查询（豁免显式同名 `exact_name`/`card_ids`）；`side_card_scores` 校验 Side 额外卡组怪兽的常驻 `Main + Extra` 素材及锁定内核 `summon_stock` 可召唤性，过滤非贡献/纯被动占位效果，仅由 `applicable` 效果判定阻抗，禁止未显式自引的同名自满足。

### 1.3 D4 候选池筛选与检索/构筑交接（`pool_screening.py`、`construction_retrieval.py`、`build_pipeline.py`、`build_semantics.py`）
- **根治 `setcode:181` 十进制误解析**：修复 `_extract_pool_spec` 将无 `a-f` 字母的 `LogicTag("field", "setcode:181")` 误按十进制 `181`（即 `0xB5` 灵兽！）解析的重大缺陷（统一 `int(sc_str, 16)`），彻底消除 `圣灵兽骑 雷鹰` 与 `内向尼特魔术师` 在 Round 1 混入核心与额外的问题。
- **通用分层筛选、异系列锁定与缺失子类型过滤**：修正 `_match_predicate` 的 YGOPro `is_set_card` 位掩码语义；`screen_candidates_for_pool` 与 `supplement_candidates_for_gaps` 统一从 `spec["predicates"]` 推导核心上下文（主卡/额外分别统计种族与属性，提高 `core_quoted_anchors` 门槛防止低频世界观串台）；收紧 `_UNIVERSAL_MECHANIC_SETCODES = {0x46}`（同时携带异系列或异种族锁定的融合魔法如 `雷龙融合` 判为异系列锁定）；新增 `_has_absent_subtype_lock` 过滤依赖核心缺失子类型（`灵魂怪兽`/`卡通怪兽`/`二重怪兽`/`同盟怪兽`/`反转怪兽`/`仪式怪兽`/`灵摆怪兽`）的检索与辅助卡（如 `16889337 荒魂`）；收紧手坑/泛用魔陷/泛用额外/跨效果桥接通用规则；建立 `axis_core` > `theme_support`/`summon_companion` > `generic_utility` > `cross_effect_bridge` 清晰分层。
- **D4 交接去污染**：D4 `assist` 模式下，`candidate_ids` 以已筛选 `candidate_pool` 为主宇宙并保留筛选排序、不注入未筛选游标 0 杂卡；`edit_candidates` (`review_slots`) 优先在 `pool` 内寻找替换；`_goal_candidates` 与 MILP `solve_candidates` 在 `side` 优先主卡并注入温和单调 `rank_prior`。

---

## 2. 全本地原生卡池审计前后对照（15,071 DB 卡 / 13,572 脚本）

基线：`N:\YGO-Kito\.cache\construction-colab-20261126\full_pool_audit_20261126.json`（`c7f3a4a`）  
终版实测：`N:\YGO-Kito\.cache\construction-colab-20261126\audit-baselines\full_pool_audit_postfix_20261126.json` 及 `audit_static_rules_2207_postfix.json`

| 指标 | 修复前（`c7f3a4a`） | 终版修复后（2026-11-26） | 变化 |
| --- | ---: | ---: | --- |
| 原生 DB 总卡数 / Lua 脚本数 | `15,071` / `13,572` | `15,071` / `13,572` | 全池覆盖 |
| `evaluable` / `pending_period_db` | `13,572` / `0` | `13,572` / `0` | 0 漏扫 |
| `card_scope_regs` / `unknown_card_regs` | `36,454` / `0` | `36,454` / `0` | 100% 分类 |
| `exception_count` / `open_worklist_count` | `0` / `0` | `0` / `0` | 零异常 / 零敞口 |
| 非基础 `type` 掩码污染卡数 / 查询数 | **`1,075`** / **`3,432`** | **`0`** / **`0`** | **-100%** |
| 其中多比特复合卡 / 单比特子类型卡 | `88` / `999` | **`0`** / **`0`** | **清零** |
| 含早退守卫（`if not ... return false`）脚本 | `583`（反转缺陷） | `583`（德摩根律修正） | 全修复 |
| 硬阻抗标注卡数 / 操作数 | `1,238` / `1,406` | `1,150` / `1,293` | `-88` 卡 / `-113` 操作（含修复 `冥王结界波`） |
| 硬阻抗疑似误报（战阶 / 自保 / 仅改攻） | `76` / `41` / `7` | `27` / `26` / `5` | 显著收敛 |
| 非来源需求自匹配卡数（含 Lua 自排除） | `4,792`（`1,070`） | `4,200`（`547`） | `-592`（自排除 `-523`） |
| 融合效果误标敌方回卡组（全库） | `18` | **`0`** | **清零** |
| 哨兵 `40251688` / `1953925` / `122520` / `84330567` | compound=T / `[neg,prev]` / `[neg]` / `[neg_act]` | **compound=F / `[]` / `[]` / `[neg_act]`** | 全通过 |

`scripts/audit_static_rules.py`（2022-07 时期 DB）：`scripts_total=13,572`、`evaluable=13,572`、`pending_period_db=0`、`card_scope_regs=36,454`（`function=19,375`、`continuous_utility=7,146`）、`unknown_card_regs=0`、`open_worklist_count=0`、`exception_count=0`。

---

## 3. 旧 v3 `130.20` 杂牌堆 vs 参考牌表 `main-01-source-v1` 重评（`v11p`）

证据文件：`N:\YGO-Kito\.cache\construction-colab-20261126\audit-baselines\rescore_old_vs_ref_20261126.json`

| 牌表 | 修复前分数 | 终版修复后分数 | 相对参考比值 | 80% S5 门槛 | Side 原始分 | 死位情况 |
| --- | ---: | ---: | ---: | --- | --- | --- |
| `old_v3_130_deck.json`（旧 Colab v3 杂牌堆） | `130.203192` | **`99.311199`**（`-30.892`） | **`0.779824`**（`-28.04`） | **FAIL**（< 0.80） | `+10.5 -> -10.2`（`9/15` 罚扣） | `extra:3134857` 判死（`all_uses_missing`） |
| `main-01-source-v1`（2207 珠泪参考） | `127.529086` | **`127.350749`** | `1.000000` | PASS | `22.8 -> 22.8`（`15/15` 合格） | Main `0` 死位 |

---

## 4. 本地 2 轮 WSL CUDA 验证（`local-verify-fixed-2r`）

输出目录：`N:\YGO-Kito\.cache\construction-colab-20261126\local-verify-fixed-2r`  
配置：`2022-07` `0x181`、`v11p`、`assist` D4、`gpu_128`、S5 80% 参考门槛（`101.880599`）、`--verify-restore`、`--export-portable-weights`。

- **训练与门槛结果**：
  - Round 1：`best_score = 126.674052`（`0.994686x` 参考，S5 **PASS**，`dead_slots = 0`，`strict_pairs = 6`，`restore_verified = true` `hashes_match = true`）。
  - Round 2：**`best_score = 137.152932`**（**`1.076970x`** 参考，S5 **PASS**，`dead_slots = 0`，`strict_pairs = 10`，`updates = 3`）。
  - 账本核验：**Main `40/40` contributed（`0` dead, `0` undetermined）**、**Extra `15/15` contributed（`0` dead, `0` undetermined）**、**Side `15/15` qualified（`21.3` raw，`0` penalized）**。
  - 便携权重已导出：`checkpoints/portable_final.pt`。
- **终版生成卡组全表（40 Main / 15 Extra / 15 Side — 现冥珠泪 + 零死位、零杂卡）**：
  - **Main（40 / 17 unique — 珠泪本家 + 珍珠世界 29/40 + 现冥/融合/检索配套 10/40 + 1x 夸示配套）**：
    `2x [572850] 珠泪哀歌族·塞壬人鱼`、`3x [37961969] 珠泪哀歌族·小美人鱼`、`3x [73956664] 珠泪哀歌族·雷诺哈特`、`3x [74078255] 珠泪哀歌族·梅洛人鱼`、`3x [77103950] 壹世坏-珍珠世界`、`3x [74920585] 壹世坏奏响的哀唱`、`3x [6767771] 劈穿壹世坏的弦声`、`3x [1329620] 壹世坏清澈的残响`、`3x [38436986] 壹世坏摩擦的爪音`、`3x [33878367] 壹世坏涡旋的反响`、`2x [25926710] 古尖兵 凯尔柏克`、`2x [79109599] 沼地的魔神王`、`3x [76647978] 超越融合`、`1x [24094653] 融合`、`1x [32807846] 增援`、`1x [73628505] 星球改造`、`1x [17016131] 海造贼-夸示`（`16889337 荒魂` 已彻底清除）。
  - **Extra（15 / 5 unique — 全部真实可召唤）**：
    `3x [92731385] 珠泪哀歌族·水仙女人鱼`、`3x [84330567] 珠泪哀歌族·鲁莎卡人鱼`、`3x [28226490] 珠泪哀歌族·卡雷多哈特`、`3x [11321089] 守护者·奇美拉`、`3x [20248754] 海造贼-静寂之暗夜号`（泛用 4 阶超量，与 `海造贼-夸示` 构成真实小轴）。
  - **Side（15 / 6 unique — 15/15 竞技泛用、零额外、零游标 0 杂卡）**：
    `2x [24224830] 墓穴的指名者`（`+1.6`）、`1x [65681983] 抹杀之指名者`（`+1.6`）、`3x [54693926] 冥王结界波`（`+1.6`）、`3x [40605147] 神之通告`（`+1.3`）、`3x [41420027] 神之宣告`（`+1.3`）、`3x [84749824] 神之警告`（`+1.3`）。

---

## 5. 四套 CI 全量验证结果（终版工作树）

日志目录：`N:\YGO-Kito\.cache\construction-colab-20261126\ci-validation-fixed-20261126`

| CI 套件 | 测试数 | Failures | Errors | Skipped | 耗时 | 结论 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1. `scripts/check_merge_candidate.py`（CPU CI） | `1,689` | `0` | `0` | `0` | `422.80s` | **PASS** |
| 2. v10/v11 评分单测（14 模块含 `test_slot_ledger` / `test_static_rule_mechanisms`） | `99` | `0` | `0` | `0` | `1.05s` | **PASS** |
| 3. `axis_cognition` 全部单测与引擎/回放测试 | `30` | `0` | `0` | `0` | `217.44s` | **PASS** |
| 4. CUDA 集成、识别、正式请求与 Order 06 训练测试 | `30` | `0` | `0` | `0` | `79.32s` | **PASS** |
| **合计（`ALL_4_CI_SUITES_PASSED=1`）** | **`1,848`** | **`0`** | **`0`** | **`0`** | — | **ALL PASSED** |

## 6. 结论

所有 4 轮审计中暴露的静态规则、强制离场代价、评分账本、召唤素材可达性及 D4 候选池筛选/交接漏洞均已按通用机制修复完毕，四套 CI 全绿通过（`1,848/1,848 OK`），真实 2 轮 WSL CUDA 构筑在 2207 珠泪任务上产出了零死位、零杂卡、15/15 竞技 Side、达到 `137.15`（`1.0770x` 参考）的纯正现冥珠泪构筑，并已完成新一轮 Colab T4 v4 正式训练与本地重载终验。

---

## 7. Colab T4 v4 正式训练与本地重载终验（基于 `f560008`）

- **代码提交**：`codex/construction` 提交 `f5600088fea47d2b046e70dc9467fe4050151876`（`f560008`，17 个文件，零禁碰文件修改，未推送远端/未合并 `main`）。
- **运行配置与产物**：纯构筑从零训练（`cb_run=false`、`duel_run=false`、`coordinator_run=false`、`reference_used_in_training_pairs=false`），`2022-07` `0x181` 珠泪正式请求、`v11p`、D4 `assist`（`m1-plan-c-v1.3.2`）、`gpu_128`、8 轮（`max_cycle_iterations=6`）、S5 80% `main-01-source-v1` 门槛（`ref=127.3507`，`threshold=101.8806`）。产物目录：`N:\YGO-Kito\.cache\construction-colab-20261126\outputs\ygo-construction-v4\`。
- **训练指标（总耗时 `2803.03s`，全部 8/8 轮 `dead_slots=0` 且 S5 `PASSED`）**：
  - 轮次轨迹：R1 `126.6741`（99.47%）→ R2/R3 `137.1529`（107.70%）→ R4 `137.4023`（107.89%）→ R5 `138.4637`（108.73%）→ **R6 `141.4276`（`111.05%`，峰值且 `best_deck == best_admitted`）** → R7 `126.5788`（99.39%）→ R8 `131.4003`（103.18%）；总更新次数 `build_goal=14 / build_optimizer=14`，`round-1` 断点恢复校验 `hashes_match=true`。
  - Pairwise 准确率（71 对严格偏好）：Step 0 `32/71 = 45.07%`（`margin=-0.001349`）→ Final **`58/71 = 81.69%`**（`margin=+0.073136`，**`+36.62 pp`**）。
  - 留出评估（`held_out_eval`）：`model = 126.6741` vs `baseline = 123.2140`（**`score_delta = +3.460053`**，`dead_slots=0`，均通过 S5 门槛）。
- **本地跨机 CUDA 重载与 VM 清理**：
  - 本地 WSL `NVIDIA GeForce RTX 4060 Laptop GPU`（`cuda:0`）重载 `checkpoints/portable_final.pt` 通过（`PORTABLE_RELOAD_VERIFIED=1`），参数 SHA-256 与 `summary.json` 完全一致（`build_goal=7ab769d6...`，`build_optimizer=0d644f38...`），前向输出有限且合法。
  - Colab VM `ygo-construction-v4` 已终止销毁，独立核验 `/home/chaos/.local/bin/colab --auth adc sessions` 确认 **`0` 个活跃会话**。
- **终版 Colab v4 最优卡组全表（`best_deck.json == best_admitted.json`，`141.4276` / `111.05%` ref，Main `40/40` + Extra `15/15` 贡献，Side `15/15` 合格 `21.3`、`0` 死位、`0` 旧版杂卡）**：
  - **Main（40）**：`3x 珠泪哀歌族·小美人鱼`、`3x 珠泪哀歌族·雷诺哈特`、`3x 珠泪哀歌族·梅洛人鱼`、`2x 珠泪哀歌族·塞壬人鱼`、`2x 古尖兵 凯尔柏克`、`1x 沼地的魔神王`、`3x 壹世坏-珍珠世界`、`3x 劈穿壹世坏的弦声`、`3x 壹世坏涡旋的反响`、`3x 超越融合`、`1x 摇撼壹世坏的鼓动`、`1x 融合`、`1x 增援`、`1x 星球改造`、`3x 壹世坏清澈的残响`、`3x 壹世坏摩擦的爪音`、`3x 壹世坏奏响的哀唱`、`1x 海造贼-夸示`（与额外 4 阶超量 `海造贼-静寂之暗夜号` 配套）。
  - **Extra（15）**：`3x 珠泪哀歌族·卡雷多哈特`、`3x 珠泪哀歌族·鲁莎卡人鱼`、`3x 珠泪哀歌族·水仙女人鱼`、`2x 守护者·奇美拉`、`2x 海造贼-静寂之暗夜号`、`1x 深渊的潜伏者`、`1x 蛮力攻击实施员`。
  - **Side（15）**：`3x 神之通告`、`3x 神之宣告`、`3x 神之警告`、`3x 冥王结界波`、`2x 墓穴的指名者`、`1x 抹杀之指名者`。

---

## 8. 阶梯式同名折算加固（`copy_discount`，2026-11-27）

针对 Colab v4 结果中“已学会投入泛用主卡与 Side，但额外卡组仍残留主题 3 满刷分倾向、未能充分让位给系统外泛用/配合额外卡”的反馈，在 `v11p` 下新增纯通用阶梯式同名折算配置 `copy_discount`（版本 `COPY_DISCOUNT_VERSION = "construction-copy-discount-v1"`），零单卡特判、不改变 `legacy`/`v4–v5` 历史回归口径。

### 8.1 实盘边际分校准与选型（2207 珠泪 v4 最优卡组 vs `main-01-source-v1`）

在真实全库特征下对 `v4 best_deck.json` 及其 9 组“将第 3 张主题额外替换为第 1 张泛用/配合额外卡”单槽替换构造做多曲线对照，最终选定 **`OPT-7`**：`Main = [1.0, 0.75, 0.50]`（累计 `1.00 / 1.75 / 2.25`）、`Extra = [1.0, 0.45, 0.05]`（累计 `1.00 / 1.45 / 1.50`）：

- **参考比值压缩**：`v4 best_deck` 从 `141.428 -> 122.691`，`main-01-source-v1`（额外无 3 满卡）从 `127.351 -> 118.655`，相对比值从 `1.1105` 收敛至 `1.0340`。
- **9/9 项第 3 张主题额外 → 第 1 张泛用/配合额外全部为正收益（`WIN+`）**：
  - `3rd 水仙女 -> 1st 泥龙王`：`+0.2938`（旧线 `-2.7782`）
  - `3rd 水仙女 -> 1st 天霆号`：`+1.7252`（旧线 `-1.2415`）
  - `3rd 水仙女 -> 1st 独角兽`：`+2.3580`（旧线 `-0.5785`）
  - `3rd 鲁莎卡 -> 1st 泥龙王`：`+0.4805`（旧线 `-0.1132`）
  - `3rd 鲁莎卡 -> 1st 独角兽`：`+2.5409`（旧线 `+2.0478`）
  - `3rd 卡雷多 -> 1st 神弓`：`+0.4580`（旧线 `-0.9785`）
  - `3rd 卡雷多 -> 1st 凤凰`：`+1.3965`（旧线 `-0.0705`）
  - `3rd 卡雷多 -> 1st I:P`：`+1.9580`（旧线 `+0.5215`）
  - `3rd 卡雷多 -> 1st 表盘`：`+3.2402`（旧线 `+1.7735`）
- **第 2 张核心主题额外保留合理保护**：在保留 `2x 水仙女 + 1x 泥龙王` 基础上继续将第 2 张水仙女替换为第 1 张独角兽为 `-1.5708`，避免过度折算导致核心主题额外跌至 1 张。

### 8.2 本地 2 轮 WSL CUDA 验证与四套完整 CI（`1,854/1,854 OK`）

- **2 轮 WSL `cuda:0`（RTX 4060）实训验证**（目录 `N:\YGO-Kito\.cache\construction-colab-20261126\local-verify-copy-discount-2r`）：
  - 新政策参考分 `118.655173`（80% S5 门槛 `94.924138`、`dead_slots = 0`）。
  - R1 `best_score = 106.973629`（`0.901550x`，PASS，`restore_verified hashes_match=true`）→ R2 **`best_score = 116.876741`**（**`0.985012x`**，PASS，`dead_slots = 0`，Main `40/40`、Extra `15/15`、Side `15/15` 合格）；首两轮受限局部步长仍由初稿 3 满起步，待后续完整 8 轮 Colab 训练进一步验证策略向 1 投入泛用额外收敛。
- **四套全量 CI 复验**（日志 `N:\YGO-Kito\.cache\construction-colab-20261126\ci-validation-copy-discount-20261127`，`ALL_4_CI_SUITES_PASSED=1`）：
  - `scripts/check_merge_candidate.py`（CPU CI）：`1,689 / 1,689 OK`（`418.80s`）
  - v10/v11 + `test_copy_discount.py` 单测（15 模块）：`105 / 105 OK`（`1.320s`）
  - `axis_cognition` 全测：`30 / 30 OK`（`220.924s`）
  - CUDA 集成、识别、正式请求与 Order 06 训练测试：`30 / 30 OK`（`78.147s`）
  - **合计：`1,854 / 1,854 OK`（`0` Failures、`0` Errors、`0` Skipped）**。

### 8.3 Colab T4 v5 正式训练与本地重载终验（基于 `1719c2d`）

- **运行配置与产物**：基于 `codex/construction` `1719c2d` 从零启动 8 轮独立纯构筑训练（`ygo-construction-v5`，Tesla T4，`cb_run=false`、`duel_run=false`、`coordinator_run=false`、`reference_used_in_training_pairs=false`），`2022-07` `0x181` 珠泪正式请求、`v11p` + `copy_discount`、D4 `assist`（`m1-plan-c-v1.3.2`）、`gpu_128`、S5 80% `main-01-source-v1` 门槛（`ref=118.6552`，`threshold=94.9241`）。产物目录：`N:\YGO-Kito\.cache\construction-colab-20261126\outputs\ygo-construction-v5\`。
- **训练指标（总耗时 `2693.42s`，全部 8/8 轮 `dead_slots=0` 且 S5 `PASSED`）**：
  - 轮次轨迹：R1 `106.9736`（`90.16%`）→ R2 `116.8767`（`98.50%`）→ R3 `118.1352`（`99.56%`）→ R4 `118.7739`（`100.10%`）→ R5 `119.7311`（`100.91%`）→ **R6 `123.1535`（`103.79%`，峰值且 `best_deck == best_admitted`）** → R7 `106.3518`（`89.63%`）→ R8 `108.4316`（`91.38%`）；总更新次数 `build_goal=14 / build_optimizer=14`，`round-1` 断点恢复校验 `hashes_match=true`。
  - Pairwise 准确率（71 对严格偏好）：Step 0 `29/71 = 40.85%`（`margin=-0.001344`）→ Final **`61/71 = 85.92%`**（`margin=+0.040241`，**`+45.07 pp`**，高于 v4 的 `81.69%`）。
  - 留出评估（`held_out_eval`）：`model = 106.9736` vs `baseline = 103.5896`（**`score_delta = +3.383992`**，`dead_slots=0`，均通过 S5 门槛）。
- **本地跨机 CUDA 重载与 VM 清理**：
  - 本地 WSL `NVIDIA GeForce RTX 4060 Laptop GPU`（`cuda:0`）重载 `checkpoints/portable_final.pt` 通过（`PORTABLE_RELOAD_VERIFIED=1`），参数 SHA-256 与 `summary.json` 完全一致（`build_goal=b9b3631b...`，`build_optimizer=9a13b325...`），前向输出有限且合法。
  - Colab VM `ygo-construction-v5` 已终止销毁，独立核验 `/home/chaos/.local/bin/colab --auth adc sessions` 确认 **`0` 个活跃会话**。
- **v5 最优卡组全表与 v4 → v5 额外收敛对比（`best_deck == best_admitted`，`123.1535` / `103.79%` ref，`0` 死位）**：
  - **Main（40 / 19 unique）**：`3x 珠泪哀歌族·小美人鱼`、`3x 珠泪哀歌族·雷诺哈特`、`3x 珠泪哀歌族·梅洛人鱼`、`1x 珠泪哀歌族·塞壬人鱼`、`2x 古尖兵 凯尔柏克`、`1x 沼地的魔神王`、`3x 壹世坏-珍珠世界`、`3x 劈穿壹世坏的弦声`、`3x 壹世坏涡旋的反响`、`3x 超越融合`、`1x 摇撼壹世坏的鼓动`、`1x 融合`、`1x 大融合`、`1x 增援`、`1x 星球改造`、`3x 壹世坏清澈的残响`、`3x 壹世坏摩擦的爪音`、`3x 壹世坏奏响的哀唱`、`1x 海造贼-夸示`。
  - **Extra（15 / 8 unique — 明显破除主题额外 3 满刷分并引入系统外泛用/配合单挂）**：`2x 珠泪哀歌族·水仙女人鱼`（v4 `3 -> 2`）、`2x 珠泪哀歌族·鲁莎卡人鱼`（v4 `3 -> 2`）、`3x 珠泪哀歌族·卡雷多哈特`、`2x 守护者·奇美拉`、`3x 海造贼-静寂之暗夜号`、**`1x I：P百变莱娜`**（新增泛用 Link-2）、**`1x 凶饿毒融合龙`**（新增暗属性泛用融合解场）、`1x 深渊的潜伏者`（R4 墓地封锁）；受限于 6 轮局部步长尚余个别 3 满，整体已显著向多样泛用工具箱收敛且虚高比值由 `111.05%` 降至 `103.79%`。
  - **Side（15 / 6 unique — 15/15 合格）**：`3x 神之通告`、`3x 神之宣告`、`3x 神之警告`、`3x 冥王结界波`、`2x 墓穴的指名者`、`1x 抹杀之指名者`。

### 8.4 训练快照之后的静态复核与交付

11 月 27 日晚，修正额外路线和二阶段融合手续后，按同一 v5 牌表重新运行专项静态对照。原牌表为 114.3462 分，额外有 4 张无贡献副本。参考为 124.1442 分。替换 3 张额外的诊断对照为 130.2604 分，额外无贡献副本为 0。第 8.3 节的结果属于训练时提交 `1719c2d`。两份牌表各有独立身份。下游按现行构筑生产入口重新取得规范 S5 回执，候选版本、任务、牌表和权重随回执交付。[复核原始输出](C:/Users/27499/.gemini/antigravity/brain/8e3d5161-9cb2-4278-83bb-84fcfd4f7789/.system_generated/steps/4725/output.txt)
