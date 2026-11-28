# 构筑评分与扣分

版本：2026-11-11。规范公式、损失结算和未知边界；不记执行进度。流程见 [S0—S6](construction-workflow.md)，数据字段见 [接口](model-interfaces.md)。

## 3 固定政策与唯一分值单位

评分器版本为 `construction-quality-evaluation-v4-functional-log2`，准入版本为 `construction-before-cb-v3`。旧七项百分制及旧准入版本不再作为现行设计。

| 政策项 | 确定采用的含义 |
| --- | --- |
| 正分函数 | `h(x)=log2(1+x)`；基础权重为 1，保留原始功能分，不压到 100 |
| 同名折算 | legacy/v4–v5：Main 首张 1、追加每张 0.9；Extra 首张 1、追加每张 0.8。`v11p` 启用阶梯 `copy_discount`（`§10.4`）：Main `[1.0, 0.75, 0.50]`、Extra `[1.0, 0.45, 0.05]`；零张为 0 |
| 普通 Main 用途 | `x=40E/N`，N 为当前候选实际 Main 张数 |
| 具体调用用途 | 经可信关系支持的具体功能使用 `x=E`，不把整张可检索卡的所有功能改为调用型 |
| 主题 | 由原任务、明确功能及主题卡真实配合归纳；默认基础 100%，主要目标额外 +100%、次要目标额外 +50%，同一处理取高档 |
| Side 方向 | 宿主固定方向及权重，总和为 1；采用原设计的先手、后手各 1/2，除非任务已有明确不同设置 |
| 评价范围 | 常驻功能、相关自身条件、显式共同要求、强制影响、泛用用途和 Side 均按本任务适用范围完成 |
| 指定参考 | `pass.mode=reference_ratio`，`minimum_reference_ratio=0.8`；参考与候选使用同一评价器、政策和任务口径 |
| 无指定参考 | `pass.mode=none` 显式表示不适用相对门槛；仍检查政策、完整性及原任务硬条件 |
| 数值精度 | 内部计算与比较不先四舍五入；格式化仅用于展示；不得用显示舍入降低 80% 门槛 |

政策结构继续由 `construction_progress.quality_policy` 校验，评价配置继续由 `construction_quality.quality_config` 校验。新版本移除 `targets/default_target` 饱和评分、七项权重、分区分配、固定卡位罚分和 `structure_accepted` 对旧结构的批准开关。新版本的算法含义由版本及配置确定，不保留“接受旧七项结构才能过关”的遗留条件。

新政策保留 `version`、`source`、`quality`、`pass` 和确有原任务依据的 `metrics`。`quality` 包含 `evaluator_version`、`function_dictionary_version`、`theme_rules`、`side_directions`、`required_scope`。`pass` 在相对模式中保存参考身份、牌表绑定与比例，在无参考模式中不要求虚造一个阈值。参考 Evaluation 保存于同一 construction_progress 的 `reference_evaluation`，作为 gate 的显式输入；不放入政策本身，避免“参考结果绑定政策、政策又包含参考结果”的循环绑定。旧百分制指标路径不能机械搬到 log2 单位；只有单位和含义未变的原任务必要指标可以保留。

政策缺失与显式无参考不同。前者仍返回 `quality_policy_unconfigured`；后者是完整配置中的一种正常模式。2207、2210 读取各自已经指定的参考，2610 自主主题不套另一主题的参考。需要的主题规则尚未实现时报告具体配置缺口，不能以零加成代替；通用无主题任务则显式采用空主题规则集。

正式时期评价从锁定内核登记和对应 Lua 回调取得功能、条件、资源及次数。候选与参考使用相同来源和静态规范化版本。来源被占用的副本与牌组内的对象分开分配。同一处理和共享次数的等价触发保留多种触发条件，按原功能口径计一次。

定向功能使用实际选择谓词和候选库存，随机功能保留每次处理的数量及随机条件。条件用途可以依赖对方事件，构筑计算牌表的投入和配套能力。实际事件是否发生、动态盘面和随机结果由内核在具体用途中裁定。尚未从规则确认的必要功能、完整条件或限制保留对应缺口。

融合的库存判断调用原登记的素材资格谓词及锁定内核所用的融合手续。素材按实际副本分配，允许同一副本具备不同区域的资格。一次分配内，素材和额外对象需要不同副本。已证的素材组合进入显式共同用途的库存检查。替代选项各自保留；使用未查的配方才能共同成立时，该共同用途保持未决。

## 5 正分和三次修正

### 5.1 投入与分通道聚合

同名组的折算函数（未显式传入 `copy_discount` 的 legacy/v4–v5 口径；`v11p` 阶梯折算见 `§10.4`）为：

```text
E_main(0)=0；E_main(n)=1+0.9(n−1)，n≥1
E_extra(0)=0；E_extra(n)=1+0.8(n−1)，n≥1
普通 Main：x=40E/N
受支持的具体调用用途：x=E
Q_f(X)=log2(1+X_f,base)+Σ_t α_t log2(1+X_f,t)
```

K 始终是整数实体数量。E 是投入价值，不能作为材料、成本、次数或库存容量。同名硬一次的三张 Main 配置仍为 E=2.8；次数约束作用于明确的共同 use。

对每种一致事实补全，在同一计分功能中先合并不重复的有效来源，再分别计算基础和主题通道。单一不可分条件的可用性为 0 或 1；未知保留不同补全，不取 0.5。完整六份代价不能支付时，该模式输入为零，不取 5/6。若存在真正独立可用的三份模式，保留它支持的贡献；若高档模式没有单独获得增量分，就不虚构一笔“失去高档”的罚分。

同名折扣按有效来源集合的数量结算。可互换副本重新排列不改变 E；调用型第三张确认无用途时，从 E(3) 变成 E(2)，不因它在输入列表的位置不同而撤销不同权重。同一同名来源组、同一功能只能有一种经宿主确定的计量模式；不能把同一份投入拆成普通与调用两份。不同真实功能可以有不同模式。

Side 的同名增量按常驻与换入来源的合并数量计算，不能另起首张。资源与支持判断影响有效来源后，重新计算对应组的输入；不要把解析节点的数量当作副本数。

基础和主题分别使用 log2。增加有效非主题来源只增加基础输入，不进入主题分母，也不稀释原有主题投入。若新增 Main 卡改变 N，则全部普通 Main 通道按新 N 重算，这是配置变化本身。

### 5.2 主题与目标自动加权

明确功能目标优先；没有明确功能目标时，从主题卡的真实配合归纳核心机制和直接配套。宿主依据固定任务、完整环境卡池、公开主题事实及效果关系生成规则；候选不能自报权重、主次或加分标签。默认基础权重100%，主要目标额外+100%，次要目标额外+50%，对应公式增量1、0.5。这两个数值是已采用的工程默认值，不记作用户逐数指定。

同一处理同时承担主次作用时取主要档，不按配合条数累加；重复接收方或重复证据不能制造新分。卡名、系列号、频率本身不加分。其他主题不继承珠泪专用规则；显式普通无主题任务使用空规则。旧有明确独立主题规则可兼容，但须同批固定、真实独立且不重复计同一主次作用。

直接配合按卡文和牌表检查区域、所有方、原因、对象、完整代价、素材、次数和适用限制。融合效果只连到素材要求与牌表相容的融合怪兽。效果送墓与作为代价送墓分别核对；检索与被检索卡的堆墓功能分别归属。随机送墓仅提供有机会命中的配合。水仙女人鱼②取自己场上一只怪兽为对象。处理时特殊召唤成功才会把仍有效的原对象送墓，两项处理视为同时。构筑判断此配合时，特殊召唤的怪兽与送墓对象要能由不同实体满足。具体局面和动作次序交给基础 CB。

基础功能成立而主题配套不成立，只撤销相应加权投入；功能本身失效则撤销其基础及相关通道。主要/次要的准备方、接收方及必要对象须满足同一换备情境的真实区域容量。未采用的可选限制不污染全局；已采用的限制撤回受损配合。

### 5.3 同一个 V 计算 P、V1、V2、S

V 对规范化后的输入应用上一节 Q，并按Side 节结算 Side。P、V1、V2、S 使用完全相同的 V、实际牌表、N、同名折扣、主题和方向权重。

| 阶段 | 输入变化 | 解释差值 |
| --- | --- | --- |
| P | 当前真实配置及宿主认可功能在相关配套成立时的潜在输入 | 仅作为解释起点，不包含参考牌表的缺席功能 |
| V1 | 检查对象、区域、事件、完整成本、完整素材及自身条件 | D1=P−V1 |
| V2 | 检查显式共同用途的整数资源、次数、顺序和限制 | D2=V1−V2 |
| S | 施加与已计用途绑定、尚未结算的强制负面影响 | D3=V2−S |

以最终输入直接计算 S；差值仅用于解释 `P−S=D1+D2+D3`。先算 S 再减差值属于重复扣分。原始 E、主题权重和旧百分比都不能直接当作损失金额。

数值结算以“阶段、功能家族、通道、情境”汇总前后输入。相同收益受多个原因影响时合并原因与来源集合再重算；多个原因不能分别从原 P 计算一次罚金。不同真实功能即便因同一个缺件失效，仍分别体现其损失。同一功能有组件外来源时，金额必须连同全部来源计算。

三次修正是事实结算顺序，不是三段行动模拟。若同一损害已经在 V1 或 V2 体现，后续只追加原因，新增金额为零。多个条件共同缺失时，单独修复一项可能恢复零分；反馈应列共同修复组，而不把每个原因的反事实收益相加。

参考算例直接承接附件：三个通道由 (4,3,2) 变成 (3,2,1)，损失约 1.321928；并非基础和两项主题相加扣 3。三张同名 Main 对应三个 2.8 通道，潜在分约 5.777998；仅两项主题失效时保留基础约 1.925999。

## 6 条件 资源与强制影响

### 6.1 自身条件和替代路径

库存检查继续复用 `InventoryDependencies`，保留完整区域/对象谓词、效果来源和未覆盖信息。按2026-11-10用户最新纠正，实体库存用于静态配置、资源转换和配套判断；不要求提供或证明当前已到手、在场、入墓。阶段、触发事件、卡的发动和规则动作描述能力的适用范围。已知适用范围直接进入评分。完整代价、数量、素材、次数、自肃和必要配套仍检查。卡文中的必要对象或代价尚未读懂时，在原效果或选项记录一次缺口。

素材使用完整谓词和不同实体的联合匹配，不能只按类型计数。一次动作的全部代价必须在同一分支里可支付。`all` 保持全部要求；`any` 保持逐分支合法替代。不同分支不能各拿一部分资源拼出不存在的可行方案。

沿用现有有界递归和整数匹配。只问单一用途能否成立时，找到一份已确认的完整分配即可停止。没有确认解时保留会影响评分的未知条件。共同用途和换备容量确实依赖分配时，继续保留所需的备选分配并回溯。先约束较紧的需求，尝试完整分配；每个替代分支持有独立资源状态，失败时恢复。不得把贪心失败当作无解；预算耗尽返回 unknown，不能通过启用另一个外部求解器规避边界。不额外引入 SMT 或第二套规划器。

静态配套关系保留通常召唤、特殊召唤手续、其他效果和替代入口；未找到适配入口不等于没有入口。不能先从具体当前状态搜索路线，再以没有见证为由否定配置能力。真正的循环配套、资源争用和必需功能仍按已声明范围检查，具体起点与操作路线验证属于基础CB。

### 6.2 显式共同用途

联合检查限于一次效果的完整处理及宿主显式声明的 `joint_required`。两张卡的效果能配合时，各自检查其投入、代价和素材。静态共同用途保留明确写入的资源、次数和先后约束。

资源记录至少包含实体/池、区域、数量、consume/presence、占用或保留范围、可重用条件、转移来源与生效范围。次数键区分卡名、效果、单卡及回合/阶段作用域。只在已支持的回收或转移条件下复用实体，不因为名称相同便判定两次消耗，也不因同一张卡换了区域便无条件当作新实体。

共享实体、次数、限制、受损收益相交的用途形成局部组件，统一检查，避免把三对冲突当成三笔罚款。组件只解决原来的 all/any 要求：all 失败撤销依赖共同成立的收益，any 有合法分支则保留。不得临时改成“选最好一项”来满足原本要求共同完成的任务。

两个替代通召入口各自保留配置价值；明确要求同一范围内两次通召时才检查通召容量。A 检索 B 与 C 从卡组送墓 B 作为替代入口可以共用一张 B；若原接续要求先取走 B 再从卡组取 B，则需要第二份、合法返回或其他匹配对象。受损的是具体接续支撑，不是 C 在所有范围中的功能。

### 6.3 强制影响与定价边界

正面收益和必然伴随的处理共用同一个 use。强制影响只有同时满足以下条件才改变 S：来源属于当前候选；该用途在当前情境取得收益或被原任务要求采用；影响作用于同一范围的已计收益；损害尚未结算。

先按候选库存、用途范围和实际问题过滤 `harmful` 等宿主事实，再展开影响。某张未投入卡的负面事实、其他方向的限制、未计入且未被要求采用的可选副作用均不扣当前候选。

发动后限制和整回合限制分开。依据声明的先后约束判断冲突。单项用途遇到有例外的限制时，先按限制筛选对象，再确认有一组完整合法的分配。会改变评分、Side 容量或共同用途的对象选择继续单独核对。卡文或已声明约束有缺口时保留 unknown。强制改变送墓去向、清空资源或消耗另一用途唯一需要的资源，应定位受影响的具体来源与通道；若它同时带来真实独立主题收益，按原规则保留该收益。

LP、手牌等费用先检查可支付性、事件和已计用途争用。没有固定资源效用时，其他独立负担只记 `unpriced_effect`，不发明“弃一张扣一分”一类价格。该标记不阻止已定义功能目标下的完整评价，也不声称已经计入所有资源偏好。

不设置超 40 张、空 Extra、必要伴生、同名 HOPT、未分轴卡位或接近 100 的附加罚款。无功能 Main 卡的浓度影响已进入 N；无害、无独立功能、未挤占已计用途的 Extra 填充可以保持同分。不同收益的真实损失继续累计，不设置掩盖后续缺陷的全局罚分上限。

## 7 Side 的完整情境增量

R 是未换入时的常驻 Main/Extra 有效投入。对每个固定方向 d，X_d 是在该方向的相关换入用途下，重新核对来源、配套、资源和限制后的全部相关有效投入。

```text
Side_d = Σ_f [Q_f(X_f,d) − Q_f(R_f)]
S = Σ_f Q_f(R_f) + Σ_d π_d Side_d
当 Σ_d π_d=1 时，同一组事实下 S = Σ_d π_d Σ_f Q_f(X_f,d)
```

R+Y 只是常驻功能保持不变时的特例。Side 恢复常驻功能时，恢复量进入 X；被计入的换入用途必然损害常驻功能时，损害也进入 X。增量可以为负，不得截成零。解释中的常驻结果 R 保持原义，不能把方向内损害反写成第一局常驻缺陷。

Side 不能支持 R 的必要条件。计算 X 时建立隔离的方向情境，将所选用途的 Side 来源按卡片类型投影到允许的目标区域，并保留 `origin=side`；不要把 Side 资源塞进常驻资源池。静态检查组合依赖、区域类型、同名限制和可换入数量容量，不要求具体换出名单，也不宣称已经生成合法换后牌表。当前任务区域容量为零时，不假装可以在保持该区张数的换备中增加该区卡。

普通 Side Main 用途仍使用当前 N；不把 Main+Side 的张数作为虚拟 N。常驻同名 n 张、相关 Side m 张的新增折算为 `E(n+m)−E(n)`。恢复与失效后统一重算有效来源和各通道，不能在每个方向、每个问题或每条证明里重新领取首张奖励。

方向内的真实替代工具仍按配置用途处理，仅显式共同要求联合检查；不能将互斥模式拼成一项共同收益。一个效果应对多个同义问题不增加基础功能数。方向由宿主固定，候选不能只选自己最有利的方向来平均。

允许空 Side 的任务仍输出“已评价、增量为零”；证据未接通是 unknown 或 deferred，不得伪装为空 Side。任务明确不适用 Side 时记录 not_applicable，所有候选和参考使用相同范围。

## 8 相关未知与结果完整性

设 Ω 为与已知事实、分支互斥、共享资源和用途范围一致的补全集。每个 ω 内完整计算 P(ω)、V1(ω)、V2(ω)、S(ω)；最后分别求各结果的界。不能使用 lower−lower、upper−upper，也不能把独立求出的 D1/D2/D3 极值相加来代替 S 的区间。

相同未知事实共享同一个标识，基础、主题、Side、强制影响和候选/参考比较不能给它互相矛盾的取值。简单独立单调情形可以直接按输入界求值；出现相互影响时，按局部约束组件处理。数值计算仍汇总同一功能的全部来源。

未知条件超过现有精算范围（16 个）时，正式评分与预览都返回保守外界及 `bound_kind=conservative`，并保留未定的事实。精算范围内的计算仍可分片续算。若效果语义尚未识别，连有限潜在功能上界也没有依据，则 upper 为缺失并标明 `unknown_scope`，不用“每张最多若干分”补造界。外界可以用于保守排除，不能据此宣布最优或完整。卡效或规则覆盖已有明确缺口时，保存诊断和保守界，停止为该候选继续枚举未知条件。候选覆盖缺口先交给构筑流程处理，参考比较仍使用相同评分口径。

`unknown` 是本次静态范围内语义未确认或完整资料尚未被正确消费；`deferred` 是应评但本轮没评；`not_applicable` 必须来自任务范围。完整性检查覆盖规定的语义与硬条件，不由分数端点是否相等决定。当前手卡、场上状态、具体堆墓结果、对方当前对象和实际操作序列不属于构筑输入要求，不能因未提供这些状态而阻断计分或完整性。已定义为只记录的 unpriced_effect 也不被重新变成未知币值门槛。

候选与参考相对判断使用同一口径的 `Δ=S_candidate−0.8 S_reference`。能够共享未知事实时联合计算 Δ；没有共享约束信息时，`[L_c−0.8U_r, U_c−0.8L_r]` 是保守外界。下界≥0 表示分数条件已满足，上界<0 表示已确认低于门槛，其余待补信息；任一必要界缺失则相应结论保持未定。分数条件已满足不代替完整静态阶段。
## 9 Side 分、召唤路线与死位惩罚（v10）

本节记录 v10 政策增补，不改变 P、V1、V2 的既有定义；政策键为 `side_scoring`、`side_weight`、`dead_penalty`，均须显式给出，缺省不推断。

### 9.1 Side 逐卡计分

Side 按每个实卡副本计分，基本分为 1：

| 条件 | 分值 |
| --- | --- |
| 至少一个效果可在 Main+Extra+Side 既有配套下成立，或具备阻抗 | 基本分 1.0 |
| 全部已识别效果都可适用 | 额外 +30% |
| 具备硬/软阻抗且无自身负面效果 | 额外 +30% |
| 既无阻抗也无法与主卡配合 | −200% |
| 未读或未解析 | 记基本分 1.0，不按负面处理 |

阻抗口径与常驻评价共用 `interruption_class`：硬阻抗（无效/禁止/封锁、效果替换或夺取）与软阻抗（破坏、除外、弹手/回卡组、翻面、控制权、丢弃/削手、解放、攻击力降低或攻击无效）分别判定；抽卡、检索、回收、召唤等属收益，不算阻抗，只通过“效果可适用”取得基本分。自身负面指支付 LP、自毁、自我限制；亏卡暂不计入负面。Side 分乘以 `side_weight` 后计入 S，`side_weight` 取 0.75。

### 9.2 死位惩罚

死位指账本中 `proven_no_contribution` 的 Main/Extra 实卡副本，按张数 D 采用两段式：

- D=1…5：逐张递增，依次扣 1.0、2.5、4.5、7.0、10.0；
- D≥6：直接扣 40.0。

Side 中的未决不影响死位计数；Side 分与死位惩罚分别计算后并入 S。

### 9.3 召唤路线与素材贡献

召唤路线由原生 stock 与锁定 Lua 生成，覆盖融合（含 `EFFECT_FUSION_SUBSTITUTE` 代用素材）、同调、超量、连接、仪式、灵摆与上级召唤。规则：

- 线路成立时，仅对其自身功能并非已证无贡献的卡生成 `route:<kind>:<code>` 功能用途并计入 P/V1；自身全部已评效果已确认 `missing` 或已评估无效果通常怪兽（`proven_no_contribution`）的终端既不获得 `route:*` 免费正分，也不会凭自身可召唤路线豁免死位惩罚；
- 原生召唤 stock 枚举（`construction_summon_stock.lua`）与 DAG 入场分组（`wire_extra_proc_group`）优先保留 Main 怪兽素材组合（并为非纯净/攀升 Link 保留双备选分支），防止额外卡组组合挤占 64 项上限或单一共享格子造成通用连接怪兽入场假死；`credit_route_materials` 仅对实际服务于“非死位”且“纯额外递进路线”的可召唤额外踏板卡（如先出超量再叠放《天霆号 阿宙斯》）及有效路线的主卡素材赋予 `material_route` 贡献；
- 二段融合支持（`construction_fusion_stock.lua` / `_summon_recipe_assignment`）：原生融合探针暴露额外怪兽的场上与墓地副本，并按 Pass 1（纯 Main + `LOCATION_EXTRA`）、Pass 2a（一阶段已成立的额外融合怪兽）与 Pass 2b（其余额外怪兽兜底）分阶段探测；路线可达性（`summon_route_evidence` 不动点）与 DAG 入场（对 `0x04`/`0x10` 来源的额外融合素材要求 `field_entry`）确保未获可召唤路径的额外怪兽不能充当二段融合踏板；
- 上级召唤只为通常召唤可能的 Main 怪兽生成（仪式、融合、同调、超量、连接怪兽排除，灵摆怪兽保留，并尊重“不能通常召唤”的限制）；其证据用于死位与素材贡献，不单独以 `normal_summon` 功能族进入 P/V1，避免重上级召唤牌组的搜索膨胀；祭品为通用代价，不作为具体素材贡献；
- 路线证据只来自原生 stock 与 Lua，不使用卡文文本、卡名或主题分支；证据不足时保持未决，不伪造成立。

## 10 牌组容量边际效用、通常召唤入口与全池通用提取（v11）

本节记录 v11 增补规则，全部基于原生卡表字段、召唤 stock 与锁定 Lua 语义分类，不使用卡名、卡号或主题分支；旧版回归仅在显式配置 `volume_utility` 时启用新容量曲线，未传入时维持既有 $\log_2(1+x)$ 口径以保对照可比。

### 10.1 抽卡、盲堆与盲除的 60% 主卡组容量曲线（`volume_utility`）

以下三类效果族（由 `utility_curve_for_semantics` 从语义字段统一判定）启用分段线性-对数饱和曲线 `deck_volume_utility`：

| 语义类别 | 判定条件 | 说明 |
| --- | --- | --- |
| 抽卡 | `kind == "draw"` 且 `owner in (None, "self", "both")` | 仅自己抽卡或双方抽卡计正收益；仅对方抽卡（如《黄金之雫的神碑》）归入 `unpriced_effects` 且不计分、不挂载主题奖励 |
| 盲堆（卡组顶送墓） | `kind == "send_grave"`、`from_zones` 含 `"deck"` 且 `selection == "random"` | 定向精确堆墓（《愚蠢的埋葬》等 `selection == "targeted"`）继续使用 $\log_2(1+x)$ |
| 盲除（卡组顶除外） | `kind == "banish"`、`from_zones` 含 `"deck"` 且 `selection == "random"` | 含双方卡组顶盲除（如神碑速攻与自我卡组顶盲除）；定向除外继续使用 $\log_2(1+x)$ |

设按 40 张主卡规模折算后的通道等效投入为 $x$（主卡首张 1.0、后续同名 0.9 并乘 $40/N_{\text{main}}$），拐点设为参考主卡数的 60%（默认 `knee_ratio = 0.60`，即 $K = 24.0$）：

$$u_{\text{vol}}(x) = \begin{cases} s \cdot x, & 0 \le x \le K \\ s \cdot K + t \cdot \log_2\bigl(1 + (x - K)\bigr), & x > K \end{cases}$$

默认参数为 `linear_slope = 1.0`（$s=1.0$）、`tail_scale = 0.25`（$t=0.25 < s$）；在 60% 之前收益快速线性累积，越过 60% 后增量收窄为对数慢增长，其余效果种类继续使用传统递减边际 $\log_2(1+x)$。政策键 `volume_utility` 由主机通过 `volume_utility_defaults()` 显式提供，并纳入功能家族定价缓存键。

### 10.2 通常召唤进场容量与不可特召限制区分

`EFFECT_SPSUMMON_CONDITION` 在原生 `monster_rules` 中会标记 `nomi_restricted = true`，但其语义仅限制特殊召唤，并不禁止通常召唤（例如灵魂怪兽《天岩户》）；而不能通常召唤的特殊召唤怪兽由卡表类型位 `TYPE_SPSUMMON`（`0x2000000`）与 `cannot_normal_summon` 共同判定：

- `is_normal_summonable(row, rule)` 仅排除非怪兽、额外卡组怪兽（融合/同调/超量/连接）、仪式怪兽、`TYPE_SPSUMMON` 怪兽以及明确带有 `cannot_normal_summon` 的怪兽；
- 在通常召唤 DAG 入口连线与额外通召供给（`extra_normal_summon_supply`）中，使用 `is_normal_summonable(row, rule)` 而非 `not rule.get("nomi_restricted")`；`nomi_restricted` 仍仅作用于特召路径与灵摆召唤路径；
- 当原生召唤 stock 缺失（例如部分留出资产或最小构筑图）时，按相同 `_NON_NORMAL_SUMMON_TYPES` 回退为可用 Main 怪兽生成通常召唤入口，避免正常通召怪兽的永续干扰/限制效果出现 `capacity_upper = 0`。

### 10.3 全池通用 Lua 提取、代价、对象与召唤解放机制

全池静态提取（`construction_static_rules.py`）按共享 Lua 回调与常量机制统一补齐，覆盖全部脚本而不作单卡特判：

- **代价（Cost）提取**：修正 `Duel.SelectMatchingCard` 实参索引（`args[1]` 过滤函数、`args[3..5]` 为己/彼位置与下限）并按实际支付调用区分 `banish`/`return_deck`/`return_hand`/`release`/`send_grave`；支持 `REASON_COST` 位掩码组合（`REASON_COST|REASON_DISCARD`）、局部句柄别名（`local c=e:GetHandler()`）、`Duel.SelectReleaseGroupCost`/`Ex`、己方 `Duel.DiscardDeck`、动态 `Duel.PayLPCost`；去重键纳入 `subject`，避免同一卡片先送墓自身再丢弃手卡时丢失第二代价；将代价起源区间中的 `spell_trap`/`pzone` 规范化为 `field` 以通过库存需求校验；
- **伴生操作（Derived Ops）**：为 `GetDecktopGroup + Remove` 正确标注 `random=True` 并支持变量张数；补齐伴生敌方转防/表示变更、`Duel.NegateAttack`、敌方回卡组（不与费用重叠、不误把自回当干扰）、己方 `Duel.Draw`（跳过 `CATEGORY_NEGATE`）、以及敌方场地解放；
- **破坏与对象追踪（`_destroy_recipient`）**：沿局部绑定与 `:Filter`/`:GetFirst()`/`:GetNext()` 解包对象；支持 `CHAININFO_TARGET_CARDS` 多对象、`Duel.GetFieldGroup`、战斗对象（`GetAttacker`/`GetAttackTarget`/`GetBattleMonster`、`SetTargetCard`）、事件组 `eg` 及选择集合兜底；同一技能同时波及己方与对方时合并为 `both`；
- **主提取分支（`_extract_general_operations`）**：区分目标型 `CATEGORY_DISABLE` + (`EFFECT_DISABLE` 或 `Duel.NegateRelatedChain`) 与纯保护卡，并保留伴生己方送墓/除外；支持双方同堆 `Duel.DiscardDeck`；区分 `ConfirmDecktop + SendtoHand` 的检索与 `REASON_RULE`/`REASON_EFFECT` 盲堆；支持 `GetDecktopGroup + Duel.Overlay` 超量素材吸取、`Duel.Draw` 目标玩家追踪与 `N - GetFieldGroupCount`（`quantity_binding="draw_until"`）、伴生自由选发与自跳特召不因 `own_sel` 被遮蔽；区分卡组顶盲除与自身自回卡组，并补齐 `Duel.Release`、`Duel.NegateAttack`、`Duel.SynchroSummon`、`Duel.XyzSummon`、`Duel.Equip`（敌方控制权 vs 自身装备）、非灵摆区 `Duel.MoveToField`、延后 `RegisterEffect` 封锁与纯增益效用分类；
- **召唤解放（`_summon_release_record`）**：联合扫描 `operation`/`target`/`condition` 回调，在 `Duel.Release` 配对 `1-tp` 或 `s == 0 & o == LOCATION_MZONE` 选场解放怪兽的召唤手续（`SelectTribute`/`SelectMatchingCard`/`SelectReleaseGroup` 等）中记录敌方解放，不误收仅解放己方的普通上级召唤手续。

### 10.4 阶梯式同名折算（`copy_discount`，`v11p`）

针对全池评分中线性后续折算（legacy Main `0.9`、Extra `0.8`）仍易诱发额外卡组 3 同名刷分的问题，`v11p` 通过 `copy_discount_defaults()`（版本 `COPY_DISCOUNT_VERSION = "construction-copy-discount-v1"`）显式配置阶梯式边际折算权重，缺省未传入时仍保持既有 legacy 折算以维持历史回归可比：

| 区域 | 边际权重 `[第1张, 第2张, 第3张]` | 累计等效投入 `E(1) / E(2) / E(3)` | 校准目的 |
| --- | --- | --- | --- |
| Main Deck | `[1.0, 0.75, 0.50]` | `1.00 / 1.75 / 2.25` | 加重主卡同名递减边际（对比 legacy `1.00 / 1.90 / 2.80`） |
| Extra Deck | `[1.0, 0.45, 0.05]` | `1.00 / 1.45 / 1.50` | 保持第 2 张核心主题额外价值的同时，使投入第 3 张同名主题额外卡的价值严格低于投入第 1 张系统外泛用或配合额外卡 |

该配置通过统一辅助函数 `_copy_increments` 同步作用于 `_price_family`（含普通 Main `40/N` 折算与 `volume_utility` 输入）、`_interruption_B`（阻抗加分 tier1/tier2）、可互换副本排位以及 Side 合并口径 `E(n+m)−E(n)`，并纳入 `_functional_inputs` 的 `pricing` 定价缓存键以防止策略间缓存串扰；所有合法配置须满足 `1.0 == w1 >= w2 >= w3 >= 0.0`（共 3 项有限浮点数，不含单卡名称/ID 硬编码）。

## 11 库级审计、失败关闭安全阀与未来卡入库

为避免静态规则提取只针对少数样板卡修补或在新卡加入后静默漏算，全库静态审计工具 [`scripts/audit_static_rules.py`](file:///N:/YGO-Kito/worktrees/ygo-construction/_publish_20261030/scripts/audit_static_rules.py) 在运行时直接扫描引擎脚本目录（而非仅读取某单一时期卡池子集），并配合评分账本的失败关闭安全阀与机制级工作清单闭环运转。

### 11.1 未来卡与全库入库流程

```
新增脚本 (c<id>.lua) ─▶ 运行库级审计 (audit_static_rules.py)
                              │
                              ├─ 不在当前期间 DB ─▶ pending_period_db（绝不静默丢弃；评分侧失败关闭）
                              │
                              └─ 在当前期间 DB ───▶ static_rule_specs 评估
                                                        ├─ 已覆盖：function / continuous_utility / summon_* / restriction / activation_*
                                                        └─ 仍为 unknown ─▶ 按真实回调 AST 调用聚类
                                                                              ├─ open:<api> ─▶ 补共享 Lua/常量机制 + 正反例单测 ─▶ 重跑审计
                                                                              └─ 显式机制白名单（动态 CopyEffect / GetOperation 等）─▶ 保持 fail-closed
```

1. **目录枚举与 `pending_period_db` 分流**：`script_inventory` 枚举脚本目录下全部 `c*.lua`，凡未进入当前时期 `cards.cdb` 的卡片统一记入 `pending_period_db` 并保留样本 ID；一旦时期 DB 更新录入对应卡号，下次审计与构筑评估即自动转为可评并入打分。
2. **失败关闭安全阀（Fail-Closed）**：在 [`normalize_function_uses`](file:///N:/YGO-Kito/worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_layer_flow.py) 中，凡包含 `scope == "card"` 未知静态注册（`has_unknown_reg`）或缺少脚本源码的卡，`coverage` 标记为 `"unknown"`（原因记录 `unknown_static_registration` 或 `native_registration_unavailable`）；在 [`slot_ledger`](file:///N:/YGO-Kito/worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_quality.py) 中，即使其已解析用途全部 `missing`，只要 `coverage != "evaluated"` 就归为 `"undetermined"`，绝不记作 `"proven_no_contribution"` 而触发死位扣分；在 [`side_card_scores`](file:///N:/YGO-Kito/worktrees/ygo-construction/_publish_20261030/src/ygo_kito/construction_quality.py) 中，未读、未知或 `pending_period_db` 的 Side 卡片统一回落为 `"undetermined"` 并按基本分 `1.0` 计价，既不扣 `-200%` 死卡惩罚，也不误发 `+30%` 全适用加分。
3. **禁止单卡特判**：所有机制修复（包括核心库闭包解析、`EFFECT_TYPE_TARGET`、卡片级 `:RegisterEffect`、灵摆/场地延时 `Duel.RegisterEffect`、动态 `Duel.Destroy` 追踪、`Duel.SwapControl`、`Duel.DiscardHand`、`Duel.SendtoExtraP`、`Duel.CreateToken`、阶段跳过/禁除外/强制解放等）均通过共享 AST 与核心常量规则覆盖，并逐项配套正例与反例单元测试。

### 11.2 全库审计实测覆盖（2022-07 时期 DB）

- **脚本与回调规模**：共扫描 `13,572` 个脚本（`evaluable = 13,572`，`pending_period_db = 0`），覆盖 `72,307` 个回调、`36,454` 条 `card` 级注册与 `853` 条非阻塞 `field` 辅助注册，`exception_count = 0`。
- **机制修补前后对照**：`unknown` 卡片级注册由修补前的 **`1,461`** 条降至 **`122`** 条（下降 **`91.6%`**，覆盖率达 **`99.67%`**），`open_worklist_count = 0`。剩余 `122` 条全部归入 5 类机制级白名单（运行时 `:GetOperation`/`:CopyEffect` 动态借效 52 条、不可静态回溯的动态 `Duel.Destroy` 47 条、缺少静态 `operation` 回调的可发动效果 17 条、纯提示/改玩家/自定分岔 `Hint`/`SelectOption`/`ChangeTargetPlayer`/`PayLPCost` 5 条、运行时向他卡授予主动触发效果 1 条）并严格失败关闭。

### 11.3 全本地原生卡池语义与评分账本加固（2026-11-26）

针对全本地原生卡池（`15,071` 张数据库卡片 / `13,572` 个 Lua 脚本、`36,454` 条卡片级注册）的语义审计，统一以通用机制修复以下 4 类系统性失真，不引入任何单卡特判：

1. **复合/子类型 `type` 位掩码与查询合取（`_type_mask_query` / `_merge_queries` / `construction_inventory.matches`）**：
   - YGOPro `Card.IsType(mask)` 语义为 `(card.type & mask) != 0`：仅基础类型掩码 `{1, 2, 3, 4, 5, 6, 7}`（`TYPE_MONSTER`/`TYPE_SPELL`/`TYPE_TRAP` 及其非空子集）保持 `{"type": mask}`；单比特子类型（如 `TYPE_EQUIP`/`TYPE_PENDULUM`/`TYPE_NORMAL` 等）发射 `{"type_all": mask}`；多比特非基础掩码展开为单比特 `any` 析取；
   - `_merge_queries` 在合取（`and`）时仅对 `type_all` 做按位或，严禁对 `type`/`race`/`race_any`/`attribute_any` 做按位或（改为交集或提升至 `predicate`）；`matches()` 对超出 `{1,2,3,4,5,6,7}` 的 `type` 掩码强制全位匹配兜底。全原生卡池非基础 `type` 污染由 `1,075` 张卡 / `3,432` 条查询降至 **`0` / `0`**。
2. **早退守卫与显式自排除（`_extract_filter_query` / `_extract_negated_filter_expr`）**：
   - 修复 `if <cond> then return false end` 早退守卫未对 `<cond>` 取反的反转缺陷（覆盖 `583` 个含早退守卫脚本），按德摩根律正确提取所需条件并解析末尾 `return`；
   - 保留 `not c:IsCode(...)` 与 `GetID()` 绑定的 `id` 为 `{"predicate": {"not": {"field": "card_ids", "value": [...]}}}`，避免显式排除自身卡名的检索/苏生选择器误匹配自身。
3. **硬阻抗误报与漏报修正（`_is_battle_only_rule` / `_is_self_protection_target` / `_is_self_protection_continuous` / `CATEGORY_DISABLE`）**：
   - 排除仅限战斗阶段/战斗对象（`GetAttacker`/`GetBattleTarget` 等）、仅保护自身免受取对象效果（`GetCardTarget():IsContains(e:GetHandler())` / `EVENT_CHAIN_SOLVING` 自保）、以及攻击力变更（`EFFECT_SET_ATTACK_FINAL`）被误标为 `negate_effect`/`prevent_activation`；词边界匹配 `EFFECT_DISABLE(?:_EFFECT)?` 防止 `EFFECT_DISABLE_FIELD` 子串误判；伴生卡组盲除严格要求 `Duel.GetDecktopGroup`；融合素材洗回（`SendtoDeck` 含 `REASON_MATERIAL`/`REASON_FUSION`）不误标为敌方回卡组，同时提取融合额外卡组目标过滤条件；含 `CATEGORY_DISABLE` + `EFFECT_DISABLE` 的群体无效（如带 `EFFECT_CHANGE_DAMAGE` 副作用的卡）不被 `continuous_utility` 吞没；补齐 `IsSummonableCard`（原生 `card::is_summonable_card()` 语义）、`Duel.{Synchro,Xyz,Link}Summon` 的额外卡组/调整前置需求、`Duel.AnnounceCard` 猜错分支不误发盲堆，以及强制离场自回手/自回卡组负面代价（`_is_field_self_removal_drawback`，含灵魂/接触融合/阶段强制自离场）归为 `continuous_utility` 并在 `construction_inventory` 补齐子类型选择器（灵魂/同盟/二重/反转/卡通）。全原生池硬阻抗标记由 `1,238` 张 / `1,406` 条收敛至 `1,150` 张 / `1,293` 条，`card_scope_regs` 零异常、零未分类（`function = 19,375`，`continuous_utility = 7,146`，`unknown_card_regs = 0`，`open_worklist_count = 0`）。
4. **死位账本（`slot_ledger`）、召唤素材信用（`credit_route_materials`）与 Side 计分（`side_card_scores`）防逃逸**：
   - **非贡献用途过滤**：`FunctionalUse.contributes == False`（含 `own_destruction` 自伤与仅对方抽卡）不计入 `uses.supported`，不赋予 `scarce_support_supply`；仅含非贡献/缺失用途的卡归为 `proven_no_contribution`；
   - **无效果通常怪兽**：已评估的非效果、非灵摆怪兽在零观察用途、零稀缺供给、零未定价效果且未被召唤路线引用时记为 `proven_no_contribution`（仍保留未评估卡与效果怪兽的失败关闭原则）；
   - **不可召唤/死位额外怪兽不自救**：`summon_route_evidence` 对原生召唤 stock 执行不动点可达性检查，不可被本牌组召唤的额外专属卡不能作为其他召唤路线的场上/墓地素材；`credit_route_materials` 不再将“自身可出场（`route_targets`）”当作死位额外终端（全部已评用途 `missing`）的免死金牌，仅对实际服务于“非死位且纯额外递进路线”的可召唤额外踏板卡记 `material_route` 贡献；同时已证无贡献卡不再获得 `route:<kind>:<code>` 免费加分；
   - **稀缺供给可达性**：`_scarce_support_cards` 过滤 `category == "source"` 与自身引用，仅从 `contributes=True` 的受支持用途收集，并检查区域可达性（额外卡组专属卡不能满足 `hand`/`deck` 需求，无可达路径时不满足 `field`/`grave`/`banished` 需求）；
   - **类别查询自循环去重**：在多卡名牌组中，非随机、非阻抗、非 `this_card` 的类别检索/送墓/苏生若仅靠自身同名副本满足（且非 `exact_name`/`card_ids` 显式同名调用），不计正贡献；
   - **Side 严格化**：Side 额外卡组怪兽须由常驻 `Main + Extra` 满足真实不同副本素材及锁定内核 `summon_stock` 可召唤性；过滤非贡献操作与无需求纯被动占位效果；阻抗等级仅由实际适用（`applicable`）效果汇总，并尊重区域来源且禁止未显式自引的同名自满足。

详见专项审计与修复报告：[`docs/reports/2026-11-26-full-pool-audit-and-d4-fix.md`](file:///N:/YGO-Kito/worktrees/ygo-construction/_publish_20261030/docs/reports/2026-11-26-full-pool-audit-and-d4-fix.md)。
