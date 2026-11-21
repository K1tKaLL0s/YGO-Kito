# 原定义边界修正、独立测试与剩余缺口

2026-11-14。代码目录 `N:\YGO-Kito\_publish_20261030`；本轮工件 `N:\YGO-Kito\data\axis_generic\v3\independent-coverage-20261114-002`。未重训、改权重、重新选模/校准、激活、提交或推送。

## 当前结论

真正新来源测试已实际完成：**26条、8组**，150/154个应覆盖类别格有已审证据，15/18个学习头具有完整类别覆盖。仍有4格缺口，**固定18项综合F1保持null，不宣布全覆盖或能力通过**。001原38.760832%/38.098020%已失效，活动主分和活动covered分均置null；准确原输出保留在备份，不得与本轮作性能升降比较。

## 按原定义修正了什么

- 最小单卡功能单元不自动成为轴，多于一张也不自动成为轴。原16条轴真值重审：10条有可接受机制边界（Magnet需修正Bonding×2，Raye访问终点实际改为search）；Guardian/Supplier焦点下的可选增强未证为必要，轴暂缓；4个普通单卡服务及Union+普通接收对象共5条撤轴。普通unit/mechanism证据不据此变负例。
- 成金原large0/small1撤未知；三处仅因named engine给的generic0撤未知，四处完整自建机制的closed改为conditional；未编码分支独占的负标签继续未知。
- 原Raiden/Lonefire Normal目标与共享预算没有绑定两个卡特定动作；legacy pairs0及四个pair_relation标签全部撤未知，不反转。新Uni-Zombie/Gozuki也有一次Normal完成两服务的实际绕行，未拿来造冲突负例。
- 新Drytron改成Alpha/Zeta/Meteonis/DRA四卡闭合核心，删掉并非必需的Delta；Rivalry强制规则送墓不当作陷阱效果送墓（[官方补充说明](https://www.db.yugioh-card.com/yugiohdb/faq_search.action?cid=5622&ope=4&request_locale=ja)）。BA轴范围暂缓；其逐卡机制仍保留，未硬凑XYZ轴。
- 新规模标签只用已确认TG紧凑链与Prank完整机制的冻结比较：Main投入2/5、Extra1/3及机制完整性，非普适张数阈值。Prank必要Fanzies×2真实写入UnitSpec，所有数量核对库存并与自然候选精确匹配。

## 新来源和冻结

17个审查问题加9条同来源初始五张接触率对照，prepare得到26条；9条轴真值情境对应8个机制（TG预算对照不算新机制）。所有记录均test，train/validation/retrospective/quarantine为0；原生统计为 `{"known_labels_withdrawn": 0, "merged_rows": 0, "migration_cells": 0, "prepared_rows": 26, "source_rows": 26}`。没有按模型成绩增删标签。

| 实际来源 | Main/Extra/Side | 原页面 |
| --- | --- | --- |
| 22 · Prank-Kids YCS Charlotte | 40/15/15 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=d4ea6f608f1836959743d727806b3067&dno=10&request_locale=ja) |
| 28 · Burning Abyss YCS Utrecht | 40/15/15 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=d4ea6f608f1836959743d727806b3067&dno=9&request_locale=ja) |
| 31 · 不死武士の悼み | 42/14/0 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=386b0ed902a1f12e9b65fdb2f5a7d435&dno=738&request_locale=ja) |
| 83 · 竜輝巧 | 40/15/15 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=ef9a0f19767b073e2ea4135914a1d00f&dno=13&request_locale=ja) |
| 101 · Shaddoll-Invoked-Dogmatika | 40/15/0 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=3333c0e429b99b6279526e17bcddce98&dno=2&request_locale=ja) |
| 102 · Zombie World | 40/15/0 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=13699fac0742a05eaa6471973822bba8&dno=1&request_locale=ja) |
| 104 · ライトロード | 40/15/15 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=ddf91052ade38e0f50ea8237a368a9c2&dno=2&request_locale=ja) |
| 105 · ノイド | 60/15/0 | [公开配置](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?ope=1&cgid=937736464e77445605f64fc6577ab2a3&dno=44&request_locale=ja) |

完整别名链下，最终全部实际配置及对照两端通过原生近重复检查：6737个旧配置（含001已消费全部变体）和103722个replay配置。检查Main/Extra各≤2变动的近重复，未把Side挪Main。自动消费历史发现会纳入已有冻结且产生预测的评估，失效/失败成绩也不令其来源重新变新。

完整最终review及每spec摘要由独立审查回执绑定，41个完整卡文/stat/span复核。标签在首次预测前冻结，current records/evidence/protocol/audit摘要核验未变。社区实表与卡文给出弱情境证据，不当作作者意图、人类金标、引擎实测或随机自然分布；每类最少来源仍可能只有1组。

## 仍未有可靠标签的四格

| 类别缺口 | 不补造的原因 |
| --- | --- |
| legacy:generic_utility=0 | named/intrinsic不是非泛用证据；本批没有足够可审跨构筑负证据。 |
| legacy:pairs=0 | Normal偏好不等于两个必须执行的动作，不能把预算条件当全对不兼容。 |
| pair_relation.support=0 | 未建立相同明确功能范围下的排除性证据，不因没有显式联动就补0。 |
| pair_relation.conflict=1 | Pande/Fusion Destiny同回合终点互斥有卡文依据，但当前输入/关系头不能绑定同回合双终点；time_window被压成resource_other，不可冒充全局构筑冲突。 |

这些不是全部由自然分布造成的空类，也不是一律可由补几张牌解决。需要范围可表达且有独立证据的负例；在此之前保留unknown，不能少算任务或反推标签。

## 实际结果

两组均用原第18轮/540步checkpoint、原校准、seed261114及deterministic=true。训练完成游标仍20轮/600步。
新独立测试 `2026-11-14T09:55:13.621079+00:00` 至 `2026-11-14T09:57:17.674755+00:00`，耗时124.047秒，CLI退出0。最终回顾修正版为32条/5组，全部retrospective_test，非新独立，仍有11格缺口。

| 数据 | 层 | 固定18主F1 | 仅完整头子集macro F1，不是综合成绩 |
| --- | --- | --- | ---: |
| 新独立26条 | raw | null | 36.887180% |
| 新独立26条 | calibrated | null | 36.887180% |
| 新独立26条 | applied | null | 40.722674% |
| 已消费回顾32条 | raw | null | 40.759045% |
| 已消费回顾32条 | calibrated | null | 40.759045% |
| 已消费回顾32条 | applied | null | 41.574684% |

新独立的自然候选来源均衡召回为8.333333%；映射审查真值计数{'candidate_mapped_truth': 9, 'candidate_missed_truth': 8, 'candidate_unmapped_truth': 0}。这些计数中的mapped表示有显式真值映射/缺失占位，不等于成功召回。全部准备出的自然候选ID均送入原模型，未漏传或注入金标候选。

| 学习任务 | raw来源均衡F1 | applied来源均衡F1 |
| --- | ---: | ---: |
| legacy:large_axis | 33.333333% | 33.333333% |
| legacy:small_axis | 33.333333% | 33.333333% |
| legacy:strategic_core | 0.000000% | 0.000000% |
| legacy:support_role | 28.571429% | 28.571429% |
| legacy:generic_utility | 缺类，非完整分 | 缺类，非完整分 |
| legacy:compatibility | 47.826087% | 100.000000% |
| legacy:pairs | 缺类，非完整分 | 缺类，非完整分 |
| mechanism | 47.537440% | 49.068127% |
| axis_membership | 11.658718% | 11.658718% |
| axis_function | 5.610324% | 7.017250% |
| function_role | 58.388219% | 60.257341% |
| contribution | 66.613301% | 67.165068% |
| pair_relation | 缺类，非完整分 | 缺类，非完整分 |
| axis_position | 0.000000% | 0.000000% |
| axis_origin | 7.407407% | 7.407407% |
| transferability | 82.979798% | 82.979798% |
| receiver_compatibility | 47.826087% | 47.826087% |
| copy_preference | 82.222222% | 82.222222% |

state_readiness不是学习头，三层单列learned=false。26条静态记录无实际visible_state，全部not_applicable、known=answered=0；资源配额/审查前提不冒充实际对局状态。19词汇旧tasks/macro只作diagnostic_only。

## 真实链修复与回归

新prepare曾被Dante的`effect:1:costs=`调试注记2313字符阻断（原notes上限2048）。本外部入口仅把瞬态非特征注记改为SHA引用，完整原文侧存`semantic-debug-evidence.json`；没有删牌、截断卡效/成本事实、改原语义/模型源码或绕过绑定。独立工程实验对真实快照验证raw factors、完整GraphBuild/候选、numeric_blocks、input_key完全相同，快照与原Group类型/原合同检查保持，正常/异常均恢复工厂，原源码绑定指纹前后一致。原模型加载在退出该context之后正常通过。失败attempt保留，26条最终均实际处理。

46项定向回归全部通过：外部入口/轴边界/消费历史/数量/注记17项、固定18与规则分离14项、轴匹配4项、旧workflow11项。原错误auto-axis决策在隔离夹具中能使新测试明确失败；没有在正式数据/权重上重造故障。另有真实两组CLI运行及独立注记一致性实验；未宣称整仓/native CI。

## 保护和交付

最终核验：原33个automatic收尾工件完整SHA256、大小、mtime未变；原621个checkpoint文件名/大小/mtime及latest/best/完成游标未变。selected model_id与原校准绑定一致，未训练、写权重或激活。

- `fresh-holdout/`：真正新独立数据、冻结审查、完整防漏、26条预测/assessment/summary/verification；四格缺口逐项保留。
- `corrected-001-final/`：最终32条已消费修正版、11格缺口、实际重新推理及评估；先前中间版本已标superseded。
- `audit-staging/`：原16轴矩阵、Normal控制撤回、完整17/20spec回执、真实Dante注记等价性实验。
- `verification-final.json`：本轮联合核验；`software-regression-final-with-note-adapter.log`：46项通过。
- 001与中间失效结果：validity.json及活动主分null，原字节结果在pre-domain-invalidation/pre-normal-retraction，不再当作有效验收。

代码接入与命令见[现行独立测试入口](../development/axis-generic-automatic-training.md#已有模型的独立测试与纠正诊断仅推理)。新增轴须显式资格审查并绑定完整回执；未知、不适用、拒答、缺类分别处理。本轮无关WIP保留，未提交或推送。
