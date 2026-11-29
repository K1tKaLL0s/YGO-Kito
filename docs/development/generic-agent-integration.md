# 通用编程 Agent 接入说明（厂商无关）

本文件说明一个**具备文件读取、命令执行与进程通信能力的编程 Agent** 如何接管本项目，
不绑定 CodeBuddy、DeepSeek、DSH 或任何 SDK。CodeBuddy 只作为仓库内已有的一个具体适配
示例出现在 `coding_agent.py`，不是运行依赖。

**接口存在不等于已接通。** 本地参考宿主和完整项目 stdio 已实测；真实外部
provider、腾讯云实例均**未验证**，见 §9。普通真实核心已在当前云端重新构建并跑通合法对局、精确回放及正常接口回归，见[当前诊断](../reports/2026-10-24-native-current-diagnosis.md)。这些结果没有把 fixture 客户端变成真实外部模型，也不改变下文 RPC 的固定权限。

**集成与启动前提。** 本说明中的 CLI 命令需在完整项目中执行。独立交付中的 `_work/` 仅为审查与选定测试准备的局部源码副本，不含 `src/ygo_kito/cli.py`、`src/ygo_kito/__main__.py`，不能直接按独立安装包启动。应用原生响应修复时，`native.py` 与新增 `native_response_guard.py` 必须作为同一组集成；守卫依赖项目现有的 `native_protocol.NativeError`，无需新增第三方依赖。

**当前整合接续。** DP `a7085e2` 与构筑 `9958769` 已在 `codex/integration-merge-prep` 保留历史整合；最新 manager 构筑入口见 §11，[合并准备报告](../reports/2026-10-24-merge-preparation.md)区分本地CPU证据、历史DP结果与CI。先读仓库 `AGENTS.md`。当前不运行原生故障复现或未筛选测试发现。

## 1. 宿主需要什么能力

| 能力 | 说明 | 缺失后果 |
|---|---|---|
| 读文件 | 读仓库文档、`agent_serve` 的 `--state-root` 产出 | 只能空转 |
| 启动本地进程 | 起 `python -m ygo_kito agent-serve --role ...` | 无法通信 |
| UTF-8 JSON Lines 收发 | 每行一个 JSON 对象，`\n` 结尾 | 全部方法不可用 |
| 保留 request `id` | 重试与"新请求"必须可区分 | 控制类操作会重复执行 |
| 处理错误/超时/取消 | 读 `ok:false` 的 `error.code` | 会把拒绝当成成功 |
| 遵守本地文件与进程权限 | 不越出获批目录 | 角色隔离失效 |

**不需要**：MCP、特定插件、LLM SDK、云账号。网络也不是必需——除下载源码与依赖那一次。

## 2. 传输与信封

传输是**本地 stdio 上的 JSON Lines**，不是 HTTP、不是 MCP。

请求一行：

```json
{"schema_version":1,"id":"req-1","method":"capabilities","params":{}}
```

成功：

```json
{"schema_version":1,"id":"req-1","ok":true,"result":{...}}
```

失败：

```json
{"schema_version":1,"id":"req-1","ok":false,"error":{"code":"PERMISSION_DENIED","message":"method unavailable to this fixed role"}}
```

约束（已在 `dispatch` 中强制）：

- `schema_version` 必须为 `1`，信封不接受多余字段。
- `id` 必须匹配 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`。**方法名含点，不能直接用作 `id`**；
  参考驱动会把点替换成 `-`。
- 解析失败时服务端回 `id: null` 的 `INVALID_REQUEST`。
- 单行上限 1 MiB，超过即断开。

**传输层错误统一为 `ProtocolError`**：对端关闭、该行不是合法 JSON、读管道不是 UTF-8、
或写管道无法以 UTF-8 编码请求，都由参考驱动转成 `ProtocolError`（保留 `from error` 因果链），
不会把 `JSONDecodeError`/`UnicodeDecodeError` 泄漏给宿主。服务端回的 `ok:false` 则是
`RemoteError`，带稳定 `error.code`。

## 3. 角色与权限表（固定，不可由请求指定）

角色是**宿主启动参数**，不是请求字段。`method` 不在本角色集合内即 `PERMISSION_DENIED`。

| 角色 | 方法 | 个数 |
|---|---|---|
| `monitor` | `capabilities`, `runs.list`, `runs.read`, `runs.metrics`, `checkpoints.read`, `opponents.summary` | 6 |
| `trainer` | monitor 全部 + `training.prepare`, `training.recover`, `training.control` | 9 |
| `manager` | monitor 全部 + `environment.runtime`, `environment.register`, `deck.import`, `deck.read`, `opponent.register`, `coding.prepare_handoff`, `construction.plan`, `construction.run`, `construction.start`, `construction.continue`, `construction.progress`, `construction.cancel` | 18 |
| `opponent` | `capabilities` + `duel.open`, `duel.next`, `duel.status`, `duel.submit_action`, `duel.close`, `cards.lookup` | 7 |

去重合计 27 个方法（四个角色共享 `capabilities`）。

要点：

- **只有 `trainer` 能控制训练**；只有 `opponent` 能碰 `duel.*`；两者交集为空。
- `opponent` 不能写注册表、不能读 `runs.*`，因此拿不到训练私有记录。
- **角色参数不是系统沙箱。** 若同一宿主进程同时具备 shell、文件与 manager/trainer 工具，
  它可以绕过角色读取不该看的状态。真正的隔离依赖宿主权限，见 §8。

## 4. 能力发现

```json
{"schema_version":1,"id":"cap-1","method":"capabilities","params":{}}
```

返回 `api`（`ygo-kito-local-json-v1`）、`transport`（`json-lines-not-mcp`）、`role`、
`methods`（本角色可用方法排序列表）、`training_backend_configured`，以及恒为 `false` 的
`provider_connected` / `model_verified` / `provider_invocation_implemented` /
`cloud_resource_control_implemented`。

**请以 `methods` 为准，不要硬编码方法表**——上面的角色表是本版快照。

## 5. 任务接续与监控（`monitor` / `trainer`）

`runs.list` 返回每个运行目录的完整快照，字段固定：
`schema_version`, `run_id`, `state`, `revision`, `model_versions`, `metrics`,
`checkpoint_ids`, `source`。

`state` ∈ `created | running | paused | completed | failed | stopped`。
`revision` 单调递增，服务端拒绝不前进的写入。

**识别续作候选**（参考驱动 `Client.resumable_runs()` 已实现同一判定）。
关键在于：**`failed` 不能当作可直接恢复**，它必须先过 `training.recover`，因为
`training.control` 的 `resume` 只在 `paused` 下合法。

| 状态 | 是否列入候选 | `resumable` | `requires_recovery` | `next_step` |
|---|---|---|---|---|
| `created` | 是（需有 checkpoint） | `true` | `false` | `training.control` / `start` |
| `paused` | 是（需有 checkpoint） | `true` | `false` | `training.control` / `resume` |
| `failed` | 是（需有 checkpoint） | **`false`** | **`true`** | `training.recover` / 无 operation |
| `running` | 否 | — | — | 属于持有活进程的一方，绕过它去续作会争抢同一份状态 |
| `completed` / `stopped` | 否 | — | — | 终态 |

每条候选还带 `revision` 与 `expected_revision`（同值），供直接填入控制请求；
`failed` 候选的 `expected_revision` 就是 `training.recover` 要的那个值。
丢弃 `failed` 候选是不对的——那会把"需要恢复"的工作藏起来；正确做法是列出它、
标明 `requires_recovery`，再由宿主决定是否先恢复。

`checkpoints.read` 返回 `artifact_sha256` / `artifact_bytes` / `step`，并**实际读取并校验
制品哈希**后返回 `integrity_verified: true`、`deserialized: false`（不反序列化权重）。

### 指标：缺失不等于零

`metrics` 是白名单键的子集，允许为空。已知可采集与当前实际采集并不一致：

| 指标 | 含义 | 当前是否真的被采集 |
|---|---|---|
| `elapsed_seconds` | 墙钟耗时 | 是（`RunReporter.resources`） |
| `process_cpu_seconds` | 本进程 CPU | 是 |
| `process_peak_rss_bytes` | 峰值 RSS | 是，但仅 POSIX；Windows 上缺失 |
| `samples_per_second` | 吞吐 | 由训练模块计算，非 monitor 采样 |
| `cpu_percent` | CPU 占用率 | **白名单允许，但无任何代码写入** |
| `rss_bytes` | 当前 RSS | **同上** |
| `gpu_memory_bytes` | 显存 | **同上**；无 VRAM 总量键 |

因此：**键不存在表示"没采到"，绝不要渲染成 0。** 参考驱动的
`metric_gaps(metrics)` 会把 `present`/`absent` 分开并附注说明，供宿主打印 `unknown`。

## 6. 授权控制（`trainer`）

```json
{"schema_version":1,"id":"ctl-1","method":"training.control",
 "params":{"run_id":"run-a","operation":"start","expected_revision":3}}
```

- `operation` ∈ `start | pause | resume | stop | save_checkpoint`。
- **必须**带 `expected_revision`；与实际 `revision` 不符即 `STALE_STATE`，不做任何操作。
- 状态机：`start`←`created`；`pause`←`running`；`resume`←`paused`；
  `stop`←`created|running|paused`；`save_checkpoint`←`running|paused`。
- 同一 `id` + 同参数重放返回缓存结果（幂等）；同 `id` 换参数 → `control request ID conflict`。
- 同一 `(run_id, revision)` 只能预留一次控制操作。
- 执行结果不确定时返回 `{"execution":"uncertain","retry_allowed":false}`——**不要自动重试**。

**不会默认启动付费资源**：未附加训练后端时直接 `TRAINING_BACKEND_NOT_CONFIGURED`，
不执行任何操作；即使执行，回执里 `cloud_billing_stopped` 恒为 `false`，因为本地 worker
停止无法证明腾讯云实例已停止。

## 7. 卡组、环境与时期（`manager`）

当前接口**已经支持**后续配置三期资料，但没有内置任何一期数据。

### 7.1 注册环境

```json
{"method":"environment.register","params":{
  "environment_id":"ocg-2022-07","versions":{...},"authority":"community",
  "release_cutoff":"2022-09-30"}}
```

- `release_cutoff` 为 ISO 日期或 `null`。**`null` 当前语义是"当前/未限定"，不是"未知"**。
  2026期已选2026-11-01，但日期已选不等于最终卡池已冻结；不能用null或猜测发行记录规避准入。
- `authority` ∈ `custom | community | official`。
- 返回值含 `validation`、`runtime_compatible`、`historical_rules_verified`（恒 `false`）。
  只有与运行时资源完全一致的 `custom` 环境才可能 `runtime_compatible: true`。
- 已确认设计§7规定2022-07→2022-09-30、2022-10→2022-12-31；2026-10现已选2026-11-01，含日本当地（JST）当日正式OCG发售，禁表仍2026-10-01/2026.10。截至2026-10-25仅date_selected，11月1日JST当日及之后仍须按实际正式发行和可信来源核对最终池，未知保持pending。不能把未核实逐卡发行来源误写成用户尚未决定日期；历史收件中的null保留原有语境。

### 7.2 导入卡组

```json
{"method":"deck.import","params":{
  "deck_id":"tearlaments-2022-07-a","environment_id":"ocg-2022-07",
  "source":"user_provided","format":"ydk","content":"#created by ...\n#main\n..."}}
```

- `format` ∈ `ydk | json`；`json` 时 `content` 为 `{"main":[...],"extra":[...],"side":[...]}`。
- `source` ∈ `engineering_fixture | user_provided | external_submission`。
- 解析 `.ydk` 时分区标记**必须是** `#main` / `#extra` / `!side`；其它 `#` 开头行被静默忽略。
- 校验：卡号存在于固定卡库、张数规则（主 40–60、额外 ≤15、副 ≤15、同名上限）；
  仅当环境 `runtime_compatible` 时才套用禁限表，否则**不套用禁限表**。
- 落库：`sha256`（对规范化卡表）、`validation`、`runtime_compatible`、
  `historical_rules_verified:false`、`user_acceptance_verified:false`。
- **幂等/冲突**：同 `deck_id` + 同内容可重放；同 `deck_id` + 不同内容 →
  `registered resource conflict; use a new version ID`。不会静默覆盖。

### 7.3 旧 registry RPC 的范围

以下只描述`deck.import`兼容路径，不是当前分期训练收件/宿主的状态。正式来源、发行允许池和时期绑定使用[训练收件](deck-intake.md)、[训练输入](training-input.md)及[分期宿主](period-runtime.md)；该RPC不能把登记成功提升为历史训练资格。

- 只保存解析后的卡表与规范化哈希，**不保存 `.ydk` 原文**，牌表原始字节/注释/顺序会丢。
- 内容哈希不是记录键，无版本链、无法按哈希去重。
- 该旧RPC不消费命名时期与发行manifest；三期实际来源绑定由独立训练输入完成。
- 未区分"结构合法"与"该期卡池合法"：`allowed` 池参数从未由导入路径传入。
- 该旧RPC仍使用`native.banlist_limits`的默认2026.10；分期宿主另行严格选节，不借此默认值验证历史牌表。

## 8. 对手席位（`opponent`）

```json
{"method":"duel.open","params":{}}
{"method":"duel.next","params":{}}
{"method":"duel.submit_action","params":{"state_version":"<上一窗口返回值>","action_id":"choice-3"}}
{"method":"duel.close","params":{}}
```

- `duel.open` 使用宿主配置的席位（0/1）与固定构筑，返回首窗口。
- `duel.next` 返回 `terminal`、`state_version`、`timeout_seconds`、`request`（含
  `actions`，即本席位合法动作）、`provenance`。
- `duel.submit_action` 必须回传当前 `state_version`；**不匹配即 `STALE_STATE`，动作不生效**。
- 超时或非法 `action_id` 时，服务端用确定性回退动作推进，并返回
  `accepted:false`、`fallback_applied:true`、`reason:"timeout"|"illegal_action"`。
  **回退不得计为模型决策，也不得作为有效训练样本**；该事件写入注册表审计。
- 席位信息只含本席位合法 DTO；对手手牌身份、牌序、种子不出现在返回中。

**本轮未验证**：`duel.open` 需要完整原生资源（`engine-src`、`libocgcore.so`、Lua、
`cards.cdb`）。本机没有这些，故上述动作序列的真实运行**未执行**；`STALE_STATE` 与超时
回退的**引擎内路径未验证**。同类校验在 `training.control` 上已用独立测试覆盖
（`STALE_STATE`、状态机、幂等）。

## 9. 参考驱动与独立测试

`src/ygo_kito/agent_driver.py` 是无依赖的参考客户端：

```python
from ygo_kito.agent_driver import Client, StreamTransport
client = Client(StreamTransport(proc.stdout, proc.stdin))
client.capabilities()               # 能力发现
client.resumable_runs()             # 可续作任务
client.metric_gaps("run-a")         # present/absent，缺失不填零
client.training_control("run-a", "pause", expected_revision=7, request_id="ctl-pause-1")
```

三层返回对象不要混用：

| 调用 | 返回 |
|---|---|
| `runs.metrics` / `client.metrics(run_id)` | `{"run_id", "revision", "metrics": {...}, "source"}`——读数在 **`metrics` 键下** |
| `metric_gaps(metrics_object)` | 只接受上表里 **`metrics` 的值** |
| `client.metric_gaps(run_id)` | 内部取 `snapshot["metrics"]`，推荐用这个 |

把整个运行记录直接传给 `metric_gaps` 会被判为 `ProtocolError` 而**不会**静默返回"全部缺失"。

**重试语义**：默认 request id 每次调用都不同（含每客户端随机前缀，两个客户端不会撞号）。
需要幂等的操作（尤其 `training.control`）必须**显式传同一个 `request_id` 重试**；
换新 id 会被服务端当作第二次尝试，撞上"同一 revision 只能预留一次"。

`LoopbackTransport(dispatch)` 可在同进程内驱动真实 `AgentBridge.dispatch`，用于契约测试。

独立测试：`tests/test_agent_contract.py`（22 项，全通过），覆盖信封校验、能力发现、
全角色×全方法的权限拒绝矩阵、未知方法、空状态根、无后端时控制不执行、可续作判定、
指标缺失语义、传输关闭、磁盘/编码回归、路径穿越拒绝。

## 10. 仍依赖真实宿主或资源的项目（未验证，勿视为通过）

以下按各自阶段接续，不是当前软件开发完成的共同前置。当前交付可调用代码、资源导入、训练入口和恢复交接；用户提供卡组后进入腾讯云第二阶段，安装GPU锁并进行实机检查、调优、训练及能力验收。PC归阶段3；真实provider只影响选择它的可选路径。

1. 任一实际编程 Agent 宿主（CodeBuddy/DSH/其他）的端到端调用与权限隔离。
2. `duel.*` 全链路：需完整原生资源；含 `STALE_STATE`、超时回退的真实引擎路径。
3. 真实 `deck.import`：需 `cards.cdb` 与 `lflist.conf`。
4. 腾讯云部署、计费停机确认、吞吐与硬件压力。
5. 3 套主构筑与 8 套对手构筑（尚未提供，接口已预留，未虚构内容）。
6. 2026期截止已选2026-11-01（含JST当日正式OCG发售），最终卡池仍待到日及来源核验；不是等待用户重新选日期。

补充收件入口：`deck_intake.py` 与[3＋8收件说明](deck-intake.md)对三个时期分别核对显式截止、供给的卡库/发行清单/指定禁表节并保留编号映射，补足§7所列历史输入预检缺口。它只写独立不可运行的准备记录，不替换现有`deck.import`或关闭其runtime门禁；缺用户数据不制造成功。完整源码依赖、恢复与资源采集见[训练交接](training-handoff.md)，安全白名单与远端Actions见[CPU CI](safe-cpu-ci.md)。

## 11. 构筑逻辑、分类器与本地 Agent 的实际接续

宿主构筑控制器沿 S0—S5 运行，按宿主固定输入和资源评价候选及参考。同步和持久化会话均返回实际构筑结果或停止原因。2026-11-02 的骨架、优化、反馈与基础 CB 接线记录保留历史。 [S0—S6 设计](../current/design.md#3-构筑流程) · [原接线报告](../reports/2026-11-02-construction-role-basic-cb.md)

Gemini 2207 的 S5 交接由可信宿主通过 `coordinator-work-run --run-basic-cb` 核查。决斗从 `routes` 消费正式入口选中的原生主干。`route_selection` 和 `random_endpoint_estimates` 分别保存选线依据和条件收益。 [宿主命令与实测](coordinator-model-group.md#gemini-2207-发布交接)

2026-11-01：现有宿主控制器的填卡主流程已自动采用两层评价和配置比较，无须新RPC开关。逐候选记录位于`phase.stage_3.candidate_trace.candidates[*].layer_evaluation`，选择理由位于`layer_selection`，最终`construction_candidate`携带所选评价。正常目录来源缺少具体执行条件时保留unknown；宿主代码可提供`layer_context_provider`，RPC不能选择provider或任意文件。原模型分数、训练/native权限及checkpoint绑定不变，详见[接线说明](../reports/execution/2026-11-01-construction-layers-implementation.md#11-主流程接线机械执行补充)。

现在可用的调用链是 **DP `Client` → JSON Lines/Loopback → `AgentBridge` manager → `HostConstructionBackend` → 已有分类器/构筑控制器/统筹网络**。这证明本地协议和CPU代码组合，不证明CodeBuddy、DeepSeek、DSH等实际外部模型已经连接。

完整云端检出的最小启动：

```bash
cd /workspace/YGO-Kito-construction
PYTHONPATH=src /workspace/YGO-Kito/.venv/bin/python -m ygo_kito status
PYTHONPATH=src /workspace/YGO-Kito/.venv/bin/python -m ygo_kito agent-serve \
  --role manager --state-root .cache/agent --root .cache \
  --construction-config path/to/approved-host-config.json
```

`status`退出0只表示程序能启动；当前一般引擎仍 `ready:false`。不带 `--construction-config` 也可启动，构筑RPC明确 `CONSTRUCTION_BACKEND_NOT_CONFIGURED`。不要以 `_work` 目录或关闭本机的路径替代完整检出。

宿主配置严格为：

```json
{
  "intent_model": ".cache/approved/intent.json",
  "binding_data": ".cache/approved/binding.json",
  "logic_checkpoint": ".cache/approved/graph.weights",
  "device": "cuda:0",
  "runtime": {"mode": "online", "seconds": 600, "slice_seconds": 30, "iterations": 4}
}
```

`intent_model` 和 `binding_data` 必需，`logic_checkpoint`、`device`、`runtime` 与 `reference_id` 可省略。文件路径含符号链接解析后须位于 workspace 内。分类器在宿主配置时加载，卡库和审核表在构筑时加载。省略图检查点时使用明示的随机初始化评分器。已有检查点需要任务、图词表与特征绑定一致。宿主通过 `reference_id` 绑定既有 `configs/user-deck-references` 对照，候选与参考分别评价，检查点身份包含参考文件摘要。

持久会话默认 `development`，每片 30 秒、4 轮，开发模式按片持续推进。`online` 可配置总时间，默认 600 秒，到期停止新增候选，完成在途评价和准入。`iterations` 接受 1 到 64。`seconds` 仅适用于 `online`，续接使用剩余预算。配置由宿主选择。

```python
from ygo_kito.agent_driver import Client, StreamTransport
client = Client(StreamTransport(proc.stdout, proc.stdin))
caps = client.capabilities()
if caps.get("construction_backend_configured"):
    plan = client.call("construction.plan", {"request": "以堆墓为构筑目标"})
```

`construction.plan`仅接收 `request`，返回真实模型分数、拒判理由和阶段路由。未训练、低置信或OOV保留第一阶段，不用词典固定分数替代模型。

`construction.run` 和 `construction.start` 接收 `request`、`task`、`required_tags`，可选 `base`、`scopes`、`feedback`。`task` 使用 BuildTask DTO，`base` 使用 main/extra/side 牌表，`scopes` 带字段或种族来源，`feedback` 为 source/message 数组。宿主绑定资源、模型、provider 和权限。 [构筑说明](construction-logic.md)

构筑 RPC 使用目录绑定、两角色评分和统筹网络，`verifier` 与统筹账本宿主均为空。`engine_validation_not_run` 和 `construction_unresolved` 保留实际未满足项。资源缺失或图检查点无效时，同步调用返回 `CONSTRUCTION_RESOURCES_UNAVAILABLE`，持久会话在进度中报告 `failed` 和错误。缺少构筑资源时仍可用 `construction.plan`。

`construction.run` 保留同步调用，每次从新的目标会话开始。持续运行使用下列方法。

| 方法 | 参数及结果 |
| --- | --- |
| `construction.start` | 接收任务参数，返回 `session_id`、`attempt`、`revision` 和进度。同一信封 `id` 与相同参数的重试返回原会话。 |
| `construction.progress` | 接收 `session_id`。读取状态、最近安全版本、停止原因、阶段进度、候选和评价 ID。 |
| `construction.cancel` | 接收 `session_id` 和 `attempt`。向对应尝试发暂停信号，待安全提交后进度为 `paused`。 |
| `construction.continue` | 接收 `session_id` 和当前 `revision`。从未达标且非活动的会话继续，同一信封 `id` 与版本的重试复用该次请求。 |

Python 客户端可通过 `Client.call(..., request_id=...)` 复用原信封 ID。宿主在 `state-root/construction/<session_id>/kernel.json.gz` 提交任务、模型及资源绑定、候选和计算进度。每个状态根由一个宿主持有，持久会话串行使用模型。服务关闭时暂停并等待已接收会话到安全边界。 [实现及验证](../reports/2026-11-11-design-implementation-repair-runtime.md)

后续编程Agent先读取：`AGENTS.md`、MASTER中CL-00/MP条目、当前合并报告及source commit。用 `coding.prepare_handoff` 可以生成带明确模型ID的接续包，但 `executed:false / model_verified:false`，准备包不会执行外部CLI。选定宿主、真实provider配置和相应授权仍是外部依赖。

本候选安全验证入口：

```bash
OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 /workspace/YGO-Kito/.venv/bin/python scripts/check_merge_candidate.py
```

脚本只运行明确白名单；`tests.test_native_response_buffer`整组和真实integration_tests不在本轮执行范围。**不要改成全量discovery来获取“全绿”**。旧checkpoint的源码摘要会因新增模块/换行变化而失配；保留旧提交复现，不取消摘要门禁。
