# full18 / b19 已完成训练的收尾修复

2026-11-14。本次直接修复实际运行树 `N:\YGO-Kito\_publish_20261030`（`codex/coordinator`），保留其他任务已有的未提交工作。未重新训练、未改权重、未激活模型，未开展速度优化，未提交或推送。

## 原因与接入

`base-full18-20261111-b19-001` 已完成20轮、600次更新。原 attempt-0003 在校准及 test 预测保存后，因 `metrics.axis_set_metrics` 将匹配补成方阵并拒绝大于256，导致后处理失败。实际独立测试中，已标注记录可出现1个真值轴、323个自然候选。

- [metrics.py](../../src/ygo_kito/multifactor/metrics.py) 改用完整矩形匈牙利匹配；保持最大总成员IoU的一对一目标。所有未匹配真值/预测仍计入FN/FP，保留原报告的补位匹配形状；不截断候选、不改变分母、候选映射或未知处理，不增加依赖。
- [postprocess_v3.py](../../training/axis_generic/postprocess_v3.py) 是禁止训练的独立收尾入口。验证原automatic实现身份、配方、数据/分区、最新完成游标和最佳指针，持有automatic与training两个实际消费者的锁，只使用inference加载及原postprocess逻辑，不调用fit/train/save。
- [PowerShell入口](../../scripts/axis-generic-training.ps1) 新增互斥的 `-PostprocessOnly`。原automatic源码、训练器、网络、配方及绑定未修改。
- 独立进程显式复现原自动链从fit继承的 `seed_everything` 与 `torch.use_deterministic_algorithms` 设置。本轮为seed261114、deterministic=true、cuDNN deterministic=true/benchmark=false。attempt-0004中新生、未恢复该设置的两份历史回顾工件保留在 `postprocess/attempt-0004-inference-defaults` 并标明superseded；最终历史回顾由attempt-0005重算。原validation/test预测及校准始终保留复用。

只收尾命令：

```powershell
& 'N:\YGO-Kito\_publish_20261030\scripts\axis-generic-training.ps1' -Config 'N:\YGO-Kito\data\axis_generic\v3\full18-20261111-b19-001\config.automatic.v3.json' -PostprocessOnly
```

## 第18轮选择核查

真实配置为 `selection_metric=source_macro_accuracy`、`minimum_improvement=0.002`，改善必须严格大于已选分数加该阈值，且同一改善条件控制早停计数与选中权重。第18轮为0.9252141530724143；第19轮虽达到最高观测值0.9262960521021285，但仅提高0.0010818990297142，小于0.002。因此保留第18轮是原配方的正确行为。第18、19、20轮checkpoint内best_file/best_score与最佳指针一致，未改选第19轮。

## 最终运行与保护

最终attempt-0005于 `2026-11-14T06:56:50.697083+00:00`（香港14:56:50）退出0。

1. state与summary均为complete，当前error清除，postprocess.status=complete。
2. 预留组校准、test和retrospective_test都有完成工件/事件。
3. automatic_complete记录postprocess_only=true、resumed_completed=true、updates=600；本attempt没有v3_batch、v3_epoch或v3_checkpoint事件。
4. 原621份checkpoint的文件名、大小与修改时间全部一致，latest/best指针和原automatic identity一致。最新完成游标仍为20轮/600更新；收尾使用第18轮/540更新的原选中权重。model_activated与capability_accepted仍为false。

结果位于 `N:\YGO-Kito\data\axis_generic\v3\automatic-full18-20261111-b19-001`：

- `summary.json`、`state.json`、`events.jsonl`、`attempt-0005.log`。
- `postprocess/calibration.json`、`postprocess/test-assessment.json`、`postprocess/retrospective_test-assessment.json`。
- `postprocess-verification-20261114.json` 为最终核对回执；`postprocess-protection-20261114.json` 为修复前checkpoint元数据，不复制权重。

独立test为34条/7组，源宏自然候选召回42.857%，已映射真值17项中缺候选10项；实际323预测轴/323匹配已完整计入。历史回顾为195条/12组，非独立最终测试，源宏候选召回81.667%。完整固定任务macro F1在独立test因5项未覆盖仍为空，历史回顾因state_readiness未覆盖仍为空；完整结果保留raw/calibrated/applied各层，不以covered分数冒充全任务成绩。本次修复没有改变这些评估定义或能力发布规则。

## 验证

本地34个不同定向用例全部通过，0失败/错误/跳过：矩形匹配4项（含小矩阵穷举目标、323候选、空侧、双侧257、映射禁止和全量FP/FN）；专用收尾入口6项（含真实模块CLI、缓存复用、权重不变、完成游标/绑定拒绝、True/False确定性配置）；原固定指标/工作流及完成重启24项。运行环境为现有Python3.10.20/Torch2.2.2，未安装新依赖。PowerShell解析、最终Python语法与定向差异空白检查通过。未运行远程CI或未筛选测试发现。

真实调用链已由现行PowerShell入口执行并取得上述最终工件；改动不留在旁支或退役源码副本。原训练执行书的“不提交、不推送”边界继续遵守。
