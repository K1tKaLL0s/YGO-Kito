## GitHub Actions 与 CPU 白名单（ubuntu-24.04，checkout v4 / setup-python v5 / upload-artifact v4（均锁提交））

- 所属分类　工程与部署
- 当前状态　生产使用
- 开源协议　GitHub 托管服务，各 action 按其发行许可
- 成本估算　托管分钟按 GitHub 账户方案，项目未单列金额。
- 风险等级　低
- 审查周期　每季度
- 日期记录　首次引入可核记录 2026-10-24 ｜ 最近审查 2026-11-22 ｜ 下次复审 2027-02-20
- 技术简介　GitHub Actions 在 PR、main 推送及手动触发时执行受控 CPU 合同检查。

### 1. 具体内容与实现方法

- 具体内容　CI 按固定提交拉取 actions，选择 Python 3.12.14，以哈希锁安装 CPU 依赖，再调用 `check_merge_candidate.py`，上传日志和结果。
- 实现方法　项目用显式白名单校验接口、整包 CLI 和已选 CPU 回归。runner、线程数和安装依赖都由 workflow 定义。

### 2. 实践案例 / 预计实践效果

整合报告保留各基线的本地白名单结果，并区分 CI 运行身份。11 月构筑树的局部通过仍需绑定相应提交才能用于整体验收。 [整合记录](../../../../docs/reports/2026-11-11-baseline-consolidation.md) · [CI 范围](../../../../docs/development/safe-cpu-ci.md)

11 月 22 日复验用独立 Linux venv 绑定同一组 CPU 依赖。CLI 测试会重写 `PYTHONPATH`，因此由 venv 提供依赖给子进程。顺位 03 的缺资源路径现在先核对原生回执，再加载可选模型。验收接着检查精确源码、两项原生绑定文件的既定基线及整套白名单结果。[W10 执行记录](../../../../../.cache/optimization-order-03-reference-reuse/v87/receipt.md#w10-与集成)

构筑 `d8a8895` 的本地精确结果为 1670 项、1 失败、0 报错、0 跳过。缺资源启动和设备路由夹具通过，余项属于 W16 固定任务入口。main 的远端运行身份单独核验。[本地精确复验](../../../../../.cache/optimization-order-03-reference-reuse/v87/w10-d8a8895/results.json)

### 3. 本项目内预期实现成果

按具体 commit 和运行编号追溯选定检查的结果与跳过项。

### 4. 已有实现与后继技术

- 已有实现　[工作流](../../../../.github/workflows/safe-cpu.yml) · [白名单入口](../../../../scripts/check_merge_candidate.py) · [依赖锁](../../../../requirements/ci-cpu.txt)
- 已知局限与风险　本地 CPU 结果、远端 CI、真实规则引擎和 GPU 运行的证据口径各异。
- 后继/替代技术　更新 runner、action 或锁时，在对应提交的工作流中核对已执行的测试与日志。

### 5. 变更日志

| 日期 | 变更类型 | 变更内容与原因 |
| --- | --- | --- |
| 2026-10-24 | 引入记录 | c724a29 把受控 CPU CI 工作流及依赖锁纳入仓库。 |
| 2026-11-20 | 首次建档 | 按项目来源核对版本、使用范围及现存证据。 |
