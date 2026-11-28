# YGO-Kito 轴与泛用认知模块 (`axis_cognition`, v1.3.2)

本目录位于独立工作树 `N:\YGO-Kito\worktrees\ygo-axis-cognition\_publish_20261030`（分支 `codex/axis-cognition`），依据 [YGO-Kito_轴与泛用认知模块工程执行规范_v1.3.2.md](./YGO-Kito_轴与泛用认知模块工程执行规范_v1.3.2.md) 构建。

## 目录结构

- `docs/`：工程执行规范 v1.3.2 与模块说明
- `migrated_resources/`：从存量工作区迁移并经 SHA-256 核验的核心基线资源（b19 epoch-18/step-540 权重、协议标注、`effect-blocks-v1.sqlite3`、`cards.cdb`、`lflist.conf`）及 `resource_migration_manifest.json`
- `p0_diagnostics/`：P0 八项诊断脚本与产出工件（`artifacts/`）
- `src/axis_cognition/`：v1.3.2 完整核心实现（契约、输入隔离、事实与三路索引、候选提议、硬规则、引擎验真、录像流水线、Plan A/B/C 模型、掩码损失与训练器、L0/L1 环境适配、G1–G6 评估、下游影子适配）
- `datasets/v1.3.2/`：按来源组严格隔离生成的 train / dev / calibration / frozen_regression / test 数据集、仅训练集统计索引与审计报告
- `configs/`：烟雾试跑与 Colab 正式训练配置文件
- `tests/`：单元测试与跨端引擎/模型回归测试
- `colab/`：Colab 云端正式训练脚本、ocgcore 编译脚本、Notebook 与打包脚本

## 重要约束

- **禁止在本机擅自启动正式训练**：本地只执行有界小规模烟雾试跑（`--mode smoke`），正式训练在 Colab 等云端算力平台使用 `--mode formal --confirm-formal-training` 启动。
- **既有资产保全**：`N:\YGO-Kito\_publish_20261030` 及其余工作树、暂停状态 `training.hold.json` 与原 b19 实验产物均只读不改。

## 双轨边界说明（治理）

- `axis_cognition`（及稳定重导出入口 `ygo_kito.axis_cognition`）为当前唯一的正式认知运行时（含 `analyze_deck`、`assess_unit`、`compare_copy_change`、`screen_candidates_for_pool`、`supplement_candidates_for_gaps` 及下游适配）。
- `src/ygo_kito/multifactor/` 作为构筑关系校验、条件/库存约束求解及 CPU CI 契约测试（`construction_relations` / `construction_recognition`）所依赖的公共契约与求解基础层予以保留，不再作为独立的外部训练主干扩展。
- 历史未提交的 `training/axis_generic` 在途实验已与本模块解耦（`axis_cognition` 独立闭环且不再依赖 `training.axis_generic`）。
