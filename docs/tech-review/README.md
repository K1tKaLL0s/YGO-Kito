# YGO-Kito 技术审查

2026-11-20 首次盘点。现有 48 张活跃卡片和 3 张历史归档卡片，覆盖后端与规则 9 项、数据与模型 9 项、工程与部署 10 项、自研方法 20 项。本页是档案的唯一索引。活跃卡片都给出实际调用、运行或工程证据、预期交付、局限及后继路径。

优化实施的状态及回执集中在[18 项实施清单](../plans/2026-11-12-comprehensive-optimization-plan.md#order-18)。大项完成时，仅更新受影响的技术卡、版本和证据。

查一副构筑为何还没有确定分数，可从[时期资源](./active/custom-methods/period-assets.md)进入[效果字典](./active/custom-methods/effect-catalog.md)、[实张库存](./active/custom-methods/construction-inventory.md)和[统一评分与 Gate](./active/custom-methods/functional-scoring.md)。查模型进度，可分别看[构筑双模型](./active/custom-methods/construction-rankers.md)、[认知图网络](./active/custom-methods/axis-recognition.md)、[决斗 PPO](./active/custom-methods/duel-policy-ppo.md)和[统筹网络](./active/custom-methods/coordinator.md)。

## 本次盘点依据

开发仓库为 `N:/YGO-Kito/_publish_20261030`。下列基线记录的是建档前的业务代码。Git 提交、工作区实现、设计目标与已执行的运行记录分别标注。

- `main` 和 `codex/duel` 同在 `ba65e84`。公共基线包含独立 CUDA 环境及课程迁移。独立认知环境使用 Python 3.10.20 / PyTorch 2.2.2，正式课程使用 Python 3.12.14 / PyTorch 2.9.1+cu128。[运行配置](../../configs/local-cuda-runtime-v1.json) · [课程迁移](../reports/2026-11-11-cuda-course-migration.md)
- 统筹与整合检出 `codex/coordinator` 的业务基线为 `fbfbc6a`。该处锁定 Tree-sitter 依赖，包含需求解释提交。认知 b19 的部分准备、评价代码和 11 月审阅文档仍为本地工作区内容。[依赖声明](../../pyproject.toml) · [认知评价](./active/custom-methods/axis-evaluation.md)
- 构筑检出 `codex/construction` 业务头为 `1e3c852`，另有 W16 未提交改动。v51 在原 2207 CUDA 请求和冻结五份接通时期原生查询。v52 根据实际库存和可准备窗口先取合法菜单与结算，再绑定效果及分配。原工作牌表仍待准入。[实张库存](./active/custom-methods/construction-inventory.md) · [v52 回执](../../../.cache/optimization-order-03-reference-reuse/v52/receipt.md)

版本取自项目锁、已安装环境、源提交、内部协议或带日期的运行回执。对尚未单独锁版的组件，表中列出实际采用的版本依据。卡片中的 Git 路径相对于开发仓库。本机缓存及未提交资料另列为“工作区补证”，卡内同时保留足以辨认该次实测的结果。

## 活跃技术栈总览

“生产使用”指该项已用于本项目的日常工程、资料处理或课程基础设施，适用范围见卡片。“概念验证(PoC)”覆盖已有实现或有限试验、仍缺目标能力验收的项目。“待替换”也可用于已未达标的试验配置。PC 产品发布、正式胜率和模型能力均使用各自的验收记录。

| 分类 | 技术名称 | 锁定版本 | 当前状态 | 协议 / 成本（选填） | 风险等级 | 最近审查日期 | 下次复审日期 | 详情链接 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 后端与规则 | CPython 正式课程与 CPU 回归环境 | 3.12.14 | 生产使用 | PSF-2.0 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/backend/python-3.12.md) |
| 后端与规则 | CPython 认知训练环境 | 3.10.20 | 生产使用 | PSF-2.0 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/backend/python-3.10.md) |
| 后端与规则 | YGOPro 决斗内核与 Python 绑定 | Fluorohydride/ygopro-core `3209cd866a55` | 生产使用 | MIT（内核） | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/backend/ygopro-core.md) |
| 后端与规则 | Lua 卡效运行时 | 5.4.8 · `6e22fedb74cf` | 生产使用 | MIT | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/backend/lua.md) |
| 后端与规则 | mycard 卡片脚本与公共 helper | ygopro-scripts `b83db1cc3f51` | 生产使用 | 锁文件记录 GPL-2.0 许可文本 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/backend/ygopro-card-scripts.md) |
| 后端与规则 | mycard YGOPro 客户端协议与禁限表 | `0d76e26b30c5` · 协议 `0x1362` | 生产使用 | 锁文件记录 GPL-2.0 许可文本 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/backend/mycard-ygopro.md) |
| 后端与规则 | Tree-sitter 与 Lua 语法包 | tree-sitter 0.25.2 / tree-sitter-lua 0.4.1 | 概念验证(PoC) | 两包均为 MIT | 中 | 2026-11-20 | 2026-12-20 | [详情](./active/backend/tree-sitter-lua.md) |
| 后端与规则 | 本地 JSON Lines Agent 服务 | 信封 schema_version 1 | 生产使用 | 项目自研协议实现 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/backend/json-lines-agent.md) |
| 后端与规则 | 萌卡热门主题采集与暂存 | 公开 deck/type 接口，适配器随 Git | 概念验证(PoC) | 适配代码自研，外部数据依来源 | 中 | 2026-11-20 | 2026-12-20 | [详情](./active/backend/mycard-theme-staging.md) |
| 数据与模型 | PyTorch 四角色模型 | 2.9.1+cpu / 2.9.1+cu128 | 生产使用 | BSD 风格许可，分发附带第三方声明 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/data-ai/pytorch-2.9.md) |
| 数据与模型 | PyTorch 认知模型 | 2.2.2，独立环境 CUDA 12.1 | 生产使用 | BSD 风格许可，分发附带第三方声明 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/data-ai/pytorch-2.2.md) |
| 数据与模型 | NumPy | 正式锁 2.3.5，认知环境 1.26.4 | 生产使用 | BSD-3-Clause，随包组件另附声明 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/data-ai/numpy.md) |
| 数据与模型 | SciPy 混合整数线性规划 | 1.16.3，semantic extra 与 Linux 环境锁 | 生产使用 | BSD-3-Clause，HiGHS 等组件另有声明 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/data-ai/scipy-milp.md) |
| 数据与模型 | NetworkX 有向图同构 | Linux 锁 3.7，认知环境 3.4.2 | 概念验证(PoC) | BSD-3-Clause | 中 | 2026-11-20 | 2026-12-20 | [详情](./active/data-ai/networkx.md) |
| 数据与模型 | SQLite | 库版本随宿主，项目索引 schema 1 | 生产使用 | SQLite 核心为公有领域 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/data-ai/sqlite.md) |
| 数据与模型 | mycard 中文卡库 | ygopro-database `217ae165c188` | 生产使用 | 源锁未注明许可，卡文与素材权利未确立 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/data-ai/ygopro-card-database.md) |
| 数据与模型 | YDK 牌表交换 | 文本分区 #main / #extra / !side，格式未单独锁版 | 生产使用 | 通用交换格式，具体牌表与来源分别记录 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/data-ai/ydk.md) |
| 数据与模型 | YRP 录像与单席位资料提取 | YRP1 / YRP2、LZMA1，v3 认知准备读取器 | 概念验证(PoC) | 解析代码自研，录像及素材依来源 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/data-ai/yrp.md) |
| 工程与部署 | setuptools 与 pip 哈希锁 | 构建 ≥68，环境锁 84.2.1，pip 未单独锁版 | 生产使用 | setuptools、pip 均为 MIT | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/python-packaging.md) |
| 工程与部署 | GCC / G++ 原生构建 | C++17，编译器随构建回执 | 生产使用 | GCC 为 GPLv3+，运行库按各自许可及例外 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/gcc-native-build.md) |
| 工程与部署 | WSL 2 与 Ubuntu ext4 | Chaos-Ubuntu-26.04，WSL 程序版本未锁 | 生产使用 | Windows/WSL、Linux 与 Ubuntu 组件分别许可 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/wsl-ext4.md) |
| 工程与部署 | NVIDIA CUDA 与 cuDNN | 正式 cu128 / cuDNN 9.10.2.21，认知 cu121 | 生产使用 | NVIDIA 运行库按对应分发条款 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/cuda.md) |
| 工程与部署 | WindBot 对手与执行器 | Ice `dec0535f8669` / Pure `1b8f89537afe` / libWindbot `4d8cae5f08c8` | 生产使用 | 上述三源根 MIT，附带资源和 YGOMobile 配置另列 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/infra/windbot.md) |
| 工程与部署 | Mono、C# 编译与程序集审计 | Ice 目标 .NET Framework 4.8，本机 mcs 路径标记 6.14.1 | 生产使用 | Mono 各组件及捆绑运行库按原许可证 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/mono.md) |
| 工程与部署 | PowerShell 本地启动与恢复控制 | 脚本随 Git，宿主 PowerShell 未锁 | 生产使用 | 项目自研脚本，解释器随 Windows 或 PowerShell 发行 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/powershell.md) |
| 工程与部署 | GitHub Actions 与 CPU 白名单 | ubuntu-24.04，checkout v4 / setup-python v5 / upload-artifact v4（均锁提交） | 生产使用 | GitHub 托管服务，各 action 按其发行许可 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/github-actions.md) |
| 工程与部署 | 腾讯云 Cloud Studio 工程试验 | 2026-10-26 A10 镜像实测，镜像无统一版本锁 | 概念验证(PoC) | 云服务条款，镜像组件分别许可 | 中 | 2026-11-20 | 2026-12-20 | [详情](./active/infra/cloudstudio.md) |
| 工程与部署 | Git 版本管理与多工作树 | 分支与提交锁定，Git 客户端未作为项目依赖锁版 | 生产使用 | Git 为 GPL-2.0 | 低 | 2026-11-20 | 2027-02-20 | [详情](./active/infra/git-worktrees.md) |
| 自研方法 | 多语构筑需求解释 | 统筹 `50512de`，正式请求解析 `874966c` | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/construction-intent.md) |
| 自研方法 | 时期资源绑定与牌组准入 | PeriodHost / period-host-template v1 | 生产使用 | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/period-assets.md) |
| 自研方法 | 卡效记录与功能积木字典 | Lua 效果记录 v20 / public-effect-blocks-v1，构筑候选 b42 | 生产使用 | 项目自研 | 高 | 2026-11-21 | 2026-12-21 | [详情](./active/custom-methods/effect-catalog.md) |
| 自研方法 | S0–S6 构筑流程与候选续算 | S0–S6，构筑树 `bc92c19` 加 W16 工作区修改 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/construction-pipeline.md) |
| 自研方法 | 构筑目标与优化双模型 | BuildRanker 特征 v6，逻辑图数值编码 v1 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/construction-rankers.md) |
| 自研方法 | 牌表实张库存与条件分配 | 构筑候选 normalization v52 / 字典 b42 / 原生适配 v5 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-21 | 2026-12-21 | [详情](./active/custom-methods/construction-inventory.md) |
| 自研方法 | 统一功能评分与基础 CB 准入 | construction-quality-evaluation-v4-functional-log2 / construction-before-cb-v3 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/functional-scoring.md) |
| 自研方法 | 基础 CB 推理、条件搜索与重放 | S6 / conditional_cb_search，协议随规则快照 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/basic-combo-search.md) |
| 自研方法 | 合法动作 Transformer 与 PPO | legal-player-dto-v5-private-knowledge-hierarchy | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/duel-policy-ppo.md) |
| 自研方法 | 单席位可见信息与分层合法选择 | 公开历史 v3 / 私有分层 v4 / 已知信息 v5 | 生产使用 | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/player-view.md) |
| 自研方法 | 玩家视角的条件 CB 与 Expectimax 规划 | player-view-cb-expectimax-v1 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/duel-planning.md) |
| 自研方法 | BO1/BO3 比赛、换备与冻结对手 | MatchRunner / SelfPlaySeries，按规则和对手身份绑定 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/match-selfplay.md) |
| 自研方法 | 统筹网络、预测登记与任务分配 | scope-context-v2 / mechanism-context-v3 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/coordinator.md) |
| 自研方法 | 轴、机制包与泛用性认知图网络 | axis-graph-v3 / b19（独立环境） | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/axis-recognition.md) |
| 自研方法 | 认知数据分组、校准和能力评价 | axis v3，固定 18 学习头，b19 后处理 | 生产使用 | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/axis-evaluation.md) |
| 自研方法 | 四角色 LoRA 适配器 | AdapterConfig / lora-engineering-v1 | 概念验证(PoC) | 项目实现自研，LoRA 方法有公开论文 | 中 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/lora.md) |
| 自研方法 | 席位轨迹分片与数据隔离 | DataIndex / DataAdmission，版本随运行清单 | 生产使用 | 项目自研 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/custom-methods/training-data-index.md) |
| 自研方法 | 四角色课程、事务检查点与恢复 | ScenarioCourse / GroupState，本机 2207-course-006-cuda | 生产使用 | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/course-checkpoints.md) |
| 自研方法 | 卡片身份、百鸽对照与裁定回填 | CDB 快照 `217ae165c188`，逐卡审阅批按日期固定 | 生产使用 | 项目处理逻辑自研，卡文、FAQ 和资料依各来源 | 中 | 2026-11-20 | 2027-02-20 | [详情](./active/custom-methods/card-rulings.md) |
| 自研方法 | 最小功能单元与条件依赖求解 | user-confirmed-functional-unit-v2，沿用的功能契约 | 概念验证(PoC) | 项目自研 | 高 | 2026-11-20 | 2026-12-20 | [详情](./active/custom-methods/functional-units.md) |

## 已归档技术列表

七项百分制评分与旧认知神经 CLI 在首次建档前已退出。2026-11-20 新退役 Qwen 量化需求解释试验。归档记录保留版本、结果、退出原因及现行入口。仍有消费者的认知功能契约、工程 CPU 回归和 SQLite 继续使用。

| 分类 | 技术名称 | 最终版本 | 引入日期 | 淘汰日期 | 淘汰核心原因 | 替代方案 | 归档详情 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 自研方法 | 七项百分制构筑评分 | construction-quality-evaluation-v3（前版 v2） | 2026-11-02 | 2026-11-09 | 候选排序、反馈及准入已统一使用功能评分。原百分计分函数和旧排序回退退出。 | [统一功能评分与基础 CB 准入](./active/custom-methods/functional-scoring.md) | [归档](./archive/2026-11-seven-component-scoring.md) |
| 自研方法 | 轴与泛用识别旧神经 CLI | v2 神经分派与旧准备/训练入口 | 2026-10-28 | 2026-11-09 | v3 已接管准备、神经预测与训练。旧分派和重复栈已移除。 | [轴、机制包与泛用性认知图网络](./active/custom-methods/axis-recognition.md) | [归档](./archive/2026-11-axis-neural-cli.md) |
| 数据与模型 | Qwen3-0.6B 本地需求解释试验 | Q4_K_M GGUF v3，llama.cpp build 7311 | 2026-11-12 | 2026-11-20 | 七项完整字段匹配 0/7，已清除项目专用试验文件。 | [结构化需求解释](./active/custom-methods/construction-intent.md) | [归档](./archive/2026-11-qwen-local-intent.md) |

## 依赖与证据口径

- Python 包声明、CPU CI 锁、CUDA 锁和 Windows 认知环境的职责不同。NumPy、SciPy、NetworkX 和 Torch 有直接调用，Tree-sitter 的实际消费在构筑检出。`filelock`、`typing_extensions`、`sympy`、`Jinja2`、`MarkupSafe`、`fsspec` 和 `mpmath` 等作为运行依赖随对应锁维护。CUDA 的 `nvidia-*` 组件及 `triton` 在同一配方中逐包锁版。完整的版本和 wheel 哈希以这两份清单为准。[CPU 锁](../../requirements/ci-cpu.txt) · [CUDA 锁](../../requirements/cuda-linux-py312.txt)
- 社区 core、Lua、脚本、CDB 和客户端分别有提交与许可。原生 smoke、历史时期卡池及独立 PC 客户端的验收范围分别登记。现阶段对外可用入口是 CLI 和本地 JSON Lines；PC GUI、完整社区客户端交付以及面向所有任务的外部 LLM 服务属于后续阶段。[原生来源锁](../../configs/native-sources.lock.json) · [本地接口](./active/backend/json-lines-agent.md)
- 卡片按可独立复审的使用方式登记。CI 工具、实际课程序列、可执行对手、受限试验与自研方法均保留各自的证据范围。软件版本、运行回执、模型效果及业务收益分开填写，尚无实测金额时成本留空。

## 复审与 Git 维护

1. 从[空白卡片](./TEMPLATE.md)建档，核对真实消费者、源码或资源锁和有日期的实践证据。各层级使用小写英文、数字和连字符命名。并行运行线可带用点分隔的版本，如 `python-3.10.md`。归档名加淘汰年月。
2. 成熟技术填写本项目或上游的实际案例。自研方法同时写清实测分母、基于现有依据的预期效果、适用边界与可检验的项目成果。首次引入缺乏原始记录时标注最早可核日期。项目自研代码未见仓库根统一对外许可证，个别外部数据、资源和组件依其各自声明。
3. 风险等级和复审日期是本次维护判断。高风险、概念验证及待替换项安排在 2026-12-20 复审，其余本轮活跃项安排在 2027-02-20 复审。重大协议、规则快照或模型布局变化可触发提前复审。届时同步更新卡片、两张表中对应行及变更日志。
4. 概念验证未达预期或工程成本过高、上游停维超过一年或留下官方不再修复的高危漏洞、性能或费用超过预算、已验证后继方案的迁移收益更高，任一情形触发“待替换”。登记原因、证据和预计下线时间。日期尚未确定时写明切换条件。
5. 迁移调用者并确认旧入口退出后标记“已淘汰”。用 `git mv` 将卡片移至 `archive/YYYY-MM-技术名.md`，将索引行从活跃表移到归档表，写明最终版本、原因、日期与替代方案。所有新增、升级、复审和归档提交均使用 `docs(tech-review):` 前缀。
6. 确认退役时一并清除仅供该入口使用的本地脚本、配置、模型文件及实验副本。共享运行时和混合备份按实际调用与原清单逐文件核对。退役卡记录清理范围及继续解释历史结果所需的来源。
