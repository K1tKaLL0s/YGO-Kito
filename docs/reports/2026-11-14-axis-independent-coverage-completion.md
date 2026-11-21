# 独立测试剩余四格补齐与固定18头累计结果

完成：2026-11-14T10:31:58.124513+00:00。累计29条、10来源组，75坐标的154个预期类别格全部有审阅标签，18/18学习头类别齐全。固定18来源均衡macro F1：raw/calibrated **39.847215%**，applied **43.043081%**。

完整保留002的26条冻结记录及原预测，再加入003的3条盲标新来源记录；没有按成绩删样本、改旧标签、选模或校准。这是定向补类的累计训练外测试，不是重新抽取的自然分布或陌生机制家族终验。类别覆盖完成，模型能力未判通过。

## 四格的证据和范围

| 原缺格 | 实际新证据 |
| --- | --- |
| legacy:generic_utility=0 | 新墓守原表有灵术师×3、Necrovalley×3、Extra异能者×3。完整控制选灵术师×2、Necro×1、异能者×1；负查询保持原牌表/资源/目标，只把精确选入灵术师数量2→1。异能者印刷配方需两只守墓素材，缺第二份实物素材，不能借包外成员。按已有strict minimum-unit协议给0，其余角色、迁移及轴未知。 |
| legacy:pairs=0 | 新原Main的Macro与Veiler，端点Macro→明确Veiler无效服务的query:unit。保留Macro替代机制时，Veiler所问服务必须送墓的费用不能支付；不是整卡所有用途或整副牌不能共存。 |
| pair_relation.support=0 | 同一明确服务被Macro直接阻断，不是“没有支持边所以填0”。 |
| pair_relation.conflict=1 | Macro除外替代与Veiler手牌送墓费用的结构性冲突。卡文加官方成本通则联合支持，不再用含糊共享Normal或未绑定同回合端点。 |

完整墓守控制generic保持未知，只保留灵术师fusion_summon/once_per_turn两个卡文机制正例。本次没有新增轴、规模、closed或全局不兼容标签。四个新类别各来自一个来源组，是补齐缺类的助手审阅弱情境证据。

## 来源和条件

- [Gravekeeper原表](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?cgid=1c1a32b9c2fd780f13d784f3230c8cdb&dno=56&request_locale=ja)：40/15/0；[灵术师](https://www.db.yugioh-card.com/yugiohdb/card_search.action?cid=13900&ope=2&request_locale=en)、[异能者配方](https://www.db.yugioh-card.com/yugiohdb/card_search.action?cid=13922&ope=2&request_locale=en)。
- [Strategia Rubata原表](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?cgid=a9ebdc47341de6050800de673736c3e0&dno=2&request_locale=ja)：40/15/15；Macro×2、Veiler×2均原Main，没有Side调包。
- [Macro卡文](https://www.db.yugioh-card.com/yugiohdb/card_search.action?cid=6682&ope=2&request_locale=en)、[Veiler卡文](https://www.db.yugioh-card.com/yugiohdb/card_search.action?cid=8933&ope=2&request_locale=en)、[送墓成本一般规则FAQ14540](https://www.db.yugioh-card.com/yugiohdb/faq_search.action?fid=14540&ope=5&request_locale=ja)。FAQ未点名Veiler，结论由一般规则与其费用卡文联合推出。

关系沿用原Meltdown→Fusion的条件性构筑机制口径。Resource的field/hand位置真实进图，但没有表侧/是否无效特征，文字也不补出这些状态。因此没有声称Macro已在真实对局适用，也没有标实际readiness；合法窗口和效果适用属于明示机制条件。

两新源通过完整别名归一、Main/Extra近重复核查：6750个旧配置及103722副replay，包含已消费001/002全部评分来源。完整卡文/字典无缺失，三项及完整协议由未读预测的独审绑定，在预测前冻结。原生prepare为3入3出，已知标签撤回/迁移/合并均0，全在test，其他分区0。

## 真实成绩

| 层 | 固定18头macro F1 | 覆盖 |
| --- | ---: | --- |
| raw | 39.847215% | 18/18，154/154 |
| calibrated | 39.847215% | 18/18，154/154 |
| applied | 43.043081% | 18/18，154/154 |

| 学习头 | raw F1 | applied F1 |
| --- | ---: | ---: |
| legacy:large_axis | 33.333333% | 33.333333% |
| legacy:small_axis | 33.333333% | 33.333333% |
| legacy:strategic_core | 0.000000% | 0.000000% |
| legacy:support_role | 28.571429% | 28.571429% |
| legacy:generic_utility | 33.333333% | 33.333333% |
| legacy:compatibility | 47.826087% | 100.000000% |
| legacy:pairs | 58.333333% | 58.333333% |
| mechanism | 47.606389% | 49.130245% |
| axis_membership | 11.658718% | 11.658718% |
| axis_function | 5.610324% | 7.017250% |
| function_role | 58.388219% | 60.257341% |
| contribution | 66.613301% | 67.165068% |
| pair_relation | 72.206558% | 72.206558% |
| axis_position | 0.000000% | 0.000000% |
| axis_origin | 7.407407% | 7.407407% |
| transferability | 82.979798% | 82.979798% |
| receiver_compatibility | 47.826087% | 47.826087% |
| copy_preference | 82.222222% | 82.222222% |

新四格的原始正类概率：缺素材generic0为0.891635，仍错判为正；局部pairs0为0.005329、support0为0.023972、conflict1为0.852553，三个关系方向正确。新功能端点确实进入原模型，错误如实计分。

轴质量没有被补类包装改善：原9个轴情境自然候选仍命中1个、漏8个，来源均衡召回8.333333%；raw source-macro IoU为0.007142857。state_readiness是单列规则项，不属18学习头；29条静态情境均not_applicable，known=answered=0，指标null。

## 实际链路、保护和工件

- 只让外部适配器支持模型原本合法的card:ID/query:unit端点；功能由现有UnitSpec承载，不改核心源码、模型词表或权重。累计入口完整校验两组件全部记录/原预测、同一校准及绑定，不筛样本、不加载模型或生成预测。
- 新补例推理从2026-11-14T10:30:05.158014+00:00至2026-11-14T10:30:10.834142+00:00，5.625秒，退出0。累计CLI退出0，summary complete、remaining_label_gaps=[]。
- 58项定向回归通过，包含真实CLI、绑定/重复来源/指标篡改拒绝、端点、固定18、匹配及旧workflow；AST与任务文件格式核查通过。没有宣称全仓或native CI。
- 原automatic33文件完整SHA/大小/mtime、621个checkpoint元数据、latest/best和20轮600更新游标未变；选定仍18轮540步。模型、原校准及完整包源码绑定正常。没有重训、改权重、激活、提交或推送，无关WIP保留。

结果根目录：

`N:\YGO-Kito\data\axis_generic\v3\independent-coverage-20261114-003`

- `fresh-addendum/`：3条新记录的盲审、冻结、真实prepare、预测、assessment及summary。
- `cumulative-test/`：29条完整累计记录、原预测联合、component-manifest、coverage、assessment及summary。
- `verification-final.json`、`preservation-verification.json`、`result-index.json`、`regression-final.log`。
- `community-staging/`保存真实HTML/收据/映射/卡文/防泄漏，`audit-staging/`保存盲审回执。

按[现有正式操作说明](../development/axis-generic-automatic-training.md#已有模型的独立测试与纠正诊断仅推理)使用prepare/evaluate及coverage_aggregate_v1累计CLI。已完成组件不可覆盖；重算累计使用新输出目录。

[002报告](2026-11-14-axis-independent-boundary-correction.md)保留其当时150/154和子集分数；本报告是后续补类。001及中间无效版本继续禁止验收，没有混入本累计。
