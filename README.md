# YGO-Kito

现行设计见 [YGO-Kito 统一设计书](docs/current/design.md)，覆盖构筑、认知、CB、决斗、统筹、接口、训练与上线前事项。运行记录及操作入口见 [项目资料索引](docs/current/README.md)。

[技术审查索引](docs/tech-review/README.md)记录项目采用的技术、实际调用与运行证据，并保留已淘汰方案的演进历史。 按[18 项优化方案](docs/plans/2026-11-12-comprehensive-optimization-plan.md#order-18)查优先级、在办任务及验收结果。

统一开发仓库为 N:\YGO-Kito\_publish_20261030；当前检出承担统筹与整合职责。决斗、构筑、统筹从同一基线分工，具体路径和提交见 [整合报告](docs/reports/2026-11-11-baseline-consolidation.md)。旧功能分支、旧CPU源码和监督WIP均以 archive 引用保留恢复，不再作为运行入口。

## 开发与运行

Python 源码位于 `src/ygo_kito`，命令入口为 `python -m ygo_kito`。构筑 CLI 为 `scripts/run_construction.py`。S5 交接、基础 CB 选线与决斗就绪核查见 [Gemini 2207 交接](docs/development/coordinator-model-group.md#gemini-2207-发布交接)。[构筑运行说明](docs/development/construction-admission.md) · [本地 Agent 接入](docs/development/generic-agent-integration.md)

正式本地课程使用 [独立 Python 3.12 CUDA 环境](docs/development/cuda-runtime.md)与 `configs/local-cuda-runtime-v1.json`。`local-training.ps1 -Action ValidateRestore` 完整检查课程恢复而不启动训练；旧 CPU 状态需通过显式迁移命令生成新 GPU 边界。认知训练环境独立维护。

安全CPU白名单为 scripts/check_merge_candidate.py，要求项目已有CPU-only Torch环境，输出本地回执；不运行未筛选discovery或原生故障测试。CI、真实引擎、GPU运行和正式能力成绩分别记录。

## 共享本地资产

资产根保持 N:\YGO-Kito\_local_cpu_20261027：assets、课程权重和reports不随分树复制。course-continuation.json是实际续接课程根的唯一入口；原reports/optimization-20261031/2207-course-006保留为CPU迁移来源。正式CUDA解释器由运行配置定位，旧venv仅供CPU回归。source目录退役为仅保留原.cache资产定位，不能加入PYTHONPATH。

原生引擎、Lua 脚本、卡库和禁表的实体位于 WSL `/home/chaos/.local/share/ygo-kito/native`。对应的 Windows 路径为 `\\wsl.localhost\Chaos-Ubuntu-26.04\home\chaos\.local\share\ygo-kito\native`。效果字典与课程资产仍从本地资产根定位。各工作树使用独立输出目录，同一课程存档仅由一个宿主写入。[本机存储路由](AGENTS.md#存储)

指定参考为configs/user-deck-references/main-01-source-v1.json（2207）及main-02-source-v2.json（2210）；只用于独立评价和允许的功能提示。原run-007、训练hold、checkpoint/latest不因仓库整理恢复或改写。

## 学习与来源

[学习资料](docs/learning/)和[技术参考](docs/reference/)保留。原件来源清单 [archive-manifest.json](archive-manifest.json) 标明哪些旧设计已由现行正文替代，旧正文从Git历史恢复。外层目录保留资源、艺术素材、回放与其他独立工具，不作为第二个开发基线。
