## WindBot 对手与执行器（Ice `dec0535f8669` / Pure `1b8f89537afe` / libWindbot `4d8cae5f08c8`）

- 所属分类　工程与部署
- 当前状态　生产使用
- 开源协议　上述三源根 MIT，附带资源和 YGOMobile 配置另列
- 风险等级　高
- 审查周期　每月
- 日期记录　首次引入可核记录 2026-10-24 ｜ 最近审查 2026-11-20 ｜ 下次复审 2026-12-20
- 技术简介　WindBot 通过真实的 C# 牌组执行器，为受控对局及构筑比较提供可复现的对手。

### 1. 具体内容与实现方法

- 具体内容　Ice、Pure 与 Android 库分别登记，不能合并同名实现的资格。宿主绑定具体执行器、YDK、卡库、规则、程序集及工具链。
- 实现方法　`BotSourceRegistry` 管理源码、资格和版本。通过审计的配置进入本地房间 `windbot_session`。Python 协议投影另有其独立证据。

### 2. 实践案例 / 预计实践效果

Ice 的 73 个执行器全部完成实际构造。另有电子龙执行器的 16 局配对 BO1，记录为 `no_strict_label`。Pure 和 libWindbot 的源码覆盖分别登记。锁定 2207 的配对录像和宿主 BO3 换备回执见顺位 13。[来源与资格分层](../../../../docs/development/maintained-bot-deployment.md) · [2207 核查](../../../plans/2026-11-12-comprehensive-optimization-plan.md#task-13)

### 3. 本项目内预期实现成果

对每个可用对手说明其牌表、驾驶身份、适用时期、正常终局与可回读轨迹。

### 4. 已有实现与后继技术

- 已有实现　[完整锁](../../../../configs/bot-sources-v1.json) · [注册与部署](../../../../src/ygo_kito/bot_deployment.py) · [本地房间](../../../../src/ygo_kito/windbot_room.py)
- 已知局限与风险　单个执行器的对局证据不能授予整个机器人清单历史资格或竞技强度。
- 后继/替代技术　扩大可用名单时逐项核查对应程序集、牌表、资源组合和正常对局。

工作区补证　实际回执为 `N:/YGO-Kito/_local_cpu_20261027/reports/cached-bot-runtime-audit-001/cache-audit-output.json` 和 `N:/YGO-Kito/_local_cpu_20261027/reports/gpu-course-20261111/2207-course-006-cuda/runtime-evidence/observed-course-evidence-006/comparison.json`。

### 5. 变更日志

| 日期 | 变更类型 | 变更内容与原因 |
| --- | --- | --- |
| 2026-10-24 | 引入记录 | 10 月 24 日已有静态覆盖记录，6ec5a25 于 10 月 25 日固定维护源码。 |
| 2026-11-20 | 首次建档 | 按项目来源核对版本、使用范围及现存证据。 |
