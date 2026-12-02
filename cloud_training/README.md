# 云端训练启动目录 (`cloud_training/`)

本目录存放面向 **免费 Google Colab（T4 GPU）** 与 **SSH Linux 云算力平台** 的两套正式训练脚本，均默认开启：
- 全新 `2022-07` 基线（`learning_stage: "base"`, `duel_terminal_outcomes: true`, `planning_mode: "bounded"`）
- 全部 **71 个可运行 YGOPro 人机**（三档加权：现代 2207+ 占 `61.8%`、中期主流 `24.7%`、老卡组降权至 `13.4%`，详见 [configs/windbot-opponent-distribution-v1.json](../configs/windbot-opponent-distribution-v1.json)）
- 对手轮转与首局先/后手解耦排程（同对手成对轮换先手与后手）
- 默认保留 `training.hold.json` 暂停门禁，须显式传授权参数才会更新权重

## 1. 脚本清单

- [trial_10_games.py](trial_10_games.py)：**10 局试运行脚本**（免费 Colab T4 首跑验真）
  - `--dry-run`：只做配置、71/5 对手分布和成对先/后手排程预演，零副作用。
  - `--mode frozen-first-game`：只打冻结权重第 1 局（对应第一道验收门禁）。
  - `--mode trial-10 --authorize-trial`：跑完 5 名现代高强度人机 × 先/后手各 1 局（共 10 局）并持久化检查点。
- [full_formal_training.py](full_formal_training.py)：**全量正式训练脚本**（Colab 分段 / SSH 云 GPU 扩容）
  - 使用全部 71 个人机三档加权排程 + BO3 混入自对抗（默认 `0.25`）。
  - 支持 `--period 2022-07` / `2022-10`（显式拒绝 `2026-10`）、`--stage bo1|bo3|all`、`--max-matches-per-run N` 分片断点续训（`--resume`）与 `--drive-sync-dir` 持久化。

## 2. 免费 Google Colab 典型流程

```bash
# 1) Colab 单元安装 Linux 必需依赖
sudo apt-get update && sudo apt-get install -y --no-install-recommends bubblewrap mono-complete sqlite3

# 2) 先跑 10 局试运行的只读预演（无需 GPU 授权）
PYTHONPATH=src:. python3 -B cloud_training/trial_10_games.py --dry-run

# 3) 导入原生包与宿主 manifest 后，先跑冻结首局再跑 10 局试训（同步到 Google Drive）
PYTHONPATH=src:. python3 -B cloud_training/trial_10_games.py \
  --mode trial-10 --host-spec /content/drive/MyDrive/ygo-kito/host-2207.json \
  --device cuda:0 --drive-sync-dir /content/drive/MyDrive/ygo-kito/checkpoints --authorize-trial
```

## 3. 切换至 SSH 云算力扩大规模

```bash
# 在 SSH Linux CUDA 主机（建议 tmux 内）分段拉起全量 600 BO1 + 400 BO3 训练
PYTHONPATH=src:. python3 -B cloud_training/full_formal_training.py \
  --period 2022-07 --stage all --bo1-matches 600 --bo3-matches 400 --self-play-ratio 0.25 \
  --max-matches-per-run 40 --host-spec /data/ygo-kito/host-2207.json \
  --state-root /data/ygo-kito/state-2207 --resume --device cuda:0 --authorize-formal-training
```
