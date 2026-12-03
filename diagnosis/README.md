# 候选策略首达缺口诊断 · 河岸与凌晨

本目录是交接材料：结论、支撑它的可复跑对照，以及凌晨样例的同接收端校验。
任何人都可以在仓库根目录运行 `python3 diagnosis/repro.py`，断言失败即表示本文与
可复跑结果不符；`python3 diagnosis/repro.py --write` 会重写 `diagnosis/results.json`。

- 输入事实：`examples/riverside-capture.json`、`riverside-baseline.json`、
  `riverside-proposed.json`，以及 `examples/overnight-*.json`。所有输入摘要记录在
  `results.json["inputs"]`，由内容 SHA-256 固定。
- 引擎：`bellgap/1`（`bellgap/decision.py`、`routing`、`inhibitions.py`、`mutes.py`、`groups.py`）。

## 一句话结论

两个症状不是“两条静默”的同一种效果：

1. **`chiller-north` 首达消失**是 **C（抑制关联键从 `[cluster, service]` 放宽为 `[cluster]`）**
   造成的持续不可见，加上冷却组首达等待很短（1 分钟）——`relay-north` 在 t2 就把它压住；
   `panel-noise` 是它后面第二道锁，但不是首因。**单独撤回 C 即可恢复 t3 首达**；单独撤回 B
   只能恢复到“首达汇总后的 t6”，仍不是你想要的原始 3 分钟。
2. **`http-north` 改道且变晚**是 **A（新增 `urgent-gateway` 路由）**造成的改道（`edge → primary`），
   叠加 **B（`panel-noise` 静默）**把候选的首达从“本应 t8”推迟到 **t16**（t6–t8 的首达等待
   被静默取消，t13 又因标签换 `zone` 另开新组）。**撤回 A** 能把收件人改回 `edge`，但相对
   基线 t7 仍晚到 t9；**撤回 B** 能保留改道但首达回到 t8。二者要一起撤回，才会逐条通知
   与现行基线一致（t7、edge）。

`debug-pulse` / `relay-north` 这些“也没通知”的告警在两版策略里原因各不相同（见下文
“无通知分类”），**不能一律归为静默**。

## 1. 从活跃事实到组发送：两个症状的链路

逐分钟裁决来自 `bellgap.decision.evaluate`（每条证据都在 `results.json["evidence_by_alert"]`）。

### `chiller-north`（cold / cooling 组，`group_by=cluster: north`）

| tick | 活跃 | 路由 | 静默 | 抑制证据 | 可见 | 组时钟 |
|---|---|---|---|---|---|---|
| 2 | 是 | cooling → cold | — | `co-located` root=`relay-north`（C 只比 cluster） | 否 | 未开 |
| 3 | 是 | cooling → cold | — | 同上 | 否 | 未开 |
| 4 | 是 | cooling → cold | — | 同上 | 否 | 未开 |
| 5 | 是 | cooling → cold | — | 无（relay-north 在 t5 结束） | **是** | 首见于 t5，等待 1 → 应在 t6 |
| 6 | 是 | cooling → cold | `panel-noise`（B，north+panel） | — | 否 | 首达等待在 t6 被取消 |
| 7–8 | 是 | cooling → cold | `panel-noise` | — | 否 | 继续受阻 |
| 9 | 恢复 | — | — | — | 退出 | 组未发送即清空 |

- 基线（C 未放宽）里 t2–t4 就被服务维度隔离，`relay-north` 与 `chiller-north` 服务不同 → 不抑制；
  组 t2 开启、等待 1 分钟，**t3 首达** `['chiller-north']`（`results.json` 基线首达 `chiller-north@cold=3`）。
- 候选里 t5 才第一次可见（relay-north t5 恢复），等待 1 分钟应在 t6 发送；**t6–t8 的 `panel-noise`
  正好在到期瞬间把组清空**，首达等待取消；t9 `chiller-north` 本身恢复，组再没有可见成员 →
  整段录制内 cold 端从未收到 `chiller-north`（`outcomes_by_pair` 分类为
  `not-sent-wait-cancelled`，证据 `visible_ticks=[5]`、`first_block@{tick:2}`）。
- 同组的 `chiller-aux` 在 t5 出现后一直可见到 t14，所以候选里 t6 首达只有 `['chiller-aux']`，
  基线里是 t5 `['chiller-aux', 'chiller-north']`。这就是“制冷组发现首达消失”的完整链路。

### `http-north`（候选：`urgent-gateway` → primary，`group_by=cluster+zone`）

| tick | 活跃 | 路由 | 静默 | 抑制证据 | 可见 | 说明 |
|---|---|---|---|---|---|---|
| 1 | 是 | **urgent-gateway → primary** | — | `relay-north`（C：只比 cluster） | 否 | 被根抑制 |
| 2–4 | 是 | urgent-gateway → primary | — | `relay-north` | 否 | 持续受阻 |
| 5 | 是 | urgent-gateway → primary | — | — | **是** | 组 t5 开启，`urgent-gateway` 等待 3 → 应 t8 |
| 6–8 | 是 | urgent-gateway → primary | `panel-noise`（B） | — | 否 | 清空组，首达从 t8 取消 |
| 9 | 是 | urgent-gateway → primary | 静默结束 | — | 是 | 组重新累计，等待 3 → t12 |
| 12 | 恢复（标签 `zone:panel` 告警结束） | — | — | — | 退出 | 组又清空 |
| 13 | 重新触发，标签改为 `zone:cabinet` | **urgent-gateway → primary（新分组键）** | — | — | 是 | 新组 t13 开启，等待 3 → **t16 首达** |
| 16 | 是 | urgent-gateway → primary | — | — | 是 | 首次通知 `['http-north']` |

- 基线里 `http-north` 走 `gateway` → **edge**，`group_by=cluster` 与 `queue-north` 同组，
  **t7 首达** `['http-north', 'queue-north']`。
- 候选里它被 priority 7 的 `urgent-gateway` 抢走（`select_route` 按优先级取首条完全匹配），
  **收件人变成 primary**，并且 `group_by` 含 `zone` 使 t1/t13 的标签不同、跨组；B 的静默
  又让 t8 的首次等待作废，最终 t16 才发出——既改道又晚 9 分钟（相对基线的 t7）。
  `results.json` 分类：`http-north@edge = not-routed-to-receiver`，
  `http-north@primary = received-after-deadline (16)`。

> 注意：`http-north@primary` 不是“没收到”，是“收到了但没赶上时限”。把它说成“无通知”
> 会与 `chiller-north` 的“仍未发送”混为一类——这正是要避免的错误。

## 2. 只改实际候选条件的可复跑对照

所有变体只动候选策略的**实际条件**（路由优先级/收件人/分组键/等待、静默窗口与匹配、
抑制关联键与目标），录制与基线不动。下表首达单位是分钟 tick，`—` 表示录制内未发送；
完整通知批次见 `results.json["scenarios"][...]["notifications"]`。

### 2.1 只撤回一项（A=撤 urgent 路由，B=撤 panel-noise 静默，C=恢复抑制关联键 `[cluster, service]`）

| 变体 | chiller-north@cold | chiller-aux@cold | http-north@edge | http-north@primary | 读法 |
|---|---|---|---|---|---|
| 候选 | — | 6 | — | 16 | 两个症状都在 |
| 只撤 A | — | 6 | 9 | — | 改道消失（收件人回到 edge），但 B 仍让首达晚到 t9 |
| 只撤 B | **6** | 6 | — | **8** | 改道仍在 primary；chiller 仅恢复到“汇总后 t6” |
| 只撤 C | **3** | **5** | — | 16 | chiller 完全恢复；http 完全不动 |
| 撤 A+B | 6 | 6 | **7** | — | chiller 到 t6；http 回 edge 且与基线 t7 一致 |
| 撤 A+C | 3 | 5 | 9 | — | http 仍晚 t9（B 单独造成） |
| 撤 B+C | 3 | 5 | — | 8 | http 仍改道（A 单独造成） |
| 撤 A+B+C | **3** | **5** | **7** | — | 与现行基线逐条通知、组末态一致 |

断言依据：`repro.py` 中 “只撤回一项”“联合撤回”两节；`results.json` 里
`withdraw-ABC` 的 `notifications`/`groups` 与 `riverside/baseline` 逐字段相等。

**联合撤回不是简单叠加**：`撤 A+B` 让 `http-north` 回到基线 t7；`撤 B` 单独只能到 t8，
因为 A 的新分组键分割了组、改变了开启时刻。B 的静默取消的是**某一个组的某一个等待**，
它与 A 的分组/收件人条件互相作用，必须成对撤回才能复现基线。

### 2.2 两种竞争解释的对照（红鲱鱼）

| 对照 | chiller-north@cold | http-north@primary | 结论 |
|---|---|---|---|
| 只撤旧静默 `root-console` | —（不变） | 16（不变） | 与本症状无关；只多出 `relay-north` t2 一条 |
| 只撤旧静默 `maint-south` | —（不变） | 16（不变） | 与北区无关 |
| **路由顺序**：urgent 降级到 priority 11 | —（不变） | —（落到 edge t9） | “顺序变化”能解释改道，但**不能解释迟到**；迟到来自 B |
| 保留 urgent，仅 `wait=1` | — | 10 | 收件人仍是 primary，迟到减为 t10 |
| 保留 urgent，仅 `group_by=cluster, wait=2` | — | 11 | 仍改道，迟到 t11 |
| 保留 urgent，仅 `wait=2` | — | 11 | 同上 |

所以“是抑制关联键/路由顺序变化，还是两条静默”这个二分本身不成立：

- **chiller-north 的首因是 C（抑制关联键）**，B 是紧随其后的第二把锁；只撤任一条静默都不够。
- **http-north 的首因是 A（路由优先级+收件人+分组键）**，B 只造成其中 2 分钟的迟到；
  仅按“路由顺序”降级能修好改道，修不好迟到。

## 3. 无通知分类：不要把三种结果混为一谈

`repro.py` 的 `classify()` 对每个 (告警, 接收端) 输出机制分类，`results.json["outcomes_by_pair"]` 存全部：

| 告警@接收端 | 分类 | 证据 |
|---|---|---|
| chiller-north@cold | `not-sent-wait-cancelled` | 可见于 t5，t6 起被 `panel-noise` 阻断，首达等待在到期前取消 |
| chiller-north@primary | `not-routed-to-receiver` | 路由是 cooling→cold，从未到 primary |
| http-north@edge | `not-routed-to-receiver` | 被 urgent-gateway 抢到 primary |
| http-north@primary | `received-after-deadline` | t16 收到，早于此只能算未到 |
| http-south@primary | `received` | t7 |
| debug-pulse@review（候选） | `not-sent-never-visible` | C 放宽后 t2 起被 `relay-north` 跨服务抑制到结束 |
| debug-pulse@review（基线） | `not-sent-life-shorter` | t2 可见 1 分钟，短于 other 路由 3 分钟等待 |
| relay-north@primary（两版） | `not-sent-wait-cancelled` | 可见 t0/t1/t4，t2–t3 被 `root-console` 静默 |

`debug-pulse` 在两版里“都没有通知”，但原因一个是**被抑制**、一个是**寿命短于等待**。
若按“无通知=静默”汇总，会把它错误地算进静默影响，也会掩盖候选里跨服务抑制的副作用。

## 4. 缓解：一个满足时限且尽量保留路由意图，另一个的取舍

时限按题面“**第 6 分钟之前**”，即分钟 tick ≤ 5；t6 是边界，不算“之前”。

| 方案 | 实际改动（只改候选条件） | chiller-north@cold | 对其他接收端的影响 | 保留的候选意图 |
|---|---|---|---|---|
| **M1（推荐）** 抑制目标收窄为 gateway | `co-located.target` 增加 `service=gateway`，`equal` 仍为 `[cluster]` | **t3（早于 6）** | edge/primary 通知逐字节不变；cold 由 4 条变 6 条（`chiller-north` 正常播报）；凌晨样例完全等价（`identical_to_candidate=true`） | 保留 A（紧急路由到 primary）与 B（north 面板网关静默）原样；只把“同域根抑制”收回到网关告警 |
| **M2** panel-noise 匹配收窄为 gateway | `panel-noise.match` 增加 `service=gateway`（保留 north+panel） | t6（边界，不是“之前”） | edge/primary 逐字节不变；只多一条 cold 通知 | 保留全部路由与抑制键；只把静默作用域收回网关 |

两者都“不波及其他接收端”，差别在**时限**与**意图保留程度**：

- **M1 更早（t3）** 且保留了 A 的改道意图：紧急告警仍去 primary，只是制冷告警不再被
  gateway 根抑制。它改的是抑制规则本身，语义上更贴近“保护关键告警的指定接收端及时可见”。
- **M2 恰好 t6**，不是第 6 分钟“之前”；它把静默保留在网关告警上，对 B 的原意保留最完整，
  但如果验收线是“<6”，它差一分钟。

### 过早放开 / 继续受阻 / 影响别组的取舍

| 方案 | 结果 | 取舍 |
|---|---|---|
| **M3** 把 cooling `wait` 降到 0 | chiller-north@cold=**t5**（早于 6） | 同组 `chiller-aux` 也被提前（6→5），并在凌晨样例把 `db-east@cold` 3→2——**改了同接收端的其他组**，不只是本条告警 |
| **M4** 整条删除 panel-noise | chiller-north@cold=t6，http-north@primary **16→8** | 对 primary 新增一条 t8 通知；等于**过早放开** north 面板巡检对网关的静默，牺牲 B 的原意 |
| **M5** 只按 `zone+service` 收窄、丢掉 `cluster` | chiller-north@cold=t6 | **放过 http-south**：`http-south@primary` 从 t7 变成**永不发送**——修一条、弄坏另一条接收端 |
| 继续受阻：撤 B 但留 A | chiller-north@cold=t6，http 仍改道 t8 | “继续受阻”意味着 chiller 只恢复到汇总后的 t6，问题的首因（C）没解决 |
| 继续受阻：撤 C 但留 A+B | chiller 恢复 t3，但 http 仍 t16 | 只解决制冷组，http 的改道与迟到原样 |

**推荐 M1**：它同时满足“第 6 分钟前”和“尽量保留候选路由意图”，对其他接收端零改动，
且在凌晨样例上可验证为恒等变换；代价是接受“同域抑制不再跨服务”这一语义收紧。
若必须保留 B 对网关告警的原意，**M2** 是最小改动，但只能保证 t6 边界到达，不满足“<6”。

## 5. 凌晨样例：用相同接收端的等待 / 重报 / 改道校验

`results.json["scenarios"]` 与 `["evidence_by_alert"]` 记录两版策略在 `overnight-capture` 上的完整结果。

| 现象 | 现行 `overnight-policy` | 候选 `overnight-proposed` | 说明 |
|---|---|---|---|
| `old-east`（edge） | t8 首达 | **t1 首达，t4 恢复，t9 再首达** | 候选 `gateway.group_by` 加 `zone`，旧策略等待 2 分钟且被 `night-maint`/`fiber-panel`/根抑制压制；这是一次**受静默影响的等待被取消**，不是“收到但晚” |
| `api-latency`（edge，zone=""） | t2 首达（与 `base-ping`/`api-drop` 合批） | t1 首达，t6/t11 重报，t14 恢复 | 空 `zone` 自成一组，`repeat=5` 重报；证明**空值与缺失值分组隔离**后的重报节奏 |
| `api-drop`（edge） | t2 首达 | t1 首达 t4 恢复，t8 再首达（`zone:cabinet`），t13 恢复 | 同一 ID 携带新标签再触发 → **新分组、新首达**，不是重报 |
| `switch`（edge） | t21 首达 | **t20 首达** | 候选 `gateway.wait=1` vs 旧 `wait=2`，差 1 分钟；与河岸的“等待变化”是同一机制 |
| `control`（east, critical） | edge **t11**（`update`：并入已发送的 east 组） | primary **t12**（`initial`，`east-page`） | 改道 `edge→primary`；旧策略被 `night-maint`（t3–t6）+ 根抑制压到 t11，候选提前到 t12，但**仍在第 6 分钟后**；两边通知类型也不同（update vs initial） |
| `battery`（east, critical） | cold **t13**（`update`：并入 `db-east` 组） | primary **t16**（`initial`） | `east-page` 抢走并改道；冷却组失去这条 critical，且由合批更新变成独立首发 |

这些行为与河岸的判断一致：

1. “首达汇总”本身会掩盖差异——`old-east` 在候选里 t1 vs 现行 t8，是**等待取消/重开**，
   不是单纯提前；报告用 `first_deliveries` 只给首达，必须配 `notifications` 里的
   `departed`/`relabelled` 才能区分“重报”和“新生命周期”。
2. “无通知”同样有不同机制：`battery@cold` 在候选里是**改道**（不是被抑制），
   `old-east` 在现行里是**被静默取消首达**（不是寿命短）。
3. `M1` 在凌晨样例上**逐条通知不变**（`overnight/M1-narrow-inhibition-target` 的
   `identical_to_candidate=true`），所以把 M1 用到凌晨策略同样是“不波及其他接收端”；
   而 `M3` 会在凌晨把 `db-east@cold` 从 t3 提前到 t2，证明“只调冷却等待”会外溢到同接收端别的组。

## 6. 交接核对清单（下一班可独立执行）

```bash
cd <仓库根>
python3 diagnosis/repro.py            # 断言全部通过才算结论成立
python3 diagnosis/repro.py --write    # 重写 results.json（内容受 SHA-256 绑定）
python3 -m compileall -q bellgap      # 生产模块仍可编译
python3 -m bellgap --check all        # 12 条真实 HTTP 工作流
```

`results.json` 结构：

- `inputs`：6 份输入的 SHA-256，任何改动都会改变摘要。
- `scenarios`：26 个策略变体的完整通知批次、逐告警首达、逐接收端计数、
  相对候选的 `compare` effects；缓解另有 `mitigation_verdict`。
- `evidence_by_alert`：指定告警的逐分钟裁决（路由、静默、抑制根、可见性）、通知与组末态。
- `outcomes_by_pair`：每个 (告警, 接收端) 的机制分类与证据，专门区分
  “仍未发送 / 收到但没赶上时限 / 改道 / 寿命短于等待”。

要核对任一解释对应哪种通知结果，直接看 `scenarios[变体].notifications` 与
`outcomes_by_pair[样例/策略][告警@接收端]`；要核对两种缓解对其他接收端的影响，
比较 `scenarios[riverside/M1...].receiver_counts`、`.notifications` 与候选的对应字段
（M1/M2 的 edge/primary 通知逐字节相同；M3/M4/M5 会改 primary 或同接收端别的组）。
