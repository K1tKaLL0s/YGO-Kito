## Tree-sitter 与 Lua 语法包（tree-sitter 0.25.2 / tree-sitter-lua 0.4.1）

- 所属分类　后端与规则引擎
- 当前状态　概念验证(PoC)
- 开源协议　两包均为 MIT
- 风险等级　中
- 审查周期　每月
- 日期记录　首次引入可核记录 2026-11-14 ｜ 最近审查 2026-11-20 ｜ 下次复审 2026-12-20
- 技术简介　Tree-sitter 将社区 Lua 脚本解析成语法树，供构筑按结构提取已支持的规则事实。

### 1. 具体内容与实现方法

- 具体内容　构筑树 `effect_lua.py` 用 `Language(language())` 和 `Parser` 读取函数、效果注册及 `SetCondition/SetCost/SetTarget/SetOperation` 回调。提取器为 `mycard-effect-registration-v7`。
- 实现方法　按锁定脚本和卡号读取字节，生成有来源的记录，再由目录和库存消费。统筹树与构筑树均有依赖锁，解析实现位于构筑树。

### 2. 实践案例 / 预计实践效果

构筑树逐族补入了选择域、共享次数、自身送墓费用等事实。11 月 19 日四张实卡复核仍定位出限制对象缺失。 [绑定版本](https://pypi.org/project/tree-sitter/0.25.2/) · [Lua 语法版本](https://pypi.org/project/tree-sitter-lua/0.4.1/)

### 3. 本项目内预期实现成果

把可静态确认的适用条件传给真实用途。复杂动态场景使用匹配内核的正常执行结果。

### 4. 已有实现与后继技术

- 已有实现　[开发依赖声明](../../../../pyproject.toml) · [CPU 锁](../../../../requirements/ci-cpu.txt) · [效果记录消费](../../../../src/ygo_kito/effect_records.py)
- 已知局限与风险　语法树描述程序结构，动态值、helper、对象身份和跨回调状态都需要额外依据。
- 后继/替代技术　先补对 Gate 有影响的条件族，并核对同族正反例。升级语法包时比较提取前后的同一批脚本。

工作区补证　实现可用 `git show bc92c19:src/ygo_kito/effect_lua.py` 调阅。本机实卡对照在 `N:/YGO-Kito/.cache/successor-review-20261119/community-source-trace.json`。

### 5. 变更日志

| 日期 | 变更类型 | 变更内容与原因 |
| --- | --- | --- |
| 2026-11-14 | 引入记录 | 构筑 f2917d7 和统筹 fbfbc6a 锁定依赖。构筑树随后加入实际解析。 |
| 2026-11-20 | 首次建档 | 按项目来源核对版本、使用范围及现存证据。 |
