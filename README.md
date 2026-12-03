# 鸣隙 · 告警演练台

在策略交接前，重放一段告警录制。工作台按接收端显示通知时间，允许追查任何已触发告警，并用同一录制比较两版策略和封存交接证据。

## 启动

需要 Python 3.11 或以上及支持原生模块的浏览器。运行 `python3 -m bellgap`，在浏览器打开 `http://127.0.0.1:8875`。首次打开会加载内置演练。右侧可导入录制和两版策略，在历史中取回以前导入的版本。`--port` 指定本机端口，`--data` 指定存储目录，默认 `.bellgap-data`。无需安装第三方 Python 包或配置外部告警源。

## 材料与产物

- `examples/riverside-capture.json` 记录一场网关抖动及冷却服务故障。相同根故障关联的目标、同名但异域的告警、静默与分组等待都能在此重放。
- `examples/riverside-baseline.json` 与 `examples/riverside-proposed.json` 对同一录制设定不同的投递顺序、等待和抑制条件。
- `examples/overnight-capture.json`、`examples/overnight-policy.json` 与 `examples/overnight-proposed.json` 提供段边界检查、重报、接收组拆分、边界和同时多组发送的代表输入。
- `examples/budget-capture.json` 与 `examples/budget-policy.json` 从凌晨候选策略中同时到期的几组（缺失/空/ fiber/cabinet 分区）派生限额场景；`examples/budget-plan.json` 是容量二、关键告警 `control` 第 3 分钟硬时限（先到先发排到第 4 分钟，换序可满足），`examples/budget-tight-plan.json` 把 `edge` 容量再降为 1 并增加 `edge-watch` 的同分钟硬时限，穷举搜索可证明确实无解并给出时隙冲突证书。
- 浏览器的实验档案可下载为 JSON，并通过交接区回读复算。在独立目录运行另一实例即可离线交接。

## 限额排程演练

值班端可在「限额排程演练」视图为每个接收端输入**每分钟通知容量**（同一接收端下所有通知组共享；留空表示不限），并为指定告警与通知阶段（首次/更新/重复/恢复/任意）设置**最晚到达分钟**。后端入口 `POST /api/schedule`，请求体为 `{capture, policy, plan}`，`plan` 形如 `{name, capacity: {接收端: 每分钟条数}, deadlines: [{alert, phase, by, priority?}]}`；`GET /api/sample?name=budget` 与 `?name=budget-tight` 读取两份内置场景。

排程在既有组时钟语义上叠加共享时隙，保证：

- 任何实际发送分钟都不早于组时钟按现行可见成员算出的合格分钟（`wait`/`interval`/`repeat` 锚点不变）。
- 组排队等待期间事实继续演变：并入、恢复、同 ID 再触发只改变发送时刻的可见快照；通知成员、退出与标签变化一律以**实际发送时**的状态为准。
- 发送后组锚点（`last` 与已送快照）沿实际发送时刻更新，后续更新/重复的合格时间从该时刻起算；同一分钟内通知仍按现行组键顺序落账，因此不设容量的 `eager` 对照与 `/api/replay` 原回放逐字一致。
- 每次容量顺延都留下证据：该通知的合格起点、各争抢分钟的容量/ contenders/本组排序位置/本分钟获槽组，以及等待期内每次成员变化的录制事件与裁决（静默、抑制、路由翻转）原因。

接口一次返回四种排程：`eager`（无容量约束，等同现行行为）、`fcfs`（按合格起点与组键顺序的先到先发）、`priority`（硬时限与优先数字驱动的时限优先）、`search`（带记忆的分钟级穷举/回溯搜索）。`verdict` 区分三种结论：`feasible/search-found`（搜索找到可复算排程）、`infeasible/search-proved-infeasible`（遍历全部合法选择仍无解，并附 `deadline-capacity` 等必要条件证书）、`uncertain/search-budget`（触及节点预算，只能说明所选搜索/启发式未找到解，不能冒充无解）。`comparison` 表对各排程给出硬时限满足数、高优先告警最小余量、排队延迟合计/最大值与各组最长饥饿等待，供值班员在同样满足硬时限的排程间取舍。未提供限额（`plan` 为空或不含容量）时，既有 `/api/replay` 结果保持原行为。

接口接收 JSON 对象。`GET /api/sample?name=riverside` 读完整演示，`name=overnight`、`name=budget`、`name=budget-tight` 读对应内置场景。`POST /api/validate` 用 `kind` 和 `document` 检查材料。`POST /api/items` 保存材料，`GET /api/items?kind=policy` 查目录，`GET /api/items/{kind}/{id}` 读取对象，`GET /api/receipt/{id}` 下载档案。`/api/inspect`、`/api/replay`、`/api/explain`、`/api/compare` 和 `/api/seal` 使用 `capture`、`policy`，其中对照使用 `candidate`，瞬时检查另带 `tick`，追查另带 `alert`。`/api/schedule` 另带 `plan` 做限额排程（见上节）。这些输入可传原对象或已保存 ID。`POST /api/verify` 使用 `archive` 传完整档案或 ID。细则见 `PROJECT_SPEC.md`。

## 验证

`python3 -m compileall -q bellgap` 编译生产模块。`python3 -m bellgap --check all` 启动临时实例并走 13 条真实 HTTP 路径，包括无效策略、重复身份、分组取消、越界检查、档案篡改拒绝，以及限额场景的先到先发失手、换序满足、容量再降的无解证明与原行为兼容。正式自动化测试套件延后。
