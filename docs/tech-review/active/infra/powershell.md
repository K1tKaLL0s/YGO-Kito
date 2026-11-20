## PowerShell 本地启动与恢复控制（脚本随 Git，宿主 PowerShell 未锁）

- 所属分类　工程与部署
- 当前状态　生产使用
- 开源协议　项目自研脚本，解释器随 Windows 或 PowerShell 发行
- 风险等级　低
- 审查周期　每季度
- 日期记录　首次引入可核记录 2026-10-30 ｜ 最近审查 2026-11-20 ｜ 下次复审 2027-02-20
- 技术简介　Windows 启动脚本把课程控制和认知运行分别交给正确的解释器与配置。

### 1. 具体内容与实现方法

- 具体内容　`local-training.ps1` 区分检查、验证恢复与继续训练，`axis-generic-training.ps1` 处理认知配方及阶段。认知另有 `.cmd` 启动器。
- 实现方法　正式课程由脚本读 CUDA 配置并进入 WSL，认知使用独立 Windows 环境和显式动作。

### 2. 实践案例 / 预计实践效果

CPU→CUDA 迁移后，实际 Check 与 ValidateRestore 入口通过，确认能装回指定状态且保留训练暂停。 [正式恢复回执](../../../../docs/reports/2026-11-11-cuda-course-migration.md) · [认知操作说明](../../../../docs/development/axis-generic-automatic-training.md)

### 3. 本项目内预期实现成果

日常检查、状态恢复和认知准备都能从已有维护入口定位正确的工件。

### 4. 已有实现与后继技术

- 已有实现　[课程入口](../../../../scripts/local-training.ps1) · [认知入口](../../../../scripts/axis-generic-training.ps1) · [Windows 启动器](../../../../Start-Axis-Training.cmd)
- 已知局限与风险　工作树、共享资产路径、启动动作或解释器混用会影响实际操作对象。
- 后继/替代技术　迁移时分别检查两个启动入口和当前资源绑定，更新路径解析后再恢复使用。

### 5. 变更日志

| 日期 | 变更类型 | 变更内容与原因 |
| --- | --- | --- |
| 2026-10-30 | 引入记录 | d01f07f 收录 local-training.ps1。 |
| 2026-11-20 | 首次建档 | 按项目来源核对版本、使用范围及现存证据。 |
