# 统筹调度与四模型工程接口

现行职责与运行边界见[统筹设计](../current/design.md#7-统筹模型)和[模型接口](../current/design.md#8-模型评价与服务接口)。历史 CPU 原型的范围、统计参数和实验结果见[M3c 报告](../reports/2026-10-23-coordinator-m3c.md)及[四角色 LoRA 工程验证](lora-and-cloud-handoff.md)。

## Gemini 2207 发布交接

2207 珠泪使用 [v5 双模型与 M1 发布清单](../../configs/gemini-2207-release.json)。基线为 Gemini 的构筑提交 `93569c5`，v5 权重来自 `1719c2d`，含目标模型和优化模型。认知使用 M1 Plan C v1.3.2，构筑调用 D4 筛卡，决斗调用席位可见信息的影子分析。资源路径相对外层 YGO-Kito 根目录。三个开发工作树读取同一批工件。宿主检验参数摘要、词表、时期资源、认知权重、校准和效果库。

1. 在锁定的 GPU 环境，从开发仓库运行以下命令，生成供下游消费的 S5 回执。输出目录应事先建立。原任务摘要前缀为 `e873e78e`，原牌表为 `13fdfc11`。训练时得分 123.1535，修正召唤路线后原牌表为 114.3462，独立参考为 124.1442，准入线为参考的 80%。三张替换牌的对照见[构筑报告](../reports/2026-11-26-full-pool-audit-and-d4-fix.md)。
2. 通过 `coordinator-call` 的 `goal.submit` 提交 `route_check`。其 `subject` 取回执中 Gate 的 `task_sha256`、`deck_sha256` 和对整个回执调用 `ygo_kito.build_contracts.digest` 得到的 `input_sha256`。预算指定 `route_checks: 1`。[实际请求样例](../../../.cache/model-integration-20261129/route-goal.json)
3. 用 `coordinator-work-run` 执行该目标。宿主核验同一牌表的 CB 备选，再下发选中的原生主干。决斗检验任务、牌表、候选版本、原生证明和可执行计划。`waiting_evidence` 保留当次搜索结果，后续派工等待有效路线。
4. `handoff.submit` 使用原回执的 `task`、`deck`、`build_models` 和完成路线核查的 `duel_execution_id`。然后按现有接口登记预测和安排对局。`duel-play-handoff` 从同一台账读回已核实的 CB，消费已派发的 BO1，按预测中冻结的策略、对手、席位和种子执行，回写实际结果。需要显式提供冻结决斗检查点、其绑定文件与对手牌表，检查点的 `period` 必须匹配当前时期。
5. 宿主运行 `coordinator-call` 的需求解释／复盘，以及 `coordinator-work-run --construction-config` 或 `agent-serve --construction-config` 的 v5 构筑任务时，构筑会话使用 [v5 宿主配置](../../configs/gemini-2207-construction-host.json)，请求传入原始文本和正式任务。宿主从 Gemini 的生产入口取得逻辑词表、主题范围、绑定证据、质量策略与独立参考。传入 `--model-release configs/gemini-2207-release.json`、`--root` 及需要时的 `--artifact-root`。旧隔离构筑会话的任务摘要前缀为 `ccea5208`，其第 102 号检查点仅能恢复原会话。

以下命令从已签发且摘要匹配的一对回执和请求复跑。在锁定运行环境中另建台账。如需重新签发 S5，用 `python -m ygo_kito construction-handoff --root "$native"` 输出到新路径，再按步骤 2 生成对应请求。

```bash
base=/mnt/n/YGO-Kito
repo="$base/_publish_20261030"
inputs="$base/.cache/model-integration-20261129"
out=$(mktemp -d "$base/.cache/2207-cb-recheck-XXXXXX")
native=/home/chaos/.local/share/ygo-kito/native
cd "$repo"
export PYTHONPATH="$repo/src:$repo/axis_cognition/src:$repo:${PYTHONPATH:-}"
mkdir -p "$out/tmp" "$out/xdg"
export TMPDIR="$out/tmp" XDG_CACHE_HOME="$out/xdg"
python -m ygo_kito coordinator-call "$inputs/route-goal.json" --root "$native" \
  --ledger "$out/ledger.sqlite3" --role coordinator --create
python -m ygo_kito coordinator-work-run --root "$native" --ledger "$out/ledger.sqlite3" \
  --execution-id v5-resource-score-recheck --run-basic-cb "$inputs/handoff.json" --cb-seconds 55 \
  > "$out/route-result.json"
```

2026-11-29 实测，原候选按当前评分器重新签发为交接版本 1。M1 用 Plan C 神经评分器分析同一牌表。基础 CB 根据公开召唤、送墓与实体所在区域绑定通用诱发确认，再核对实际连锁身份。直接双卡素材提案须先找到能同时保留两只上场怪兽的顺序。

早期八项复核中，冻结 v5 原牌表的单雷诺水仙女路线取得完整原生回执并通过独立重放，另四个融合目标在给定预算内未完成，两项超量和一项连接的原双卡起手未通过提案检查。[八项复核](../../../.cache/v5-basic-cb-fix-20261129/verification.md)

由「融合素材回卡组」生成的提案同时允许素材返回主卡组和额外卡组。构筑结算、决斗核查和重放按同一判据核对融合原因和跨区移动，显式任务采用其声明的目的地。冻结 v5 重新生成的水仙女人鱼和鲁莎卡目标均取得完整原生回执并通过独立重放。鲁莎卡使用定向分支，水仙女人鱼回额外卡组、塞壬回主卡组。[融合回执复验](../../../.cache/fusion-receipt-20261129/verification.md)

### 2207 基础 CB 实测

2026-11-29，统筹树 `498bc8e` 用冻结 v5 原牌表 `13fdfc11…` 及其 S5 交接版本 1 试跑。初始手牌只有雷诺哈特。固定直出鲁莎卡完整核验，盲堆核对梅洛 C2 堆 3、水仙 C1 堆 5 及随机前的 39 张实牌库存。两条路线均通过原生核验。盲堆复用 8,192 个己方样本，以可同时兑现的资源取均值。试行权重和同分判据见[基础 CB 设计](../current/design.md#起手系数损失与额外链奖励)。

| 资源分 | 首个已核验窗口 | 计入覆盖内接续 |
| --- | ---: | ---: |
| 直出鲁莎卡 | 1.000 | 1.000 |
| 水仙盲堆 | 1.577 | 1.736 |

`route_selection` 记录按资源分选线。盲堆进入 `routes` 并交给决斗，直出进入 `alternate_routes`。各终端的实现频率、样本数和资源分在 `random_endpoint_estimates`。统筹返回 `completed`，决斗回报 `ready` 并接收一条分段。宿主记录耗时约 20.81 秒。本次证据到赛前选线和分段交付，实战选牌、跨牌表评分和训练收益分别验收。[正式回执](../../../.cache/basic-cb-live-20261129/v5-resource-score.json)

历史三副牌的终端概率见[离线对照](../../../.cache/basic-cb-scoring-experiment-20261129/results.md)。离线复核使用现行 `basic_cb_endpoints.sample_endpoints`。正式评分接线目前覆盖 2207 单雷诺分岔。

每次重新签发的回执都应使用其实际摘要生成请求。决斗复核命令与独立推理文件格式见[决斗运行文档](duel-decision-runtime.md#发布版构筑与认知)。

## 控制与模型分工

`Coordinator` 管理托付、冻结预测、任务租用、结果事务、谱系预警和路由。`CoordinatorNetwork` 提供现行预测、动作类别和预算建议。`CoordinatorTaskRanker` 使用同一网络分别给具体动作及额度组合评分。宿主使用当前范围和预算执行派工。

早期 M3c 原型使用 8 条合成规则模仿与概率锚点记录完成两次 AdamW 更新。相应记录标记 `real_win_rate_supervision=false` 和 `calibration=pending`。课程候选排序的证据来源及对照验收另见[顺位 17](../plans/2026-11-12-comprehensive-optimization-plan.md#task-17)。

预算耗尽时停止并保留待重构状态。规则按目标有效性、重构义务、系统及操作异常、优化预警和预测登记状态决定可安排工作。冻结窗口验证和课程训练按各自准入条件执行。

## 课程逐候选派工

`CourseForecast.decide` 在当前构筑任务和冻结评估窗口中应用课程准入、待重评／重构及监测义务。可排序的动作按 1、额度中点和上限给出方案。两种旧路由共用普通构筑执行器时合为一种候选，强制重构仍由宿主处理。额度按构筑周期、训练尝试或评估尝试计量，评估额度受冻结窗口剩余场次约束。决策在 SQLite 事务内保存范围、候选、分数和采用方案。探读模型输入用 `route.context`。

可信评估宿主可调用 `CoordinatorTaskRanker.fit(dataset, steps=..., device=...)`。数据集包含 `schema_version=1`、证据 `source` 和 `pairs`。每对包含派工时的 `context` 与 `scope_features`、`preferred` 与 `other` 方案，以及同一比较的 `evidence`。方案字段为 `route`、`units` 和 `unit`。证据字段包括 `comparison_id`、`preferred_result_id`、`other_result_id`、`budget_seconds`、`preferred_seconds` 和 `other_seconds`。宿主根据已复核的比较提供优先关系。

将 `ranker.state()` 保存为课程目标目录下的 `coordinator-task-ranker.weights` 后，宿主在启动时校验特征版本、证据来源和权重身份。无该权重时沿用课程现有控制模型，候选分数留空。排序用公开语义和统计特征，任务及版本身份用于台账关联。

课程退出该周期时写入 `cycle_receipt`，记录对应派工序号、执行单位和实测秒数，并保存从派工开始至执行开始的等待秒数。评估工作校验派工序号、冻结窗口和剩余额度，回执关联实际结果 ID。相同的执行回执可重送，冲突拒绝。恢复时按原范围收取已提交的结果。未被领取的同一任务可重新绑定派工，已领取的结果归属以启动时的记录为准。中断周期缺失的用时保留未知。

可信宿主使用 `ranking.dataset` 提交 `comparisons`。每项提供 `comparison_id`、`preferred_seq`、`other_seq`、`budget_seconds` 和审阅证据 `evidence_sha256`。台账校验任务、冻结牌表及评估范围、事前特征和双方完整执行回执，再导出 `CoordinatorTaskRanker.fit` 可读的成对样本。

宿主命令 `coordinator-rank-evaluate INPUT --ledger PATH --feedback-policy PATH` 接受 `training`、`holdout`、`fixed_order` 和 `steps`。前两项采用上述比较清单格式。留出项补交 `resolved_problems`，按 `preferred`、`other` 提供审阅证据中的问题解决数。等待秒数取两侧实际周期回执。训练和留出按硬目标分组，换牌后的同一个硬目标不得跨组。固定调度按事先声明的路由顺序及最小单位决定；两种调度均在同一对已实测方案中选择。输出正确选择比例、每小时解决问题数、平均等待时间及逐对选择。运行报告使用临时拟合权重，课程权重仍由宿主显式绑定。

## 工作目标与任务执行

`goal.submit` 接受 `goal_id`、从 1 开始的 `revision`、`request`、`success_condition`、`priority`、`budget` 和 `tasks`。可保存 `constraints`、`preferences`、`questions` 及 `answers`。目标有待答事项时停在当前版本，提交明确答复后的新版本可继续。任务提供 `task_id`、`kind`、`subject` 和依赖 `after`。执行范围由结构化 `subject` 及其绑定的已有工件确定，目标文字用于审阅。依赖引用同版本中更早声明的任务。

| 任务种类 | `subject` | 预算单位与结果 |
| --- | --- | --- |
| `construction_interpret` | `text` | `request_interpretations` 计一次需求解释，返回现有解释器的结构化结果 |
| `evaluate_duel` | `forecast_id`、`seed`、`purpose` | `evaluation_attempts` 按实际冻结评估尝试计量，沿用 `job.claim` 与 `results.append`，相同窗口的已有种子结果可引用 |
| `replay_review` | `result_id` 或依赖 `from_task`，可选 `game_number`。也可传索引 `artifact_id`，可选 `decision_id` | `replay_reviews` 按复盘任务计量，返回小局结果引用或指定席位决策的复盘 |
| `construction_build` | `request`、完整 `task`、`required_tags`，可选 `base`、`scopes` | `construction_sessions`，返回完整构筑会话的候选、Gate 与状态 |
| `route_check` | `task_sha256`、`deck_sha256`、`input_sha256` | `route_checks`，绑定保留牌序的完整牌表与送检工件，返回现有基础 CB 核查结论 |
| `fixed_deck_training` | `candidate_id`、`forecast_id`、`course_id` | `training_matches`，一次授权课程 BO1，返回样本与更新后的决斗权重，进入 `trained_waiting_comparison` |

`work.dispatch` 使用稳定的 `execution_id`，可用 `kinds` 限定本次执行能力。同级可运行目标轮转，评估租用期间可以执行独立复盘和需求解释。`goal.read` 默认查最新版本，可指定旧版本。迟到结果更新原执行，正式赛果仍按原冻结窗口登记。复盘任务可通过 `result.read` 读取有回执的小局，使用 `--work-data-index` 的宿主也可从已存在的 DataIndex 只读复盘指定工件。

`coordinator-call` 和 `coordinator-work-run` 的 `--work-ranker PATH` 加载同证据来源的工作目标排序权重。程序选出有执行机会的目标后，在其当前可执行任务之间评分。特征包括任务种类、目标进度、预算占比及复盘是否定位具体决策。申报顺序用于无权重的宿主及分数并列。派工记录保存冻结输入、任务选项、分数、所选任务和权重摘要。新记录带提交与结束时点，可按依赖就绪时间计算等待。旧记录缺时点时等待保持未知。

工作目标监督用 `ranking.dataset` 的 `scope="work"` 和一组 `comparisons`。每组提供 `comparison_id`、`preferred_execution_id`、`other_execution_id`、`budget_seconds`、`evidence_sha256` 和两侧的 `resolved_problems`。只有同一冻结目标、相同可行任务及共同预算下的已执行回执可比较。`coordinator-rank-evaluate` 接受同一 `scope`，工作目标的 `fixed_order` 为空列表，固定调度使用目标内申报顺序。可用 `--weights-output PATH` 导出新版本供宿主加载。

构筑宿主运行 `coordinator-work-run --ledger PATH --execution-id ID --construction-config PATH --state-root PATH`。它复用构筑服务现有会话。同一执行 ID 返回该会话结果。宿主中断且会话可继续时，以相同参数加 `--resume-construction` 恢复检查点。在线模式的额度在同一会话内累计。可另用 `--work-seconds SECONDS` 限定本次宿主等待的执行窗口。到期请求暂停当前尝试，待已有检查点写入后返回；后续仍使用原执行 ID 和会话。宿主可用 `reference_id` 指定已登记的参考牌表，按现有 Gate 独立评价，检查点绑定参考文件摘要。静态 Gate 通过后可将候选和 Gate 作为后续路线核查输入。

路线宿主使用同一命令的 `--route-evidence PATH`，读取已有 `task`、`deck`、`inference`，按锁定资源复核。正式授权适用于另一个宿主选项 `--run-basic-cb PATH`，输入 `task`、`deck`、`construction_gate` 和 `seconds`。核查文件的规范 JSON 摘要和牌表原始顺序须等于任务登记。历史时期通过 `--period-config` 指定 `period_id`、`environment` 及可选 `adapter_revision`，用 `--resource-workspace` 解析时期配置中的资源引用。

训练工作由已准入且具备预算的 BO1 课程认领，仍需满足监测义务、复核要求、监督器、暂停和检查点条件。实际小局回执与权重摘要都匹配才登记训练完成。前后冻结窗口 ID 随训练回执保存。为两个窗口分别提交和派出 `evaluate_duel`，使用相同的 `seed` 作为课程验证场景的索引。正式课程依其准入条件执行冻结对照，台账逐项保存终局和场景摘要。宿主调用 `work.training.compare`，提交 `execution_id` 和含 `before_result_id`、`after_result_id` 的 `pairs`，使用同牌、同对手、同席位和同场景的结果关闭该阶段。胜负和复盘引用可用于后续审阅。

## 逐局复盘与用卡反馈

正常小局回执可保存席位复盘，包含实际动作、合法备选及可对齐的原生结算证据。正式赛果照常登记。`coordinator-replay-compare` 可比较来自同一冻结初态和策略的两项索引工件与原生录像，校验索引中的录像摘要，并匹配两次执行首先采用不同合法动作的同一窗口。通过 `--compromise-task` 提供替代终点的任务定义，通过 `--budget-stop` 保留进一步核查受限的原因。原终点的可达性、已实证的替代终点与当前建议分别输出。

课程达到既有构筑优化触发条件时，汇总该阶段同任务与同牌表版本的用卡数据。当前工程阈值要求一张卡至少列入 20 局、至少有 5 局确认过用途或合法使用机会、使用率至多 5%。通过 `usage.role.register` 登记该牌表中已审阅的职责，参数包括 `review_id`、`candidate_id`、`card_id`、`disposition`、`function` 及 `evidence_sha256`。已核实对策用途、操作问题、卡位问题分别采用 `rare_counter`、`policy_review`、`optimizer_review`。任务必需卡受保护。操作问题用实际机会的工件和窗口生成回放任务，卡位问题通过已有 `optimization_feedback` 进入构筑。缺少用途证据时保留观察。

## 固定角色与结构化协议

命令 `coordinator-call INPUT --ledger PATH --role ROLE`接收严格JSON：

```json
{"schema_version":1,"id":"inspect","method":"forecast.read","params":{"forecast_id":"group-forecast"}}
```

| 宿主固定角色 | 可调用方法 |
| --- | --- |
| monitor | status、history、candidate.read、forecast.read、job.read、result.read、route.context、goal.read、usage.roles |
| build_goal / build_optimizer | 上述只读方法，以及handoff.submit、forecast.register |
| coordinator | 上述只读方法，以及 handoff.submit、forecast.register、job.schedule、route、rebuild.resolve、goal.submit、work.dispatch、work.training.compare、usage.role.register、ranking.dataset |
| duel_worker | job.read、job.claim、results.append |

角色与证据source由可信宿主设置，请求不能修改。默认不初始化缺失台账，monitor不能创建；首次创建须显式`--create`。台账绑定`real_engine`或`synthetic_contract_test`与固定反馈配置，二者不可混写。拒绝符号链接、其他SQLite应用、未知字段、跨版本/跨任务结果及角色越权。数据库事务保护整批结果；同结果完全一致时幂等，冲突拒绝并回滚。

托付字段包括candidate_id、parent_candidate_id、完整BuildTask、main/extra/side及两构筑模型SHA。真实托付再次执行卡表检查和核心条件目标验证；不是相信提交方的成功标志。任务及硬目标、环境/规则、卡表摘要保留在台账；同目标新候选须连回父谱系，不能换ID重置旧反馈。

预测须在该范围的任务分配前登记，绑定构筑、预测模型、冻结决斗策略/LoRA、对手牌表与驱动及权重、先后手分布、core/scripts/cards/协议/卡池/禁表和BO1/BO3单位。同卡表/范围不能用新ID或下调预测重开计数。新环境/驱动作为新层保存，旧结果和根谱系预警仍保留。

`job.schedule` 只允许一项待领取或已租用的评估工作。`job.claim` 独占租用。任务绑定范围、席位、对手及宿主种子，策略按对应席位接收观察。执行器重新核对策略、对手牌表和驱动、席位与支持范围。下文 `model-group-cpu` 工程命令使用 BO1 和空额外卡组。[LoRA 组命令](lora-and-cloud-handoff.md)通过宿主配置绑定适配器及版本。

## 工程百场／千场策略

`configs/coordinator-feedback-engineering.json`是工程配置：检查点25/50/75/100/125/250/500/750/1000，最小25场，差值0.10，族错误预算0.05，平局分0。**这些不是已批准的正式验收参数**；Q-04/E-01仍待冻结，当前配置强制标pending。不是仅在100/1000整点检查。

每条预测序号k分配alpha_k=alpha/[k(k+1)]；该预测有m个预设检查点。在场数n检查时，对[0,1]分数均值采用上界：

```text
upper = min(1, mean + sqrt(log(m / alpha_k) / (2*n)))
low   = upper < frozen_prediction - margin
```

在**冻结范围内各局分数独立、共同期望稳定、有界**的假设下，单侧Hoeffding界与有限比较的并集界给出每预测各次检查总错误上界alpha_k；再对k求和不超过alpha。自适应训练、相关对局、变化对手或未登记检查不能直接继承此结论。当前只实现条件性工程判定，没有实证校准误报/功效或证明真实样本满足独立性。原始来源：[Hoeffding 1963原论文公开副本](https://www.csee.umbc.edu/~lomonaco/f08/643/hwk643/Hoeffding.pdf)、[NIST有限比较与Bonferroni说明](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)。

该工程策略在百场内观察到 `low` 时登记重评，在百场以上、千场以内的预设检查点观察到 `low` 时登记强制重构。强制状态下，宿主要求保留硬目标、改变牌表并关联父版本，才允许新候选进入 `rebuild_validation`。`rebuild.resolve` 校验相应冻结范围的重验并保存裁决，历史告警继续可查。课程采用其[现行 20／50 冻结窗口](../current/design.md#预测与条件反馈)。

报告中的25/125是完整工程配置对合成极低成绩样例计算出的首次触发位置，不是缩小100/1000，也不是正式固定阈值；检查点配置仍标pending，用户百场内提示/千场内强制的设计保持。正式训练计划不自动将工程默认值视为已冻结统计方案，见[澄清与交接](lora-and-cloud-handoff.md)。

win/loss/draw/timeout/crash/invalid_action全部进入总体分母，分类保留；失败不能删除。默认draw_score=0时预测目标为win_rate；非零平局分必须明确预测expected_match_score，不能将期望积分写成胜率。单局损失保留diagnosis=unknown，不自动归罪构筑。统计契约可接BO3单位，实际BO3/换备执行和正式评价仍缺。

## 实际CPU流程与恢复

```bash
.venv/bin/python -m ygo_kito model-group-cpu \
  --root .cache --state-root .cache/model-group \
  --run-id UNIQUE-RUN-ID \
  --task configs/build-engineering-v1.json \
  --feedback-policy configs/coordinator-feedback-engineering.json
```

该有界命令重新建立独立工程run：真实生成构筑监督并对目标/优化各更新两次；执行四步条件目标交替并托付已验证最佳候选；真实核心采样一局，决斗模型更新一次后冻结；学习统筹更新两次；登记未校准预测；分配并完成一局真实验证，回收结果并按预算停止。验证数据不进入当次PPO更新。共7次规范optimizer.step；恢复分支重跑验证不重复计入规范样本。

在任务pending且未claim时保存单个组checkpoint：四模型、全部优化器/调度器、各自RNG/批次游标、Python/Torch全局RNG、任务与监督/资源/代码绑定、SQLite快照字节和状态摘要。默认schema1；M3d显式LoRA组使用schema2，另含四角色适配器训练状态并要求预期兼容清单，缺失拒绝。恢复使用weights_only=True，目标目录必须不存在，重新验证所有绑定，实际再跑同一待验证对局；比较规范化轨迹/结果、四权重/适配版本和台账状态，不比较墙钟或推理时延。已租用的不确定任务不保存成可盲重试快照；没有半局原生状态恢复。M3a/M3b另有更新后续跑对照。

独立工程run用于重现证据，**不能当作生产台账替换入口**。未来可信训练宿主须固定持久台账与数据卷、恢复原谱系并审计备份；不能删除DB、另开smoke run或回退历史来消除预警。当前不是跨主机强防篡改日志服务，文件系统管理员仍能改文件，角色检查不是OS权限隔离。

本批已保存run可只读查询：

```bash
.venv/bin/python -m ygo_kito coordinator-call \
  .cache/m3c-group-proof/read-forecast.json \
  --ledger .cache/m3c-group-proof/runs/m3c-group-20261023-v1/coordinator.sqlite3 \
  --role monitor
.venv/bin/python -m ygo_kito agent-call \
  .cache/m3c-group-proof/read-group-checkpoint.json \
  --state-root .cache/m3c-group-proof --role monitor
```

监控不加载神经网络/原生对局，不调用LLM。外部对手仍只允许[单席位动作接口](external-agent-interface.md)，不能拿统筹台账、双方牌表、种子或审计记录作为策略输入。统筹/构筑上下文有本方牌表及任务信息，不能直接透传给对手。

`training.control` 默认关闭。宿主可选择[四模型／LoRA 工程后端](four-model-runner.md)，按阶段保存、暂停及恢复，并登记冻结评估和回收反馈。单次托付验证可使用本页 `model-group-cpu`。对应实验结果见[四模型工程报告](../reports/2026-10-23-four-model-runner.md)。
