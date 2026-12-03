# 通知组时钟回归套件

鸣隙几次调整通知组时钟后，只看「通知总条数」或「首达汇总」无法发现成员的
首次、退出与重报是否被算错。本目录是一组**可独立运行**的回归验证，围绕河岸
（riverside）与凌晨（overnight）样例派生，专门区分这些竞争解释。

## 一键复跑

```bash
# 仓库根目录，Python 3.11+，无需第三方包
python3 -I regression/run_regression.py
```

退出码 0 表示全部通过；非 0 时输出直接给出**第一个语义分歧**所在的批次、
实得与期望的完整字段（tick / kind / group / members / departed /
relabelled），值班员可据此定位。

其他入口：

| 命令 | 用途 |
| --- | --- |
| `python3 -I regression/run_regression.py --case boundary` | 只跑一个用例 |
| `python3 -I regression/run_regression.py --mutation-selfcheck` | 验证套件能抓住调度偏差 |
| `python3 -I regression/run_regression.py --record` | 按独立预言机重写 `expected/`，改夹具后人工审阅再提交 |

## 正确结果由什么独立依据决定

正确的逐批结果**不由生产引擎自证**。`oracle.py` 不 import 任何 `bellgap`
生产模块，只按 `PROJECT_SPEC.md`「时钟与事实」一节的文字规则，从零实现了
一套逐分钟模拟器（生产引擎用跳跃时钟，预言机逐分钟推进，二者只有性能差
异）。每个用例都做三方对照：

1. **独立预言机** `oracle.simulate` 按规格重放；
2. **生产引擎** `bellgap.rehearsal.replay` 的实得报告；
3. **固化期望** `expected/<case>.json`（预言机结果的快照，含输入摘要、
   首达汇总、通知总数和完整逐批报告）。

生产引擎必须同时与预言机和快照一致；预言机与快照不一致时会先区分是输入
摘要变了还是结果变了。

## 目录结构

```
regression/
├── README.md                  # 本文件
├── manifest.json              # 用例、孪生对、表示变体的登记
├── oracle.py                  # 独立语义预言机（规格的第二套实现）
├── replay_diff.py             # 逐批/裁决/末态的首个分歧定位
├── mutants.py                 # 两种真实调度偏差，仅供套件自检
├── run_regression.py          # 可复跑入口
├── fixtures/                  # 自构造录制与策略（生产 schema，可直接导入）
├── variants/                  # 同语义不同 JSON 表示的档案变体
└── expected/                  # 每个用例的固化期望快照
```

## 孪生对：总数相同、首达相同，后续语义不同

`twin-a-capture.json` 与 `twin-b-capture.json` 共用 `twin-policy.json`
（wait=2，interval=4，repeat=4，单接收端、按 cluster 分组）。

两份录制都只有 alpha、beta 两个身份，beta 都在 **t=5** 加入同一组，
alpha 都在 t=2 完成首发。手工按规格推导（组在 t=0 打开，due 点为
opened+wait=2，其后 last+interval/repeat）：

| 分钟 | 孪生甲批次 | 孪生乙批次 |
| --- | --- | --- |
| 2 | initial `[alpha]` | initial `[alpha]` |
| 6 | update `[alpha, beta]`（beta t5 加入，t6 到期间隔批） | update `[alpha, beta]`（同左，首达完全一致） |
| 10 | **repeat `[alpha, beta]`**（成员自 t6 未变） | **update `[alpha]`，departed=`[beta]`**（beta t7 退出、t11 才重入） |

- 通知总数：**都是 3 条**；
- 首达汇总：**完全相同** `alpha→2、beta→6`；
- 第 3 批（索引 2）语义分歧：甲是两人重复通知，乙是 beta 的退出更新。

因此「总数没变 + 首达没变」的两个候选实现，仍可能在成员退出/重报上一真一
假。套件显式断言这三个性质（前两个相等、逐批签名不等），任何只统计总数
或首达的核对都会在这里漏报。

## 边界夹具覆盖的规格条款

`boundary-capture.json` + `boundary-policy.json`（wait=3，interval=4，
repeat=4，按 zone 分组，静默窗 `watch-zone=[7,10)`）刻意把事件放在时钟
到期分钟上：

- **间隔边界发生事件**：g1 在 t=7 恢复、g5 在 t=7 触发，而 t=7 正是多个组
  的到期点。规格要求每分钟先应用事件再裁决再发送，因此同批必须是
  `members=[g5]、departed=[g1]` 的一条 update，而不是各发一条。
- **缺失标签与空值分到不同组**：g2 没有 zone 键（分组值 `None`）、g3 的
  zone 是空串 `''`，二者在 t=3 各自独立首发，全程不混组。
- **静默半开区间、到期点压制与锚点保留**：由专门的 `mute-anchor` 夹具
  覆盖。静默窗 `[3,7)` 同时压住 muted 组的首发到期点 t=3 和下一个锚点
  t=7——窗内一个批次都不发，t=7（窗的右端，半开不含）恢复发送，且时钟
  不重置，该组在 t=10 发出的仍是 `initial` 而不是重新开钟；同文件 clear
  对照组的时间线 `t3/t7/t11/t15` 证明差异只来自静默。boundary 夹具里
  g3 重报为 z3 后在 t=18 首发，t=7/8/9 无任何 z3 批次，是同一条半开规则
  的第二个观察点。
- **同 ID 恢复再触发的关联**：g6 在 t=13 触发、t=16 恢复、t=17 带新标签
  再触发。裁决变化（`changes`）保留 t16 的 `decision=null` 与 t17 的新
  裁决两条独立证据，通知层在 t=19 以 `relabelled=[g6]` 把同一身份的标签
  变化关联回原组。
- **首发取消与锚点保留**：z2 组在 g5 短暂离场后于录制末期重新打开，
  `expected/boundary.json` 的末态里它是 `phase=waiting` 的新时钟，证明
  整组清空后等待被重新累计；而 mute-anchor 里暂时不可见但未清空的
  muted 组保留原锚点，两者对照区分「整组清空」与「暂时被静默」。

## 顺序无关：等价输入顺序不改变结论

每个用例都会把同分钟事件逆序、分钟整体逆序后重新交给**生产解析器**
（解析器按 `(tick, id)` 规范化归并），断言规范化结果与原件相等，并且预言
机与生产引擎对重排输入给出逐字节相同的报告。语义只取决于归并后的事实，
与 JSON 数组里的书写顺序无关。

## 表示等价：不同 JSON 表示不得误判为回归

`variants/boundary-capture-reshaped.json` 是 boundary 录制的改写版：
顶层键反序、标签键打乱、事件顺序打乱、缩进改成 5 空格并插入空行。它经过
生产解析器规范化后与原录制**深度相等、SHA-256 摘要相同**，因此：

- 预言机重放报告与原件逐批一致；
- 与 `expected/boundary.json` 对拍无分歧；
- 档案封存/复算依赖的内容摘要不变，不会把排版差异误报成回归。

## 变异自检：套件如何证明自己抓得住真实偏差

`mutants.py` 实现两类改时钟时真实可能出现的调度语义偏差（仅测试用，不在
生产包内）：

1. `send-then-apply`：颠倒分钟内顺序，**先按旧状态发送、再应用同分钟
   事件**。间隔边界上的加入/退出整体推迟一分钟。
2. `stale-members`：事件和裁决都更新了，但发通知时读取**上一分钟的成员
   快照**，成员集合与发送锚点错位。

`--mutation-selfcheck` 会让两个变异分别在 boundary 与孪生对上重放，并断言
每个变异都至少被一个夹具抓住，且输出第一个分歧批。当前两者都在 boundary
第 2 批（t=3 的 z1 首发，g4 被漏在批外）被定位。若将来夹具被削弱到抓不住
变异，自检直接失败，防止套件变成「永远绿灯」。

## 失败时怎么读输出

```
[boundary] 预言机对拍 ✗ 生产引擎与独立预言机不一致：[notifications] 第 2 批（从 0 起）首次出现语义分歧：
    实得: t=3 initial  receiver=edge group=(gateway:zone='z1') members=['g0'] ...
  期望: t=3 initial  receiver=edge group=(gateway:zone='z1') members=['g0','g4'] ...
```

- `[notifications|changes|groups]` 指出分歧层面；
- 「第 N 批」是通知数组下标，配合 `expected/<case>.json` 可直接比对；
- 组名里 `=<缺失>` 表示标签键不存在，`=''` 表示空字符串，二者不会混淆；
- 若是输入被改动，快照检查会先报「夹具内容摘要变化」，提示重新 `--record`
  并人工审阅，而不是静默改写期望。
