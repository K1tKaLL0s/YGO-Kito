# 独立测试覆盖运行记录（轴标签口径已失效）

> **2026-11-14 更正：本报告的轴标签有效性与“18项全部补齐”结论已撤回。** 单卡最小功能单元不能因其局部服务完整就自动当轴；本次代码却对所有含functions的审查项附加axis真值，另有成金哥布林small_axis正例依据不足。四个单卡未被轴头回答，不能据此证明原设计存在路由缺陷。以下数值仅为错误审查口径的原始运行输出，不得用于原轴定义的能力验收。全部多卡边界及有效覆盖正重新审查，见新002工件；原始输出保存在001/pre-domain-invalidation，失效标记为001/validity.json。原训练保护、未重训以及代码执行完成的事实不受此更正影响。

2026-11-14。实际修改位于 `N:\YGO-Kito\_publish_20261030`，新资料及结果位于 `N:\YGO-Kito\data\axis_generic\v3\independent-coverage-20261114-001`。原训练、原测试和原收尾结果均保留；未重训、改权重、重新选模/校准、激活、提交或推送。

## 结论

原执行确已完成32条/5来源组推理，数值计算为raw/calibrated 38.760832%、applied 38.098020%。但其“完整类别覆盖”含未经证明有轴资格的真值，故不构成原设计下的有效全覆盖测试；上述百分比只保留作错误口径诊断，不作为有效综合成绩。仅在内存撤掉四个单卡轴标签及成金规模标签便出现6处类别缺口。不得将四例未回答直接归咎于模型或轴路由。

## 原缺口为何存在

原34条/7组 test 的源记录与准备后计数一致，不是转换丢标签。旧生成器只给 legacy:pairs 正例、function_role 正例（resource/bridge连正例也没有）、axis_position的main/support以及axis_origin的intrinsic/mixed。readiness_v3 的完整类别门槛适用于训练、选模、校准；test只要求18任务有标签。因此原 ready=true 不代表独立测试的每个坐标/类别齐全。state_readiness 另属规则项，旧完整19词汇诊断把它与18学习头放在同一个宏分里，也会使该诊断为空。原始结果未被改写。

## 新证据与防泄漏

使用以下完整公开社区牌表，逐卡映射到原固定 CDB 与 effect dictionary，无未映射卡。页面题名/公开配置是来源证据，不等于作者策略、赛事认证或实际对局结果：

| 来源 | Main/Extra/Side | 原始页面 |
| --- | --- | --- |
| 10 · Solid rocks brother | 41/15/15 | [NEURON配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=26dc94c08f54b7e3d647b843a33c4374&dno=5&request_locale=ja) |
| 32 · Lightsworn YCS Prague | 60/15/15 | [NEURON配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=d4ea6f608f1836959743d727806b3067&dno=13&request_locale=ja) |
| 34 · Sky Striker | 40/15/15 | [NEURON配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=7aaee57c176caacca85d651a24300f38&dno=1&request_locale=ja) |
| 38 · 機械王 | 47/6/0 | [NEURON配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=d739b933f749255ff7d7a169ec00e1c1&dno=21&request_locale=ja) |
| 84 · 粛声 | 40/15/15 | [NEURON配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=ef9a0f19767b073e2ea4135914a1d00f&dno=15&request_locale=ja) |

- 20个逐卡文审查问题，加12条同来源数量对照，形成32条；全部归原5个来源组，不能把数量变体当32个独立来源。
- 逐格依据保存在 `review-specs.json`、`coverage-review.json`。独立盲审未看模型预测/分数；18格依赖未编码效果分支排他的负标签被撤为unknown，未改成1或填0。共享通常召唤配额真实写入输入，Normal-entry竞争仅限定于该配额服务，不声称必须执行两次动作或全局卡组不兼容。
- 所有11个最终不同Main/Extra配置（含数量变体）按完整别名链规范化，与6726个已消费配置及103722个历史replay配置作原生近重复检查。Main和Extra同时各不超过2次变动的旧配置会被拒绝；本次全部通过。新来源不进入训练、选模或校准。
- 原生prepare得到 test=32/5组，其余分区均0；合并、迁移与known标签撤回均0。`frozen.json` 在首次预测前绑定记录、审查证据、独立性证明与协议。冻结后记录和标签未变。
- 本数据是针对覆盖缺口挑选的助手审查弱情境证据，不是随机自然分布、人类金标或引擎实测。部分罕见类别仅1个来源组，覆盖完整不代表样本充分。此次已消费，后续不能把同一来源改名当新独立测试。

## 覆盖的具体变化

新18任务均覆盖所有固定二元坐标的0/1与分类任务的全部类别；未标格仍unknown。以下是原缺口对应的新真值计数（不是模型答对数）：

| 坐标 | 新负例/正例 | 对应来源组负/正 |
| --- | --- | --- |
| legacy:pairs:value | 1/3 | 1/2 |
| function_role:starter | 10/4 | 4/3 |
| function_role:extender | 10/2 | 3/1 |
| function_role:terminal | 7/7 | 3/4 |
| function_role:recovery | 8/4 | 4/3 |
| function_role:interaction | 6/7 | 2/4 |
| function_role:resource | 2/12 | 2/4 |
| function_role:bridge | 7/8 | 4/4 |

- `axis_position`：main=3，secondary=2，support=11。

- `axis_origin`：external=6，intrinsic=6，mixed=4。

`coverage.json` 列出全部75坐标的类别、数量及来源组。开发过程中发现新报告的来源组计数键形状错误，已修正并加入同来源变体不膨胀测试；初版与修正记录保留在 `coverage-source-groups-initial-bug.json`、`coverage-source-groups-correction.json`。该修正未改变任何真值、类别数量、冻结记录或主指标。

## 真实评估调用与口径

实际入口为 `training.axis_generic.independent_coverage_v1` 的 `--prepare` / `--evaluate`，接入原prepare、自然候选预测及workflow评估，没有训练动作。命令与配置说明见[一键训练/外部评估文档](../development/axis-generic-automatic-training.md#已有模型的全覆盖独立测试仅推理)。

- 使用原第18轮/540步 `checkpoint-e0018-b0000000-s000000540-f0.pt`。原best规则、原校准和模型保持；seed=261114、deterministic=true，不根据本次测试调阈值、挑checkpoint或补标签。
- 原training dataset_id与新evaluation_cohort_id分别绑定；实际records_id校验新记录，未伪装成原训练数据。
- 新 `ASSESSMENT_PROTOCOL.learned18.v3.json` 固定18学习任务为 `primary_macro`，来源均衡并逐坐标宏平均。四个轴头即使没有答案也留在分母，按失败计分。`complete=true`表示真值类别完整，不表示模型每题均回答或答对。
- 19词汇旧tasks/macro保留且标记diagnostic_only，不可拿covered-only分数当全项主指标。旧协议与旧结果仍按原版本解释。
- `state_readiness` 单列learned=false；本次32条静态配置没有实际visible_state，三层均not_applicable、known=answered=0、metrics=null。配额不是对局状态，未伪造状态标签或规则输出。

| 输出层 | 固定18项主macro F1 | 未覆盖学习任务 |
| --- | ---: | --- |
| raw | 38.760832% | 无 |
| calibrated | 38.760832% | 无 |
| applied | 38.098020% | 无 |

## 结果揭示的候选/对象域缺口

16个审查轴的精确自然候选均在预测前就缺失；四个轴头（membership/function/position/origin）回答覆盖为0、主指标F1按0计入，未被unknown规则隐藏。所有准备出来的自然候选ID均实际传入模型，原始真值与准备后真值一致，没有候选漏传、金标种子或金标functional_contract注入。详情为 `candidate-diagnostics.json`。

- 4个完整单卡服务（Upstart、Desires、Raiden、MST）在自然`units`域有相应单元，但当前axis_candidates及task_queries把单成员送入unit、多成员送入axis，axis_*仅查询后者。领域合同允许完整单卡功能单元；本次审阅功能轴口径与当前轴路由的对象域并不完全一致。因此这些0不能全解释为模型不理解卡片功能。
- 其余12个多卡包也没有精确自然轴候选。8条记录另外带`per_seed_beam`溢出标记；这是保留的生成状态，不足以单独证明所有漏检都由该预算导致。本次没有改候选预算、路由或原模型绑定。
- 合法多卡例Gamma/Driver由卡文明示共同召唤依赖，属于完整joint_dependency功能包；漏候选不是缺少此真值类别。依据见 `axis_candidates.py`、`task_queries.py` 与[当前软件说明](../development/axis-generic-software-v3.md)。

## 完成与保护核验

实际准备及评估CLI均退出0；推理开始 `2026-11-14T08:17:37.332447+00:00`，完成 `2026-11-14T08:20:21.456612+00:00`，共164.109秒。四项完成标志：

1. 新state与summary均为complete，evaluation.log含independent_evaluation_complete事件。
2. predictions、assessment、coverage、冻结证据与主指标绑定全部核对，unseen_receiver报告与主报告一致。
3. 原33个automatic收尾工件的完整SHA256、大小和修改时间未变；621个checkpoint文件名/大小/mtime、latest/best、完成游标均未变。未重训、写权重或激活。
4. 37项定向回归全部通过：新外部评估8项、固定18/规则分离14项、轴匹配4项、旧workflow11项；另通过语法、JSON与本任务文件空白检查。无整仓/native CI声明。

主要工件：`evaluation-config.json`、`review-specs.json`、`review-corrections.json`、`source-records.json`、`source-novelty.json`、`prepared/dataset.json`、`frozen.json`、`coverage.json`、`predictions.json`、`assessment.json`、`summary.json`、`verification.json`。测试日志为 `software-regression-20261114-final3.log`、`legacy-workflow-regression.log`。

代码交付：新增independent_coverage_v1、learned18协议及其测试；workflow_v3通过显式新协议接入固定18主分与规则分列，保留旧协议兼容。原assessment、train_v3与模型源码在本任务中未改。无关WIP保留，未提交/推送。

## 最终替代结果

原活动综合/covered分均已置null，原始错误口径输出完整保留。最终纠正诊断和新独立partial测试已实际完成，见[原定义复审与剩余缺口](2026-11-14-axis-independent-boundary-correction.md)。新测试仍缺4格，不能宣称完整18综合成绩。
