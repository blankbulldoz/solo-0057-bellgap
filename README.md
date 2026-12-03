# 鸣隙 · 告警演练台

在策略交接前，重放一段告警录制。工作台按接收端显示通知时间，允许追查任何已触发告警，并用同一录制比较两版策略和封存交接证据。

## 启动

需要 Python 3.11 或以上及支持原生模块的浏览器。运行 `python3 -m bellgap`，在浏览器打开 `http://127.0.0.1:8875`。首次打开会加载内置演练。右侧可导入录制和两版策略，在历史中取回以前导入的版本。`--port` 指定本机端口，`--data` 指定存储目录，默认 `.bellgap-data`。无需安装第三方 Python 包或配置外部告警源。

## 材料与产物

- `examples/riverside-capture.json` 记录一场网关抖动及冷却服务故障。相同根故障关联的目标、同名但异域的告警、静默与分组等待都能在此重放。
- `examples/riverside-baseline.json` 与 `examples/riverside-proposed.json` 对同一录制设定不同的投递顺序、等待和抑制条件。
- `examples/overnight-capture.json`、`examples/overnight-policy.json` 与 `examples/overnight-proposed.json` 提供段边界检查、重报、接收组拆分、边界和同时多组发送的代表输入。
- `examples/reachability-policy.json` 是上线评审可达性演示策略：覆盖缺失标签、空字符串、不等条件、多条优先规则联合覆盖、同键矛盾，以及根被静默而目标仍保留抑制证据的情形。
- 浏览器的实验档案可下载为 JSON，并通过交接区回读复算。在独立目录运行另一实例即可离线交接。

接口接收 JSON 对象。`GET /api/sample?name=riverside` 读完整演示。`POST /api/validate` 用 `kind` 和 `document` 检查材料。`POST /api/items` 保存材料，`GET /api/items?kind=policy` 查目录，`GET /api/items/{kind}/{id}` 读取对象，`GET /api/receipt/{id}` 下载档案。`/api/inspect`、`/api/replay`、`/api/explain`、`/api/compare`、`/api/reachability` 和 `/api/seal` 使用 `capture`、`policy`，其中对照使用 `candidate`，瞬时检查另带 `tick`，追查另带 `alert`，可达性另带可选 `scope`（all/routes/inhibitions）与 `budget`（节点预算 100 至 2000000）。这些输入可传原对象或已保存 ID。`POST /api/verify` 使用 `archive` 传完整档案或 ID。细则见 `PROJECT_SPEC.md`。

## 上线评审可达性

`POST /api/reachability` 对当前策略做离线可达性证明，不依赖真实录制（`capture` 仅作接口一致性占位）。路由按优先级逐个分析：把满足本路由匹配式的标签子空间，与所有更靠前首匹配规则的子句做联合覆盖判定。能找到首匹配本路由的标签组合时返回 `reachable`，并附一份第 0 分钟的见证录制，可原样回送给 `/api/inspect` 复算；整个子空间被靠前规则覆盖时返回 `unreachable` 并给 `covered` 依据（覆盖规则、叶单元总数与抽样证据），本路由匹配式自相矛盾时给 `contradiction` 依据。抑制规则在根、目标的联合标签域（含同值关联键）上搜索两个不同身份，见证会复算目标的抑制证据，并列出根与目标各自命中的路由；根处于静默窗口时仍会保留抑制证据。

分析在每键有限域（缺失、空字符串、各命名常量、其他存在值）上回溯并记忆化，节点数受 `budget` 约束。预算耗尽的规则标记为 `unknown`（分析未完成），绝不与 `unreachable` 混淆；提高预算后同一份策略可重新完成分析。报告的 `limits` 给出策略格式上限（24 路由、16 抑制、24 标签键等）与当前预算，评审员据此判断什么输入规模会触及分析边界。`python3 -I tools/stress_reachability.py 4 [预算]` 用全枚举覆盖策略演示边界与预算的关系。

## 验证

`python3 -m compileall -q bellgap` 编译生产模块。`python3 -m bellgap --check all` 启动临时实例并走 13 条真实 HTTP 路径，包括无效策略、重复身份、分组取消、越界检查、可达性见证复算和档案篡改拒绝。正式自动化测试套件延后。
