# YGO-Kito 轴与泛用认知模块 M1 验收签收与影子上线说明

- **签收编号**：`m1_signoff_20261125`
- **选定版本**：`plan_c_residual_inductive`（`m1_plan_c_v1.3.2_20261125`）
- **当前部署阶段**：**Shadow Mode（影子试运行，`shadow_only=True`）**
- **禁卡表策略**：**默认忽略禁卡表（`banlist_mode="ignored"`），对接上游／下游三大模型后按需传入 `banlist_section`（按需懒加载 `lflist.conf` 共 104 个历史分表，`2011.9.1`–`2026.10`）或自定义 `banlist_limits` 字典**
- **发布工件目录**：`N:\YGO-Kito\.cache\axis-cognition-releases\m1-plan-c-v1.3.2`

---

## 1. 模型与数据口径结论（第 5 轮正式云端训练 + 10 副真实录像盲测）

| 方案 | G1 硬规则 | G2 反事实 | G3 开放召回@10 | G4 结构精确 / 无轴误报 | G5 基础泛化（4分层） | G6 工程边界 | 结论 |
|---|---|---|---|---|---|---|---|
| Plan A（纯规则基线） | 通过 (44/44) | 通过 (60/60) | 1.0000 | 未过 (`0.3365` / `0.3333`) | 未过 (`prec=0.3279`) | 通过 | 仅作退化兜底与对照 |
| Plan B（固定2跳GNN） | 通过 | 通过 (60/60) | 1.0000 | 未过 (`无轴误报 1/15 = 0.0667`) | 通过 | 通过 | 淘汰，仅保留权重档案 |
| **Plan C（残差归纳式图编码器）** | **通过 (44/44)** | **通过 (60/60)** | **1.0000 (MRR 0.9286)** | **通过 (`1.0` / 误报 `0/15`)** | **通过（4组全 `10/10`）** | **通过（42.95 MB / P95 54.87 ms）** | **唯一胜出并签收** |

> [!IMPORTANT]
> 本模块所有评估指标均只代表当前 v1.3.2 协议与测试覆盖范围内的工程放行；Plan C 不使用卡号嵌入，不向推理输入暴露任何 `supervision` 字段。

---

## 2. 独立牌手人工复核记录（2026-11-25）

针对第 5 轮未见真实 OCG 录像与纯泛用压力测试（`real_ocg_10deck_audit.json`），牌手逐项给出结论：

1. 纯泛用杂烩 / 缺件白板+泛用额外不硬凑假轴：**正确**
2. 60 卡烙印（2607 禁表）多卡展开主轴识别 + 杂卡泛用分离：**正确**
3. 刻魔自奏（2610 禁表，含异画标签继承）多轴识别：**正确**
4. 混沌仪式（40 卡以「光与暗的仪式」为核心的多卡仪式轴）：**仅从列出部分，基本正确**
5. 其余未见实战构筑（多雷咪 / 征龙 / 尤贝尔 等）：**正确**
6. 泛用卡与独立单卡分离效果：**仅从列出部分，基本正确**
7. 2607 与 2610 跨时期禁卡表区分：**正确**（并按牌手后续建议升级为：**本模块默认不绑定具体禁卡表，跨时期／环境限制由构筑、决斗、统筹按需注入**）

综合意见：**“初步来看我认为可以尝试投入”** -> 正式签收 M1，准许以 **Shadow Mode** 接入下游试验。

---

## 3. 工件清单与 SHA-256 校验

| 工件 | SHA-256 |
|---|---|
| `s2_plan_c_residual_inductive_best.pt` | `712add188d58b3a1874b6527340860adfe5ba524c913686d8c76483b2b0c9c61` |
| `s2_plan_c_residual_inductive_calibration.json` | `2d5e9469643ad301b600c53bc83fe452c6c8e5892ece291b3a8ea16a1aba8732` |
| `formal_training_report.json` | `a8b916f1484948128a56a7384b5b500752405cde8c86c00988d17f8a5dd0c76e` |
| `real_ocg_10deck_audit.json` | `f6604f743fc7be8df19e985b21f9798dbbdd727f127b414b2f40aff0a18f5da4` |
| `cards.cdb`（当前锁定卡库） | `dbf356fc421dc8f676068255c046e8d4108fb18e7b97bb10cf4fac0dc8cae5cd` |

校准参数：`temperature=3.0`, `rule_blend=0.5`, `emit_threshold=0.6`, `top_margin=1.0`。

---

## 4. 影子运行安全边界、禁卡表解耦与原子回滚机制

- **禁卡表按需注入（默认忽略）**：独立调用时仅依据卡片效果文本、检索／特召／送墓／墓地供给及构筑连接认知“轴与泛用”（`banlist_mode="ignored"`）；当统筹／构筑／决斗需要特定环境约束时，可传入 `banlist_section`（如 `"2022.10"`、`"2026.7"`、`"2026.10"` 或 `lflist.conf` 内任意 104 个分表之一）或直接注入动态 `banlist_limits={card_id: max_copies}`。
- `ConstructionShadowAdapter` 与 `DuelCBShadowAdapter` 始终返回 `"shadow_only": true`，M1 阶段不直接拦截或覆盖主构筑／对局规则系统决策。
- `environment_value` 保持 `{"status": "unverified", "score": None, "uncertainty": None}`；`necessity_status` 保持 `"unknown"`，不把统计共现或推荐度伪装成环境价值或必要性证明。
- `DuelCBShadowAdapter` 强制拒绝任何包含对手暗牌、卡组顺序等隐藏信息的输入键（`ValueError`）。
- 活动清单注册表位于 `N:\YGO-Kito\.cache\axis-cognition-releases\m1-plan-c-v1.3.2\registry\`，若运行期发生异常，调用 `CoordinatorShadowAdapter(registry_dir).rollback()` 即可原子切回 `m0_plan_a_v1.3.2_fallback`。

---

## 5. Python 调用示例（`ygo_kito.axis_cognition`）

```python
from pathlib import Path
from ygo_kito.axis_cognition import (
    AxisCognitionRuntime,
    ConstructionShadowAdapter,
    DuelCBShadowAdapter,
)

rt = AxisCognitionRuntime.from_release_dir(
    Path(r"N:\YGO-Kito\.cache\axis-cognition-releases\m1-plan-c-v1.3.2"),
    Path(r"N:\YGO-Kito\worktrees\ygo-axis-cognition\_publish_20261030\axis_cognition\migrated_resources\databases"),
    device="cpu",
)
c_shadow = ConstructionShadowAdapter.from_runtime(rt)

# 1) 默认模式：忽略禁卡表，纯按文本机制认知轴与泛用
res_default = c_shadow.analyze_shadow(deck_counts)

# 2) 对接三大模型时按需启用特定历史禁表（懒加载 lflist.conf 内任意 104 个分表）或传入实时限制字典
res_2210 = c_shadow.analyze_shadow(deck_counts, banlist_section="2022.10")
res_custom = c_shadow.analyze_shadow(deck_counts, banlist_limits={81439173: 1, 55144522: 0})

d_shadow = DuelCBShadowAdapter.from_runtime(rt)
duel_result = d_shadow.analyze_shadow({"accessible_cards": visible_card_counts}, banlist_section="2026.10")
```
