# Colab 与 SSH 云算力正式训练操作手册

本文档说明在 [configs/formal-training-2207-2210-v1.json](../../configs/formal-training-2207-2210-v1.json) 约束下，如何使用 Google Colab（主平台）与 SSH Linux 云 GPU（扩容/接续平台）开展 2207 与 2210 阶段正式训练。

## 1. 训练范围与冻结边界

- **先训期别**：`2022-07`（珠泪固定主题，禁表 `2022-07-01` / 发行截止 `2022-09-30`）与 `2022-10`（珠泪固定主题，禁表 `2022-10-01` / 发行截止 `2022-12-31`）。
- **暂缓期别**：`2026-10`（现代第三主参考 `main-03` 已明确弃用；待后续更新本地卡库后重开，届时由模型自主选定主题）。
- **对手与赛制**：2207 / 2210 的 BO1 与 BO3 均复用全部 71 个可运行 YGOPro 人机（三档加权配置见 [windbot-opponent-distribution-v1.json](../../configs/windbot-opponent-distribution-v1.json)，其中现代 2207+ 卡组占 `61.8%`、中期主流 `24.7%`、老卡组 `13.4%`，并按成对先/后手解耦排程）；BO3 按 `0.25` 比例随机混入「自己打自己」（self-play / 冻结历史模型快照）。
- **模型基线与入口脚本**：全新 2207 基线显式开启 `duel_terminal_outcomes: true` 与 `bounded` 限时搜索；配套启动脚本存放在 [cloud_training/](../../cloud_training/README.md)（10 局试运行 `cloud_training/trial_10_games.py` 与全量训练 `cloud_training/full_formal_training.py`）。
- **基础 CB 评分**：统一采用 `common_fork_own_resources_v2`（[cb_effect_points.py](../../src/ygo_kito/cb_effect_points.py)）。
- **人工放行门禁**：在 [training.hold.json](training-handoff.md) 与待定训练细节确认前，不得解除 `formal_training_authorized_now: false` 或自动启动正式参数更新。

## 2. Google Colab（主算力）准备流程

1. **挂载 Google Drive 与持久目录**：
   ```python
   from google.colab import drive
   drive.mount('/content/drive')
   ```
   将检查点、回执与数据索引目录指向 Drive 持久路径（如 `/content/drive/MyDrive/ygo-kito-training/<run_id>`），避免 Colab 运行时回收丢失状态。
2. **检出并锁定仓库提交**：
   ```bash
   git clone https://github.com/K1tKaLL0s/YGO-Kito.git /content/YGO-Kito
   cd /content/YGO-Kito
   git checkout main && git rev-parse HEAD
   ```
3. **Python / CUDA / 原生与人机运行时依赖**：
   - 使用 Python `>=3.12` 与匹配的 CUDA 版 PyTorch（确保 `torch.cuda.is_available() == True`）。
   - 安装项目运行依赖，并安装 `bubblewrap`（Linux 决斗隔离推理必需）、`mono-complete` / SQLite / 核验后的 `libocgcore.so`、`cards.cdb`、`lflist.conf` 与 WindBot 编译产物（不把私有牌表或训练权重大文件提交进 Git）。
4. **只读预检（必须通过且带 `--require-cuda`）**：
   ```bash
   PYTHONPATH=src python3 -B scripts/colab_formal_training_preflight.py \
     --config configs/formal-training-2207-2210-v1.json \
     --require-cuda \
     --output /content/drive/MyDrive/ygo-kito-training/preflight.json
   ```
5. **断连保护与续跑**：
   - 所有课程边界保存完整 `course/latest.json`、`checkpoint-manifest.json`、权重及 RNG 状态，不使用仅保存裸权重的断点。
   - 若沿用早期 2026-11-11 检查点（`2207-course-006-cuda`），注意 `ScenarioCourse.restore_latest()` 会因代码/规则升级触发 `binding.rules_sha256` 失配并 fail-closed 拒绝静默回滚；如需继承旧权重，须采用显式迁移流程或在 2207 新建 clean run。

## 3. SSH 云算力平台（扩容 / 长跑接续）

1. **适用时机**：当 Colab 免费/Pro 时长受限、T4 吞吐不足、或需要连续多轮无断连 BO3 训练时，切换至 SSH Linux CUDA 主机。
2. **环境一致性**：
   - 使用相同 `main` 精确提交 SHA、Python `>=3.12`、CUDA PyTorch，以及通过 `sha256sum` 校验的原生/人机包。
   - 建议使用 `tmux` / `screen` 运行工作进程，禁止在半局原生事务未落盘前 `kill -9`。
3. **跨平台状态同步**：
   - 仅在已关闭的检查点边界停止训练，将整个 `<state_root>`（包含 `course/`、`index/`、`model-binding.json`）打包或 `rsync -av --checksum` 同步，并在目标机器复核 SHA-256 与 `--require-cuda` 预检后再恢复。
