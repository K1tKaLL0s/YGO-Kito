# YGO-Kito 轴与泛用认知模块（v1.3.2）Colab 云端训练指南

本压缩包为自包含（self-contained）云端训练包，包含：
- `axis_cognition/`：v1.3.2 完整源码、配置、P0 诊断报告、单元测试与 Colab CLI / Notebook 工具脚本
- `src/ygo_kito/`、`configs/`、`pyproject.toml`、`scripts/prepare_native_engine.py`：依赖核心库
- `datasets/v1.3.2/`：已完成来源组防泄漏切分与审计的 `train` / `dev` / `calibration` / `frozen_regression` / `test`（含 G1–G5）数据集及仅训练集索引
- `migrated_resources/b19_baseline/`：基线 `base-full18-20261111-b19-001` 第 18 轮／540 步冻结权重及参考评估报告
- `resources/databases/`：`cards.cdb`、`effect-blocks-v1.sqlite3`、`lflist.conf`
- `resources/native/`：YGOPro 核心源码（`engine-src/`，含全部 13,579 个 Lua 脚本）及 `engine-build/`
- `resources/replays_sample/`：200 局分层抽样 `.yrp` 实战录像副本
- `BUNDLE_MANIFEST.json`：全文件字节数与 SHA-256 校验清单

---

## 方式一（推荐）：在 WSL 中通过官方 Google Colab CLI 一键云端训练

本机已在 WSL `Chaos-Ubuntu-26.04`（宿主磁盘位于 `N:\CodexData\wsl\Chaos-Ubuntu-26.04\ext4.vhdx`）中安装 `google-colab-cli`（命令 `/home/chaos/.local/bin/colab`）。所有下载的云端权重与报告默认落盘至 `/mnt/n/YGO-Kito/.cache/axis-cognition-colab-outputs/`，不写 C 盘。

### 1. 首次交互式登录授权（仅需一次）
在 WSL `Chaos-Ubuntu-26.04` 终端执行：
```bash
export PATH="$HOME/.local/bin:$PATH"
colab --auth oauth2 sessions
```
按终端提示在浏览器完成 Google 账号授权；也可改用 `--auth adc`（配合 `gcloud auth application-default login` 四个 scope）。

### 2. 检查账号额度与本地压缩包（不申请 GPU，不扣费）
```bash
cd /mnt/n/YGO-Kito/worktrees/ygo-axis-cognition/_publish_20261030
bash axis_cognition/colab/run_colab_cli.sh check
```

### 3. 申请 GPU 运行时 + 传包 + 校验 SHA-256 + 编译 `libocgcore.so` + 跑单元测试
```bash
bash axis_cognition/colab/run_colab_cli.sh start --gpu L4
# 若账号无 L4 额度，可改为 --gpu T4 或 --gpu A100
```

### 4. （可选）先在云端 GPU 跑一次受限烟雾验证并拉回报告
```bash
bash axis_cognition/colab/run_colab_cli.sh smoke
```

### 5. 正式 S1 → S2 云端训练 + G1–G6 / Table 6.3 评估 + 自动拉回权重并释卡
```bash
bash axis_cognition/colab/run_colab_cli.sh formal \
  --arch all \
  --confirm-formal-training \
  --auto-stop
```
- 仅训练某一个架构可传 `--arch plan_c_residual_inductive` 或 `--arch plan_b_fixed_2hop`。
- 若中途想提前备份权重：`bash axis_cognition/colab/run_colab_cli.sh download`。
- **防漏释卡**：无论训练成功或中断，务必确认释放 GPU：
  ```bash
  bash axis_cognition/colab/run_colab_cli.sh stop
  ```

---

## 方式二（备选）：浏览器 Colab Notebook

1. 将 `ygo-kito-axis-cognition-colab-v1.3.2.zip` 上传至 Google Drive（例如 `/content/drive/MyDrive/ygo-kito/`）。
2. 在 Colab 打开 `axis_cognition/colab/train_axis_cognition_colab.ipynb`，选择 GPU 运行时（T4 / L4 / A100）。
3. 依次执行解压、`colab_setup.sh`、单元测试、烟雾试跑，以及显式带 `--mode formal --confirm-formal-training` 的正式训练单元格。
