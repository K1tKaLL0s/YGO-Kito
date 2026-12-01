# 完整源码训练交接：CPU 工程检查与腾讯云启动步骤

本说明供任何有读文件、执行本地命令、UTF-8 stdio 能力的编程 Agent 接续，厂商 SDK 不是依赖。使用完整 Git 检出或[已核验自包含源码包](deployment-preparation.md)，不使用 DP 的 `_work`，也不依赖用户已关闭的本机。先读 `AGENTS.md`、`docs/plans/MASTER-CHECKLIST.md`、`generic-agent-integration.md` 及本文件。用户2026-10-25已授权在设计复核、必要修正和最终CI通过后按PR #1→#2→#3顺序合入main；实际合并状态单列核对，不授权自动合并、部署或付费训练。

这里交付可重复的 CPU 工程检查和训练收件/恢复步骤，**不是正式训练就绪证书**。`formal_training_ready` 保持 false；训练实际规则组合、相应数据/对手及GPU运行另验；PC产品/客户端互操作归后续应用阶段，真实provider为可选补充。本轮不执行原生故障、崩溃复现、未筛选测试发现、付费训练或外部模型调用。

当前软件交付以可调用代码、资源整理导入、训练入口、恢复及自包含交接为目标。此前将GPU实机、性能调优、正式训练或能力验收列为当前开发完成前置的表述有误；它们属于腾讯云第二阶段。用户提供卡组后可进入该阶段，按下列步骤安装目标环境、检查并开展训练；不以尚未进行这些第二阶段工作为由判定软件开发未完成，也不新增泛化门槛。

2207 的 S5、基础 CB 选线和决斗就绪证据见[发布版试跑](coordinator-model-group.md#2207-基础-cb-实测)。历史辅助评价 v1 配方可从 Git 提交 `498bc8e` 的 `configs/training-auxiliary/20261027-pearl2207-v1-retired.json` 查阅。

## 1. 源码、解释器与依赖

从已授权私有仓库取得完整源码，核对提交与 PR 头。保留旧提交以复现旧 checkpoint；不要覆盖用户分支或关闭源码/数据摘要门禁。

```bash
git status --short --branch
git rev-parse HEAD
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements/ci-cpu.txt
```

`requirements/ci-cpu.txt` 固定 Linux x86_64、CPython 3.12 的 CPU 检查环境；CI 的 Python 小版本、runner 和实际版本见 workflow 与测试收据。安装前确认所选平台；CPU wheel 不能充当 CUDA/GPU 训练锁。非此平台需单独冻结依赖，不静默混用。

项目源通过 `PYTHONPATH=src` 使用，不依赖 editable 安装或某个外部 Agent；下列相对命令从完整源码根执行，安全检查脚本也支持绝对路径从异目录调用。标准库提供 JSON/SQLite/unittest；CPU 模型检查必须安装 Torch，缺失不以跳过制造通过。旧 schema4 从空牌表求解所需 **SciPy 1.16.3 已加入 CPU 哈希锁**；已有合法 base 的编辑仍沿用原路径。没有用替代求解策略掩盖缺依赖。

## 2. 安全检查与实际资源记录

```bash
OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 .venv/bin/python scripts/check_merge_candidate.py \
  --output .cache/merge-check
.venv/bin/python scripts/training_handoff.py --root .cache \
  --output .cache/training-handoff.json
```

第一个命令只运行代码中明确白名单，并静态核对 DP 的 `native.py` / guard 及精确批准的时期禁表 hook。Git 检出使用固定提交原件；源码包使用已核验 manifest 和固定 DP SHA，`source_archive_commit` 不充当本地 Git HEAD。日志与 JSON 包含具体分组、依赖、退出状态及排除项；不是全量真实核心回归。该命令不运行 `tests.test_native_response_buffer`、真实 `integration_tests` 或历史 acceptance 故障脚本。源码更新后不要以旧测试数字代替新收据。

正常引擎验收另有实际证据：锁定源码编译、`native-smoke`、40张工程池普通终局与精确 `native-replay` 已完成；明确选取的正常引擎/普通对局/Agent单席位 **16 项测试通过**。见[当前诊断](../reports/2026-10-24-native-current-diagnosis.md)。这并非平台禁止运行普通引擎，也不表示完整珠泪/一般效果、历史规则、PC 或 GPU 已验。旧故障注入/保护页/崩溃复现仍不接续；最终源码需按实际变更复验相应正常路径。

第二个命令只做固定 `status/--help` 启动、依赖版本与锁摘要、现有原生资源的文件哈希校验、硬件和简单墙钟/CPU/峰值 RSS 记录。它不加载原生库或模型，不建/下载引擎，不启动训练。记录中的 `engine_ready_reported` 是原 CLI 声明，不能替代真实引擎验收。脚本退出 0 表示报告成功生成，**不表示资源齐全或正式门槛通过**。

启动耗时只代表启动速度。`reaped_children_max_peak_rss_bytes` 是已回收子进程的最大峰值，不是进程树总内存；控制器 RSS 单列。GPU 显存/占用、真实对局/样本吞吐和 PC 推理时延缺测时明确 unknown，不用 0 替代。stage2 group 已有显式 CPU/CUDA FP32 设备代码接口，但 GPU 尚未实测；腾讯云后续须在实际驱动、机型、批次、采样与完整课程上记录设备压力、速度、数值与恢复结果。

## 3. 牌表、时期与资源准备

已收到三主及六套对手的数字内容，含用户授权的旅鸟Side补版、巳剑最小修正版；原版和修订边界见[用户收件](user-deck-dataset.md)与`configs/user-deck-intake-received-v1.json`。仍缺两对手及实际控制方／运行资格。空模板`configs/user-deck-intake-template-v1.json`保留旧格式，不把历史null夹具追写为当时已收件。图片转录和Library逻辑文本转数字JSON不是原附件字节材料化；作者尾注和源图不随公开配置上传。

2610已改为自主主题、构筑和CB，用户珠泪表只保留可选参考；2207／2210原参考主题不变。[实际课程入口](scenario-course-runner.md)已连接BO3、有效LoRA和恢复，不能把旧批次的“尚无worker”当作当前代码状态。用户2026-10-26明确不重新测时，CPU接管可使用[显式已确认慢档](cpu-takeover-and-selfplay.md)，不伪造当前均值；CloudStudio实测／工件待取得后按来源接收，不能沿用本环境旧“未测”断言远端状态。正式启动仍须实际资产清单与用户通知。

三期为2022-07、2022-10、2026-10；禁表时期和发行截止分别配置，截止仍为2022-09-30、2022-12-31、2026-11-01。第三期含日本当地11月1日当日正式OCG发行，禁表仍为2026-10-01/2026.10。当前最终池仍待到日及来源核验；不得因日期已选就放行未发售卡。已有当前可核子集与未来最终池分开记录，未知卡不放行，不能伪造发行日期填满全库。

每期必须提供固定卡库、发行日期证据、指定节禁表、哈希与来源，且各牌表明确环境。缺失时只返回 pending/blockers，不产出可训练配置。结构合法不等于历史卡池/禁表/规则适用，也不等于对手有合格强度。三期静态预检成功后生成的配置仍不能绕过原生 runtime 兼容检查或准入为正式训练。

原生运行需要 `configs/native-sources.lock.json` 所列版本和 `engine-build/receipt.json` 对应的完整 source/library/cards/scripts/banlist。本云端这些普通工程资源已恢复且正常运行通过；源码包不包含它们，目标主机仍须明确准备并核对，不把旧路径存在当作已传输。现有 lock 是工程 smoke 组合，不是三期历史数据或 PC 兼容锁。[时期 runtime](period-runtime.md) 保留截止、发行允许池和所选禁限节，不能认证旧裁定/勘误或官方来源。

在允许联网构建该锁定组合的Linux主机上，先具备系统Git和C++17的`g++`，再显式执行既有准备脚本。脚本获取lock列明的源码并本地编译，不下载可执行文件；已有库默认拒绝覆盖。以下普通检查不运行故障实验：

```bash
PYTHONPATH=src .venv/bin/python scripts/prepare_native_engine.py --root .cache
PYTHONPATH=src .venv/bin/python -m ygo_kito native-smoke --root .cache --seed 7
```

已有数据可先按[来源索引审计](historical-listing-audit.md)生成逐期报告；未知发行日期不放行。若仅一期资料齐备，可明确配置`scope: "selected-period"`运行其工程课程，未选时期保持未验证且不能调用；不必先补齐未来2026。完整3＋8收件仍用默认whole-plan严格模式。冻结模型的来源/推理迁移和[第三方桥接准备](static-windbot-bridge.md)各自保留资格边界，后者不是非LLM基线依赖。

本轮新增交付范围另要求[维护范围全部机器人](maintained-bot-deployment.md)，不能以旧dsh目录或少量示例替代。固定来源、许可证、全部Executor/配套牌表与可校验获取入口均在该说明；源码注册与真实C#加载/对局资格分开。当前云端已获限定第三方执行批准，但Mono安装被系统权限与签名源代理403阻断，未编译/运行WindBot；[精确回执](../reports/2026-10-25-bot-toolchain-block.json)不是继续等待用户授权。腾讯主机接续须先核自身工具/网络条件，不能绕过当前拒绝，也不把失败项静默省略。已有本地Python规则/冻结模型基线保持独立。

后续软件接续已补[逐来源资格检查](bot-qualification.md)、独立Monarch506完整桌面变体及结构化构建失败记录。默认资格命令只读全部来源/原配牌表；真实审计/Mono具备后才显式正常运行，失败阶段、未知启动结果与原配YDK在所选工程禁表的拒绝分别显示，不等待正式3＋8也不编造它们。构建输出或资格报告路径须先可独占写入；既有报告不覆盖。驱动身份绑定完整递归Python源码树，新增/删除/改动helper都会使旧身份失效，原检查点和native/guard门禁未放松。

历史全库另交DP采集时，使用[实际卡库、禁限和发行清单格式](card-data-collection-contract.md)，不更改训练schema或把公开未发售卡提前放行。跨期继承用[显式四角色权重初始化](group-initialization.md)，与同run完整恢复分开；不关闭旧绑定门禁。

## 4. Agent 启动、任务控制与恢复

无训练权限的默认读取入口：

```bash
PYTHONPATH=src .venv/bin/python -m ygo_kito agent-serve \
  --role monitor --root .cache --state-root .cache/training
```

用 `agent_driver.Client(StreamTransport(...))` 发 UTF-8 JSON Lines；先取 capabilities，再查 runs.list/runs.read。接口是厂商无关本地协议，`provider_connected:false` 应原样保留。测试 backend 标记 `local_contract_fixture`，不能当作 CodeBuddy/DeepSeek/腾讯云已接通。

训练后端默认关闭。以下是**执行授权、资源与对应门槛具备后**的现有 CPU 工程启动命令，不在交接检查中自动执行：

```bash
PYTHONPATH=src .venv/bin/python -m ygo_kito agent-serve \
  --role trainer --root .cache --state-root .cache/training \
  --local-cpu-control --local-training-config configs/group-runner-v1.json
```

`configs/group-runner-v1.json` 是有界 CPU 工程配方，不是用户 3＋8 正式课程。`--local-cpu-control` 是已有宿主选择开关的名称；四模型 group 路径读取宿主配方中的设备字段。单角色 `duel-train`、`build-train` 默认 CUDA，原 `*-train-cpu` 作为同一实现的 CPU 回归别名保留。本地课程的独立环境、显式状态迁移和恢复入口见 [CUDA 操作说明](cuda-runtime.md)。RPC 不能指定 shell、文件、设备/provider 或替换配方。

stage2 group 的 CUDA 配方在保留原任务/分区配置后显式加入：

```json
{
  "execution": {"schema_version": 1, "device": "cuda:0", "dtype": "float32"},
  "allocated_gpu_count": 1
}
```

这只是需要加入完整 group recipe 的字段示意，不是独立可用配方。`allocated_gpu_count` 必须是宿主实际已分配数量，CUDA为1–8；默认 CPU为0，不能从可见设备数猜计费数量。CUDA不可用、设备不匹配或精度不支持时拒绝，不能自动降到CPU。GPU主机使用独立 CUDA 哈希锁；CPU锁仅用于软件回归。实际环境、模型更新恢复与完整 group 课程结果分别按相应回执记录。

在已有腾讯云主机完成相应预检后，将宿主已核实的完整配方放至 `.cache/approved-group-recipe.json`，仍用同一固定协议入口：

```bash
mkdir -p .cache
PYTHONPATH=src .venv/bin/python -m ygo_kito agent-serve \
  --role trainer --root .cache --state-root .cache/training \
  --local-cpu-control --local-training-config .cache/approved-group-recipe.json \
  2> .cache/trainer-stderr.log
```

保持 stdio 连接，由参考 `Client` 依次能力发现、`training.prepare`、查询当前 revision，再提交 `training.control/start`。自动生成的 worker 日志在 `state-root/runs/<run_id>/worker-<generation>.log`。三期正式配方还需按[训练输入](training-input.md)与[时期宿主](period-runtime.md)填写 `period_inputs`、task、真实对手与隔离信息；不能仅修改工程配方的设备和期别名称就开始正式课程。

| 当前状态/动作 | 正确接续 |
| --- | --- |
| 新任务 | `training.prepare {run_id}`；成功后查 state/revision/checkpoints。prepare 不具有 control 的 ID 缓存语义；丢失答复先查状态，不重新造任务。 |
| created | `training.control {run_id,operation:"start",expected_revision}` |
| running | pause/save_checkpoint/stop，先读最新 revision；不争抢正在运行的 worker。 |
| paused | resume，使用当前 revision 和新逻辑动作 ID。 |
| failed | 先 `training.recover {run_id,expected_revision}`，核验后 paused，再 resume；不能直接 resume。 |
| 同一次 control 重试 | 保留相同 ID 和完全相同参数，跨 Client/Bridge 读取持久结果；不要换 ID 再执行。 |
| uncertain | `retry_allowed:false`，先查状态/检查点，不能自动重试。 |

恢复前可只读检查登记字节：

```bash
.venv/bin/python scripts/training_handoff.py --root .cache \
  --state-root .cache/training --output .cache/resume-inventory.json
```

它复用 RunMonitor 检验长度与 SHA，不反序列化；无检查点为 unknown，空或损坏为 false。**字节完整不等于可恢复**：真正恢复仍由既有后端检查源码/资源/任务/特征、四模型/适配器/优化器/RNG、已消费阶段和数据索引。新检查点成对绑定设备元数据与设备 RNG；旧检查点缺设备字段只按 CPU 解释，不能隐式迁移 CUDA，CPU/CUDA或设备索引变化需另行明确迁移方案。保留整个 state-root 的 SQL、checkpoint、sidecar、阶段清单和数据分片，不能只复制 weights；完整已提交边界之外的原生半局不支持恢复。不要修改旧 receipt 或禁用绑定来迁移。

## 5. 日志、权限与后续验收

保存源码提交、依赖锁/实际版本、测试日志/回执、handoff JSON、run ID、只读状态/指标、worker 日志及整目录恢复材料。真实牌表、私有轨迹和权重留获准存储，PR 只放允许的聚合证据；对手角色不能读取 trainer 文件/工具。应用角色不是管理员权限沙箱。

基础云端训练不依赖PC产品或真实provider。进入第二阶段后，2A在获准的实际主机安装GPU锁，进行有界数值/采样/恢复/资源验证与吞吐小试；这些是训练启动步骤，不是当前软件开发完成前置。2B逐期导入并核对其发行/禁表/规则来源、真实牌表与对手隔离；三个截止已定，2026-11-01最终卡池仍待到日及来源核验。独立能力统计/分类校准在相应评估前冻结，正式训练和能力验收也属于第二阶段；PC标准回放、UI及本地性能归阶段3。DeepSeek等provider只用于其专属可选路径，不能成为无LLM基线启动条件。G-01/G-02的整体目标不因工程通过自动勾选，未进行第二阶段训练也不否定当前软件交付。现有本地 stop 不能证明腾讯云计费停止。保留已有简单资源/用量记录，不新增精密预算系统。Codex 剩余额度须当前实查，≤20% 保存停止，不使用重置卡。

当前默认计划仍用原schema/文件路径`training-plan-v1.json`，plan_id升为three-environments-v2并移除PC产品P-01前置；旧计划可读且不改原始字节/账本摘要，预检按有效训练门槛解释。价格/预算计算、实际云资源采购与付费启动能力没有因此改变。

## 6. 2026-12-02 正式训练前就绪与 Colab / SSH 执行约定

- **期别与算力策略**：正式训练配置文件已落地为 `configs/formal-training-2207-2210-v1.json`，操作手册见 `docs/development/colab-formal-training.md`；优先推进 2207 与 2210（BO1/BO3 使用既有 YGOPro 人机，BO3 允许混入自对抗），`2026-10` 暂缓至本地卡库更新后由模型自主选题（第三主参考 `main-03` 明确弃用）。主算力采用 Google Colab（Drive 持久化检查点），扩容/长跑接续采用 SSH 云 Linux GPU 平台。
- **只读预检工具**：使用 `scripts/colab_formal_training_preflight.py --config configs/formal-training-2207-2210-v1.json` 校验配置、CB 评分版本（`common_fork_own_resources_v2`）、Python/CUDA 运行态及 `training.hold.json`（仍保持 `formal_training_authorized_now: false`）。
- **课程恢复路径修复与旧检查点边界**：`scripts/local_foundation_course.py` 已增加 `resolve_course_period_environment`，在复用本机 `N:/YGO-Kito/_local_cpu_20261027` 符号链接缓存时绑定解包后的非符号链接原生资产并通过 `PeriodBuildAssets` 路径校验；同时实测确认 2026-11-11 遗留检查点 `2207-course-006-cuda` 在 `ScenarioCourse.restore_latest()` 阶段会因 `binding.rules_sha256` 变更触发 fail-closed 拒绝静默回滚，需在正式开训前决定「以新 2207 干净起点开训」或「为 11-11 检查点执行显式迁移」。
