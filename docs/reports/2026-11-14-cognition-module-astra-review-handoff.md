# 给 Astra 的认知模块核查交接：YGO-Kito b19 训练、评测与已暴露的问题

日期：2026-11-14。对象：当前已训练的轴/泛用识别模块 `ygo_kito.multifactor`，实验 `base-full18-20261111-b19-001`。

## 0. 用户要你核查什么

用户要理解并核查认知模块的困境，不只看日志是否跑完，也不以补齐测试类别替代真正的认知能力。请独立审查：原设计是什么，当前数据、输入、网络、监督目标、自然候选及评价是否实现了它；现有证据能说明什么，哪些结论尚不成立。

本交接不预设解法。请不要先假定必须换网络、上LLM、扩数据或重训，也不要先假定问题只在标签、候选器或指标。先按真实调用链和实际工件归因，允许指出本交接中的推断或标注仍有问题。当前任务是整理与审查，不是改代码或训练。

用户已授权先前修复与仅推理补评，但明确要求：保护已完成训练，不重训、不改权重、不做速度优化；保留无关WIP；不提交、不推送。此次只新增本Markdown交接稿及其可交付副本，不改工程、数据、标签或模型。

### 先读这三点

1. **训练已完成，不是仍在训练失败循环。** 20轮、600次优化器更新；最后训练游标finished。选中的模型是第18轮/540步。
2. **92.52%与43.04%不是同一种准确率。** 前者是开发集的来源均衡accuracy；后者是后续累计测试的固定18头、类别/坐标/来源均衡macro F1。样本、输入辅助条件、公式和输出层均不同。
3. **新增的关键核查事实：部分训练/开发输入带人工完整功能单位seed。** 完整成员及正功能确实进入准备后的图与候选；新独立测试没有这些人工seed。因此开发成绩不能描述为“只看陌生完整牌表便自主发现轴”的成绩。是否构成目标答案提示、分布失配及影响有多大，须进一步审查，不能仅凭存在seed就量化归因。

## 1. 用户原意与当前设计边界

### 1.1 要学习的概念

- 大轴：相对投入较大或较完整的联动机制包，不自动等于主轴。
- 小轴：精简的功能链或机制包，不自动等于副轴。
- 战略核心与辅助：相对于明确构筑目标，二者可以共存，和大/小规模不是同一维。
- 泛用性：针对**明确功能、上下文、必要成员与数量的最小可用单元**。整包泛用不自动广播到单卡；命名主题不自动推出不泛用，closed也不自动等于generic=0。
- 联动关系：依赖、替代、支持、冲突，应绑定实际功能/条件，不是对整张卡所有未来用途作笼统判断。
- 定义完整性、接收构筑兼容与当前对局能否发动是不同输出。静态资源预算不等于已观测对局状态。
- 普通单卡可以是功能单元，但“能完成一个局部功能”不自动让它成为轴。
- 未知、未标注、冲突、not_applicable必须区分，不能把没标的地方填0。

依据：
- `docs/development/multifactor-functional-units-and-lora.md` 的已确认定义、最小功能单元、Gamma/Driver整体与单成员案例，尤其约13、27、33行。
- `docs/development/multifactor-role-analysis.md` 当前v3与原定义段落。
- `src/ygo_kito/multifactor/contracts.py:14–24` 的 `DEFAULT_LABEL_RUBRIC`。
- 现行入口见[统一设计书](../current/design.md)。设计文件的修订另有来源，评审按本次交接指定的认知范围使用。

### 1.2 不要混淆模块

这里核查的是轴/泛用及相关多任务识别模块，不是完整游戏AI，不是统筹模型、构筑搜索、基础CB或PPO决斗策略的全部训练。此次没有用赢输或完整自博弈训练这个模块，没有自动LoRA，也没有恢复核心课程。认知模块的概念分类分数不是胜率。

## 2. 当前机器、代码和工件位置

- 用户机器：`LAPTOP-P75BVHCA`。
- 实际运行代码树：`N:\YGO-Kito\_publish_20261030`。不要仅凭 `N:\YGO-Kito` 名字或旁边旧副本判断实际加载代码。
- 分支：`codex/coordinator`；当前HEAD为 `fbfbc6a`。本轮成果仍是该树中的未提交工作，用户要求不提交推送。单看HEAD不包含全部当前实际实现。
- 已用解释器：`E:\Ana\envs\pcacgate\python.exe`。
- 本轮正式推理沿原配方的 `cuda:0`、seed261114、deterministic=true；软件回归另用人工CPU fixture，不能算正式训练或能力验收。

下文路径约定：

| 简称 | 绝对路径 |
| --- | --- |
| 代码 | `N:\YGO-Kito\_publish_20261030` |
| 数据根 | `N:\YGO-Kito\data\axis_generic\v3` |
| b19源 | 数据根下 `full18-20261111-b19-001` |
| b19准备 | 数据根下 `prepare-full18-20261111-b19-001` |
| b19模型 | 数据根下 `base-full18-20261111-b19-001` |
| b19自动状态 | 数据根下 `automatic-full18-20261111-b19-001` |
| 错误旧补测001 | 数据根下 `independent-coverage-20261114-001` |
| 边界纠正002 | 数据根下 `independent-coverage-20261114-002` |
| 四格补齐003 | 数据根下 `independent-coverage-20261114-003` |

本文件包含关键事实，但没有把源码、巨量预测JSON、原始数据库或模型权重嵌进附件。若你不能访问同一机器，请明确要哪些最小源文件/工件，不要声称读过不可用文件。

## 3. 当前模型实际上如何训练

### 3.1 起点与架构

这是从随机初始化开始的小型监督图神经网络，不是LLM或Transformer，也没有直接对中文卡文做tokenization/文本embedding。

实际 `b19模型/recipe.json`：`load_mode=fresh`、`checkpoint=null`。后来 `b19自动状态/invocation-train.json` 为resume，只表示断点续同一次实验，不代表用了外部预训练语言模型。

实际网络：64维隐藏层、两轮信息传递、双流、dropout0.1、route features关闭。核心是Linear/SiLU、消息聚合、LayerNorm、任务读出及18个任务头。双流共用编码器，一条保留完整资源/状态，一条屏蔽状态资源；不同任务按既有规则使用结构或完整情境及显式目标intent。

源码：`src/ygo_kito/multifactor/graph_network.py:31–169`，尤其68–89、91–138、149–169；实际配置以recipe为准。

### 3.2 输入是什么

先从固定本地卡库及效果字典取结构化卡效事实，再构图，不是神经网络直接读自然语言全文。

图中包括卡、效果、模式、功能、轴候选、依赖、条件、区域、资源等节点；包含/实现/调用/提供/消耗/素材/依赖/替代/冲突/回收等边。特征含卡类型、种族/属性、等级攻防、区域与数量、功能标签、费用/次数/去向等结构事实、已知掩码与置信度。输入还包括实际Main/Extra/Side数量、精确查询单元的成员/份数/功能、明确目标及公共资源预算。

卡名、卡号和来源字符串不做学习embedding；卡号仍用于正确连到同一实体及指名关系。未知和已知为空分开。factor有value×confidence、known、confidence、uncertainty四通道；部分数值用signed-log1p变换。

实际准备manifest：效果字典1694张，`current_parser_cards=0`，字典revision=`local-library-review-20261111-b19`。

源码：
- `semantics.py:180–203,206起`：结构事实与图。
- `contracts.py:133–136,779–800,984–992`：特征词表和数值编码。
- `graph_network.py:31–64`：实际张量化。

### 3.3 18项学习任务

不是18张卡或18条样本。18个任务共75个固定输出坐标，所有坐标合计154个预期类别格：

1–7：`legacy:large_axis / small_axis / strategic_core / support_role / generic_utility / compatibility / pairs`。

8–13：`mechanism / axis_membership / axis_function / function_role / contribution / pair_relation`。

14–18：`axis_position / axis_origin / transferability / receiver_compatibility / copy_preference`。

人话：规模/主辅/泛用与兼容；卡有什么机制、谁属于轴、轴做什么、启动/展开/终端等角色、载体或增强、依赖替代支持冲突；轴的位置/来源/可移植性/接收构筑兼容/等卡位替换偏好。

`state_readiness`是额外的确定性规则输出，不是第19个学习头；训练明确跳过，固定18主分不含它。

源码：`task_queries.py:6–16`、`graph_training.py:104–109`、`workflow_v3.py:24–31,47–65`。

### 3.4 数据数量、来源和切分

3517条**不是3517副独立牌表，更不是3517场自博弈**：

| 原始构成 | 记录数 | 实质 |
| --- | ---: | --- |
| 历史原案例 | 118 | 原参考标签和血缘 |
| 63个历史receiver上的显式情境/query | 2709 | 每配置43条；明确功能、优先度、预算、配套缺失或等卡位对照等 |
| 190副录像receiver相关记录 | 610 | 真实牌表观察及其相关弱查询；不是610场动作/胜负学习 |
| 已消费诊断回归 | 46 | 不能再称新独立终验 |
| Neuron新源独立测试 | 34 | 7个来源组，保留测试，不参与梯度/选模/校准 |
| 合计 | 3517 | 随后准备时合并49条，成为3468条 |

历史8643条还用于血缘、分组和防泄漏，不是整批复制进本次训练。

准备后的实际划分：

| 用途 | 记录 | 来源组 |
| --- | ---: | ---: |
| 训练 | 1913 | 218 |
| 开发选模 | 940 | 6 |
| 校准 | 386 | 另6 |
| 原独立test | 34 | 7 |
| 历史回顾retrospective_test | 195 | 12 |
| 总计 | 3468 | 249 |

开发和校准在manifest上同属validation1326条/12组，但实际按冻结来源组分开。校准组不参与梯度或每轮选模，只在选定checkpoint后用于校准。变体及近重复按来源联通分组，不把同源数十条变体当数十个独立来源。

标签主要是助手按卡文和明示条件审阅的弱情境监督，不是人类金标，也不是引擎执行结果；manifest `human_gold=false`。原始记录的监督kind为3418条weak_context_annotation和99条self_generated_candidate。不要由这个名称误推所有行都有18任务答案；其中无任务标签的录像行用于属性重建。

例子：Gamma+Driver的完整响应单元是一条明确查询；复制事实，只把Driver从精确查询成员中排除，可按原strict minimum-unit协议给generic0，其他维度未知。它不是给整副牌打“好/坏”，也不是没标的格都给0。原准备manifest的训练generic有正184/负97。

证据：
- `b19源/source-summary.json`：records3517、observed_receivers63、reviewed_units14、independent_records34。
- `b19源/source-records.json`：逐条原观察、标签与血缘。
- `b19源/source-partitions.json`、`b19模型/partitions.json`：冻结组。
- `b19准备/dataset.json`：stats、split_counts、source_counts、字典、分片。
- `training/axis_generic/full18_sources.py:648–716`，尤其656–666、685–696；`explicit_incomplete_query:351–370`、protocol.strict_complete_unit约728行。
- `train_v3.py:171–179,377–383,428–442`；`automatic_v3.py:172–183`。

### 3.5 必须单独核查的人工完整组合seed

这不是尚无证据的怀疑。已核到实际prepared开发样本与真实代码：

- `full18_sources.py:271–280` 创建包含完整members及正functions的FunctionSeed。
- 约346行把它放入 `observations.function_seeds`。
- `prepare_v3.py:278–293`，尤其291行，传给 `build_analysis_graph`。
- `semantics.py:250` 取入seed，约791、799–808生成候选及成员/功能结构。
- 实际b19 `validation-00000.jsonl.gz` 首条：`record:1b5984975c5396060b7f54f82e26d3ab`，原source为 `full18:v5_etele_ogre_from_deck:complementary_board_clear:support`。准备后观测候选含 `reviewed-function:complementary_board_clear`，完整成员羽毛扫18144506+黑洞53129443，functions为destroy/interfere，证据为review来源。

prepared不再保留原始 `function_seeds`字段名称，信息已经编译为graph/candidates。因此仅数prepared里原字段为0，**不能证明没有人工seed进入输入**。另一个 `supervision.training_queries` 虚拟查询机制不是同一回事；实际本批prepared该字段非空计数为0。

事实界限：角色标签没有直接写进图，但部分完整成员/正功能信息已经作为人工结构辅助给定。尚未做去掉此辅助后的同条件消融，不能量化它对92%贡献，也不能不加核对就声称“全部92%都是答案泄漏”。原34条独立test本身已禁止这些人工seed（`full18_sources.py:603–607`）；新29条输入也没有人工seed。

### 3.6 损失和真实优化

已知二元标签用BCEWithLogits，多分类用CrossEntropy；未知跳过。损失按来源组、标签/证据置信度、任务组权重组织，不是把所有格不加区别直接平均。

实际任务组权重：membership1、function1、transferability1、compatibility0.75、relation0.5、axis_description0.4、mechanism0.2、preference0.2、legacy_summary1。配置consistency0.1，但本入口没有传consistency pairs，不能说实际进行了该一致性训练。

另有真实录像无任务标签行的自监督重建：选择一只记录怪兽，遮挡等级/攻防及known通道，以结构流重建归一化属性，SmoothL1损失乘0.1加入主监督损失。level/12、ATK/DEF/4000；Link仅重建适用的ATK。它不重建对局动作、胜负，不产生角色真值。

日志确有600条v3_batch的重建字段。首batch例：监督loss0.66914218，重建loss0.08526519，总loss0.67766870，符合前者+0.1×后者。

优化配置：AdamW，lr0.001，weight_decay0.0001；microbatch32、累积effective batch64；梯度截断1；cuda:0、seed261114、确定性。20轮，共600次optimizer更新。每有效批保存checkpoint，共621个 `.pt` 工件。自动LoRA和core_course_resumed关闭。

源码：`graph_training.py:119–145,164–194,234–311`、`training.py:167–177`；实际配方和日志优先于示例配置。

## 4. 开发92%到底是什么

最佳开发分为 **0.9252141530724143 = 92.521415307%**，`best-development.json` 指向 `checkpoint-e0018-b0000000-s000000540-f0.pt`。

计算：每任务分别取该任务有已知标签的来源组；各组先算“答对的known cell数/known cell总数”，再各来源组等权，最后18任务等权。二元格按0.5分类，多类取类别结果；未知真值不参与，缺失预测不当答对。

这是 `source_macro_accuracy`。它在一个task内部先混合多个坐标算accuracy；当时选模要求task整体类别覆盖，没有采用新测试的逐坐标类别平衡F1规则。

`predict_saved`对已保存标注查询坐标进行分类，另行解码所有自然候选轴。**选模92%不直接以整轴召回或IoU计分。** 回答预先指定的许多格很准确，不等于能自行发现完整机制边界。

第19轮开发为 **92.62960521%**，仅比已保存第18轮提高约0.10819个百分点。配方 `minimum_improvement=0.002` 即0.2个百分点，所以没有替换best。不是best指针误落后，也不能擅改成19轮。训练最终20轮/600步finished，停止原因是到达epochs上限，不是再次启动训练才能收尾。

证据：
- `b19模型/recipe.json`、`best-development.json`、`latest.json`。
- `development-0018.json`、`development-0019.json`：注意文件很大，尽量定向读取，不必同时加载20份。
- `train_v3.py:108–193,439–460`。
- `assessment.py:75–84,163–171`；`src/ygo_kito/multifactor/metrics.py:15–59`。

## 5. 本轮出现过的故障、错误与撤回

### 5.1 训练后处理崩溃

20轮/600更新完成后，原attempt3后处理报：

`FactorContractError: axis matching budget exceeded; no partial matching score`

位置约 `multifactor/metrics.py:212`。真实自然候选约323，超过原匹配预算256；这不是梯度训练未完成。

已把匹配改成完整精确矩形Hungarian，保留全部FP/FN，不截断只计部分候选。新增仅后处理恢复入口，复用原best、校准/评估流程，不训练。匹配回归覆盖大于256、矩形两方向与小规模穷举对照。

attempt4一度使用了错误的推理默认随机/确定性设置，后已撤为superseded，原输出留在 `postprocess/attempt-0004-inference-defaults`。attempt5按原seed/确定性重算，2026-11-14T06:56:50.697083Z完成，状态、summary、complete事件和评估工件齐全。不要使用attempt4作为最终结论。

相关实现：`metrics.py`、`training/axis_generic/postprocess_v3.py`、`scripts/axis-generic-training.ps1` 的PostprocessOnly。
报告：`docs/reports/2026-11-14-axis-generic-postprocess-repair.md`。

### 5.2 最初独立测试类别不足与评估范围混淆

原test34条/7组确有缺类。问题并非都可归于“测试自然分布碰巧少”，原readiness主要严格查训练/选模/校准类别，test曾只查任务存在；完整输出坐标覆盖不足未被阻止。旧19词汇macro又把规则state_readiness混入，不能当18个学习头总分。

已为外部评估增加固定18头范围、逐坐标全类覆盖与来源均衡计分；state单列。缺任何预期类，完整主F1保持null；子集covered_macro仅诊断，不剔除难任务凑高主分。

实现：`ASSESSMENT_PROTOCOL.learned18.v3.json`、`workflow_v3.py`。原协议和原训练权重未改写。

### 5.3 001错误“补齐”及撤回

`independent-coverage-20261114-001` 原32条/5组曾错误宣称完整18头覆盖，raw约38.760832%、applied约38.098020%。**这些结论已撤回，不是有效成绩。**

错误来自把“单卡能独立做局部功能”自动升格成轴，并由不恰当的功能边界制造负类/closed等标签。四个明确例子：

| 卡 | ID | 当时位置 |
| --- | ---: | --- |
| 成金哥布林 | 70368879 | Sky Striker来源34，Main2 |
| 强欲而贪欲之壶 | 35261759 | 同来源Main1 |
| 光道暗杀者 莱登 | 77558536 | Lightsworn来源32，Main2 |
| 旋风 | 5318639 | Sky Striker来源34，Main1 |

四者可以是普通功能单元，不能因其有function就自动成为轴；成金还被错误附small_axis1/large_axis0。

001已写 `validity.json`、`RESULT-INVALID.md`，活动primary F1与covered_macro置null并complete=false；原精确输出备份在 `pre-domain-invalidation`。旧报告 `2026-11-14-axis-independent-coverage.md` 明显标失效，真实CLI在模型加载前拒用此无效cohort。后续纠正不能让已评分来源重新成为全新独立test。

### 5.4 原16项、其中12多卡边界重审

不是只删四个单卡就继续宣称其余都对。按原设计审了全部16项：10项在修正精确范围/输入后接受，1项withheld，5项非轴（含四单卡及一个普通接收关系）。

主要修正/保留未知：
- Guardian/Supplier中Supplier对所问无效并非必需，不把可选配套写成最小必要成员。
- 联合平台与普通Machine接收对象不是因此成为轴。
- 一条磁石回收/融合路线需要卡65514302的两份实物副本，说明中写两份而UnitSpec只一份不成立，已真实写quantity2。
- Raye相关两情境的精确终点是取得Engage，焦点改为search，不能把Engage当单纯Link召唤必需；移除无证据的generic0、部分closed改为conditional。
- 未实际编码的模式分支、“到此停止”或当前不可执行，不足以推出整体功能负类。
- 某些function_role0因整卡另有可用模式而撤为未知。
- 原Raiden/Lonefire共享一个Normal预算并未把两个特定召唤动作绑入问题，撤回legacy pairs0及四个pair关系标签。一个中间corrected-001结果也因此superseded，活动分数null，原输出留 `pre-normal-retraction`。
- Uni-Zombie/Gozuki不能简单当冲突负例：一Normal仍可能经丢Gozuki、送Mezuki再复活完成协同，故拒绝硬贴冲突。
- Pande/Fusion Destiny有同回合终点限制的卡文，但当时现有pair输入没绑定同回合双终点；新增time_window字符串会退为resource_other，不能借未表达条件贴冲突。
- BA Graff/Cir/Dante精确最小范围未解决，轴资格withheld，保留可核单卡机制；不因为“有替代”就直接否定机制。
- Drytron路线中Delta可省，四员核心为Alpha/Zeta/Meteonis/DRA，不引入可选抽卡。
- Rivalry强制玩家送墓是规则动作，不是陷阱效果send_grave；相关正标签撤回未知，不转成随意负类。

所有最终范围、必要性和数量以002审查JSON/TSV为准。报告 `2026-11-14-axis-independent-boundary-correction.md`，回执见002 `audit-staging`。

### 5.5 真实Dante注记超过2048字符

002真实prepare碰到Dante83531441的 `effect:1:costs=` debug note长2313，原Group.notes每条限2048，导致准备失败。

最终只在外部prepare的瞬态Group工厂压缩超长debug note为SHA引用，完整原文另存 `semantic-debug-evidence.json`，退出后恢复原工厂。没有截断卡效/费用、删卡、改factors或关闭其他合同检查，也没改权重/模型语义。

真实核验覆盖原factors、卡特征、完整图、候选、numeric_blocks、input_key一致；原Group类型、其他校验及异常后恢复保留。模型在退出此context之后独立进程按正常绑定加载。不要把“这个瞬态调用链未消费note”误说成所有地方的notes永远无意义。

回执：002 `audit-staging/semantic-notes-adapter-readonly-review.json`。失败prepare attempts保留，不伪装成完成模型推理。

## 6. 纠正后是怎么测试的

### 6.1 三类结果不能混用

| 工件 | 记录/组 | 地位 |
| --- | --- | --- |
| 原b19 test | 34/7 | 当时独立test；单独保留，原有缺类，不是新29的删减版 |
| 002 corrected-001-final | 32/5 | 已消费来源的事后纠正，全部retrospective_test，仍缺11类，不是新独立证据 |
| 002 fresh-holdout | 26/8 | 标签预测前冻结、独立新receiver；150/154格，15/18头完整；主F1当时null |
| 003 fresh-addendum | 3/2 | 两个全新来源，盲标补四格；自身不是完整18头数据集 |
| 003 cumulative-test | 29/10 | 完整保留002的26条及原预测，加003三条；154/154格、18/18头，定向补类累计训练外测试 |

002 fresh的raw/calibrated子集诊断macro为36.887180%、applied40.722674%。这些不是当时的完整18头主分，不能与新完整主分当同口径提升曲线。

002纠正旧源最终raw/calibrated子集诊断40.759045%、applied41.574684%，完整主分仍null。不要和003新源混作独立总分。

### 6.2 003四个缺格的真实补例

新来源：
- [Gravekeeper，40/15/0](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?cgid=1c1a32b9c2fd780f13d784f3230c8cdb&dno=56&request_locale=ja)。原Main灵术师58657303×3、Necrovalley47355498×3，Extra异能者79206925×3。
- [Strategia Rubata，40/15/15](https://www.db.yugioh-card.com/yugiohdb/member_deck.action?cgid=a9ebdc47341de6050800de673736c3e0&dno=2&request_locale=ja)。原Main Macro30241314×2、Veiler97268402×2，没有Side调包。

三条新记录：
1. 灵术师完整控制：精确单元Spirit×2+Necro×1+异能者×1，普通一Normal融合见证。generic未知；只保留灵术师fusion_summon1、once_per_turn1。
2. 同牌表、同资源、同目标，仅UnitSpec Spirit数量2→1，缺异能者印刷公式要求的第二份守墓素材，不能偷借包外副本。按原strict minimum-unit定义标legacy generic0，其他角色/轴/迁移未知。
3. Macro→`query:unit`的Veiler/interfere服务：Macro替代送墓为除外时，Veiler唯一手牌无效服务的送墓费用不可支付，因此条件性conflict1、support0、局部legacy pairs0。

[官方FAQ14540](https://www.db.yugioh-card.com/yugiohdb/faq_search.action?fid=14540&ope=5&request_locale=ja)是送墓成本一般规则，例表没有点名Veiler。此结论由一般规则联合Veiler卡文推出，不是伪引FAQ点名。

现有pair接口本来允许两个unit端点，外部适配器此次才接通规范card:ID及已有query:unit；功能在现有UnitSpec中，不加第三subject，不扩模型词表。当前采用原Meltdown→Fusion同样的“条件性构筑机制关系”口径，不是所有未来用途全局不能共存。

**仍应供Astra复核的语义边界：** public Resource(field/hand)进入真实数值图，并提供到卡节点的边；但它没有face-up/effect-enabled/negated位。自由文字visible_state改成“active”或“negated”不会改变图张量。此次没有声称实际场上Macro已生效，也没有标当前readiness；这一条件性结构标签是否与用户设计、模型可见信息完全一致，应独立复核，不能把条件散文当已编码状态。

当前每个新缺类只来自一个来源组。素材缺口与条件性关系是否有足够代表性，不能由“154格全有了”自动证明。

### 6.3 防泄漏、冻结与真实执行

- 新两源别名归一Main/Extra近重复检查通过6750个旧配置及103722副replay，含全部已消费001/002评分来源。
- 来源有真实HTML、日期收据、完整映射/卡文，字典无缺失。没有移动Side补Main，也没有人为改成只差1–2卡来伪造新来源。
- 标注者和独审未读新预测；完整审查上下文及每spec digest在预测前绑定冻结。
- 新实际prepare3入3出；已知标签撤回、迁移、合并均0；全test，其余分区0；没有注入人工功能seed或gold轴。
- 新补例于2026-11-14T10:30:05.158014Z到10:30:10.834142Z按原选定权重、原校准、原确定性设置推理，退出0。
- 累计入口不重新推理旧样本：核验两组件的冻结、原记录、原预测、同一model/training dataset/calibration/protocol、来源不重复和原评估一致，然后原样联合全部记录重计分。没有按表现删旧例或改旧标签；001失效与retrospective纠正源不混入。
- 输入预测JSON序列化后，轴列表遍历顺序会使matching诊断整数索引排列不同。累计验证仅对轴对象列表顺序及该诊断索引作排列等价；所有scalar与其余完整预测对象逐值相同。没有借此忽略真实指标变化。

### 6.4 43.043%到底是什么

累计29条/10组完整18头的分数：

| 输出层 | 固定18来源/坐标/类别均衡macro F1 |
| --- | ---: |
| raw | 0.39847215127791763 = 39.8472151278% |
| calibrated | 0.39847215127791763 = 39.8472151278% |
| applied | 0.4304308095401262 = 43.0430809540% |

每个输出坐标先让有该标签的来源组等权形成混淆矩阵；二元正负类或多分类各类F1等权；多坐标任务再等权平均坐标；最终18任务等权。缺失预测进入固定已知真值分母，不把未回答剔掉。每个坐标须覆盖所有类，否则完整主分null。

raw是原概率/类别结果；calibrated用原冻结校准；applied再按原应用/拒判政策处理。请审查具体校准/应用代码解释分层，不把43%称为准确率或胜率。最终验证另独立核过18个任务F1的算术均值精确匹配主分。

源码：`workflow_v3.py:210–251,47–55`、`metrics.py:102–113`；scope见 `ASSESSMENT_PROTOCOL.learned18.v3.json`。

### 6.5 模型当前真实暴露的错误

- 新缺素材generic0，原模型正类概率 **0.891635000705719**，仍高概率判正，已如实计错。
- Macro/Veiler局部pairs正类 **0.005329031962901354**、support正类 **0.023972321301698685**、conflict正类 **0.8525534868240356**，三个关系方向判对。
- 完整灵术师卡文fusion_summon正类 **0.7638031840324402**；once_per_turn正类仅 **0.09682571887969971**，后者亦暴露错误。
- 原9个已审轴情境自然候选仍只命中1、漏8。6个有轴真值来源组均衡后的candidate recall **8.333333333%**；这不是简单1/9的11.11%，因为同源情境等权合组。
- raw source-macro IoU **0.007142857142857143**；applied **0.0028735632183908046**。
- `candidate_mapped_truth=9`表示显式真值映射/缺失占位可关联，**不表示9个自然候选命中**；missed_truth=8须同时读。曾存在误读风险，已在报告澄清。
- 29条都是静态情境，无实际visible_state；state_readiness为not_applicable，known=answered=0、指标null。没有通过本轮证明当前对局执行/规则状态预测能力。

## 7. 当前真实调用链与应读的代码

### 7.1 原训练/开发/校准

`Start-Axis-Training.cmd` / `scripts/axis-generic-training.ps1`
→ `training/axis_generic/automatic_v3.py`
→ 冻结b19配置、准备/就绪/校准来源保留
→ `prepare_v3.py` → `semantics.build_analysis_graph` / `axis_candidates`
→ `train_v3.py` → `RoleTrainer` / `graph_training.train_accumulated`
→ 每轮 `predict_saved` → `assessment.assess_records` → `selection_score`
→ best-development固定后，独立校准组拟合 → test及retrospective评估。

### 7.2 训练结束后的恢复

`-PostprocessOnly` / `postprocess_v3.py`
→ 原best的inference模式加载、原训练/模型绑定
→ 按原seed和确定性预测与校准/评估
→ exact matching修复后的完整轴计分
→ complete状态、summary、events及report。

### 7.3 新独立测试与累计

`python -B -m training.axis_generic.independent_coverage_v1 --config ... --prepare`
→ 完整审查/回执/来源novelty/实际数量/词表校验
→ 原准备链；仅外部瞬态debug note适配
→ 冻结真实分片、类别覆盖与审查绑定。

`... --evaluate`
→ 原best、原校准、原训练绑定、原确定性
→ `workflow_v3.predict_records` / `train_v3.predict_saved`
→ 正常自然候选；原始预测绑定新records
→ `workflow_v3.evaluate`，raw/calibrated/applied分层，固定18与规则状态分列。

`python -B -m training.axis_generic.coverage_aggregate_v1 --config ...`
→ 校验完整有效组件，无筛选/重标
→ 原记录及原预测全量联合
→ 同一固定18评价函数，不加载模型、不产生新预测。

关键文件：
- `src/ygo_kito/multifactor/{contracts,semantics,axis_candidates,functional_units,conditions,task_queries,graph_network,graph_training,training,calibration,metrics}.py`
- `training/axis_generic/{full18_sources,prepare_v3,readiness_v3,automatic_v3,train_v3,assessment,workflow_v3,postprocess_v3,independent_coverage_v1,coverage_aggregate_v1}.py`
- `training/axis_generic/full18_annotations.json`
- `training/axis_generic/ASSESSMENT_PROTOCOL.learned18.v3.json`

## 8. 交付状态、保护与测试边界

003的四个完成标志全true：新prepare冻结、新补例评估退出0、累计评估退出0、覆盖与原训练成果保护核实。

58项定向软件回归通过，覆盖外部端点、累计真实CLI、绑定/重复来源/篡改拒绝、固定18、精确匹配及旧workflow。此前Dante真实注记适配有13项专门等价核验。它们证明对应工程行为，不能替代模型语义/泛化或原生对局验收；没有声称全仓/native CI通过。

原automatic33个结果文件的完整SHA/大小/mtime、621个checkpoint文件元数据、latest/best及600步游标未变。003正常推理得到同一原model_id。002→003没有改模型核心语义、词表或权重；此前metrics.py的计分修复应单独算工程改动，不应描述为所有源码自训练起从未改变。

当前识别模型绑定：
- model_id：`a1498432eff97a58f9f4621ea3380cf7f8767984344809abaeb89b8e46ad4fc5`
- 原training dataset_id：`9dd3466d5dd8ce6584321967e1a265c3d5c732ed5f5440ca48e29b7a1ec82083`
- 原calibration_id：`3a3b8c2a721e3fd4e8906b52e24d93242966b3c085627a0bf28adf776fea03dc`
- 003累计records_id：`c1a7e1429088ee6415390d224664a1ccf603ca6b8c571ee46873f98454e71fba`
- 003固定18protocol_id：`0d3bd16323d8759c1c6b5206d15faf56f7d04d83e7e84a6aaf36dc95874dad85`

当前报告：
- `docs/reports/2026-11-14-axis-generic-postprocess-repair.md`
- `docs/reports/2026-11-14-axis-independent-boundary-correction.md`
- `docs/reports/2026-11-14-axis-independent-coverage-completion.md`
- 旧 `docs/reports/2026-11-14-axis-independent-coverage.md` 已失效，不可当有效成绩引用。

003首选证据：
- `result-index.json`、`verification-final.json`、`preservation-verification.json`
- `fresh-addendum/{review-specs,coverage-review,source-records,source-novelty,frozen,coverage,predictions,assessment,summary,state}.json`
- `fresh-addendum/prepared/dataset.json`、真实test gzip、prepare/evaluation.log
- `audit-staging/fresh003-independent-boundary-approval.json` 与 `fresh003-independent-boundary-review.md`
- `community-staging/mapped-neuron-decks-v3-fresh-negatives.json`、完整卡文、官方HTML/收据
- `cumulative-test/{component-manifest,records,predictions,coverage,assessment,summary}.json`
- `aggregate-config.json`、`aggregate.log`、`regression-final.log`

002关键纠正证据：
- `audit-staging/axis-boundary-reaudit.json`、matrix.tsv及md
- `001-normal-entry-pair-retraction.json`
- `corrected-001-final-independent-boundary-approval.json`
- `fresh-002-v7-independent-boundary-approval.json`
- `semantic-notes-adapter-readonly-review.json`
- 最终 `corrected-001-final/` 与 `fresh-holdout/`，不要用superseded中间目录。

## 9. 请 Astra 独立回答的待核查问题

### A. 目标与输入是否相配

1. 原设计到底要求“给定单位后分类”，还是“只给完整牌表/卡效，自主发现最小功能链/轴并分类”，或两服务分别成立？当前训练、开发、自然候选测试有没有把它们混成同一能力？
2. 人工完整member/function seed在训练/开发输入中与标签重合多少？它是允许的外部事实、捷径、目标提示还是实际评测泄漏？请沿tensor/候选/标签映射证明，不要只按字段名判定。
3. 原34条与新29条没有人工seed，训练/开发有辅助。这种输入分布差异能否解释具体错误？还缺什么有区分力的只读分析/受控测试，才可量化贡献？
4. 精确unit的“选入成员/份数”与整副牌可用库存是否在真实网络查询中清晰区分？墓守素材缺口generic高概率判正，究竟是未学会、表示不足、标签边界还是别的原因？
5. 泛用性、最小性、closed/conditional、receiver compatibility、readiness是否在标签和heads里保持原定义，还是被多个近义输出重复或相互矛盾监督？

### B. 候选与语义覆盖

6. 轴候选1/9命中：瓶颈主要在候选生成、效果词表/字典解析、必要依赖/数量闭包、模型成员选择，还是审阅真值边界？请逐条对照9个情境，而不是只用总F1归因。
7. 关键条件、费用、效果、召唤手续、次数、规则动作、额外/资源与OR分支，在图中保留到什么程度？哪些只剩残余文字或resource_other，不能支持当前标签/推理？
8. Macro/Veiler条件性机制关系在没有faceup/enabled特征时，是否符合用户要的关系服务？如何划清结构冲突与当前局面阻断？不应把现有盲审认可当不可反驳结论。
9. 原训练里TourGuide/Aleister共享Normal的关系监督，与后来撤回的Raiden/Lonefire缺少两行为绑定是否同类问题？当前只纠正了新测试，没有回溯重训原权重。请核查其影响范围，不要直接把训练先例当正确定义。

### C. 数据、损失与指标

10. 63个receiver上重复模板的2709行、录像弱查询、历史来源分组，真实独立概念多样性有多大？来源组去重是否足够，机制家族/人工模板跨分区是否仍会让开发过于容易？
11. 弱标签尤其负类、规模、泛用/closed、单元/轴，是否有系统性错误？应复核哪些高影响标签族，不能由此次“全覆盖”宣称其余全真。
12. 18头联合损失、来源/证据权重与重建辅助目标是否符合用户要学习的内容？具体哪些实际梯度在更新，哪些配置虽存在但未生效？不要把对局能力归给属性重建。
13. 开发accuracy的坐标/类别不平衡，人工seed、预指定问题、自然候选召回，分别怎样影响92%？目前没有同分布、同输入、同指标的对照，哪些归因只能是推测？
14. 新测试154/154类齐全但每补类仅一来源，29条定向弱情境是否足以支持可靠能力判断？完整F1能用来发现错误，但代表性、独立性和不确定性应如何准确表述？
15. raw/calibrated/applied政策是否正确，未知/拒判、缺轴、类别覆盖、source均衡和axis匹配是否有其他会掩盖失败或制造错误比较的问题？

### D. 希望得到的审查产出

请把发现分成：
- 已证实的问题及其具体输入→实现→输出因果链；
- 仍是推测的解释及最小区分证据；
- 原设计本身需要用户决定的语义问题；
- 在保持用户授权边界内可执行的下一步，以及哪些需要另行授权。

优先级按是否改变核心结论和返工成本排序。不要把“提出另一套架构”当作核查完成，也不要只列无限谨慎条件；如果现有证据足够否定某结论，就直接说明。当前尚无证据可以把开发92%或测试43%包装成可靠自主认知能力，也没有证据支持只凭分差就断言唯一根因。
