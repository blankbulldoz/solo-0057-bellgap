# 鸣隙 · 告警演练台

在策略交接前，重放一段告警录制。工作台按接收端显示通知时间，允许追查任何已触发告警，并用同一录制比较两版策略和封存交接证据。

## 启动

需要 Python 3.11 或以上及支持原生模块的浏览器。运行 `python3 -m bellgap`，在浏览器打开 `http://127.0.0.1:8875`。首次打开会加载内置演练。右侧可导入录制和两版策略，在历史中取回以前导入的版本。`--port` 指定本机端口，`--data` 指定存储目录，默认 `.bellgap-data`。无需安装第三方 Python 包或配置外部告警源。

## 材料与产物

- `examples/riverside-capture.json` 记录一场网关抖动及冷却服务故障。相同根故障关联的目标、同名但异域的告警、静默与分组等待都能在此重放。
- `examples/riverside-baseline.json` 与 `examples/riverside-proposed.json` 对同一录制设定不同的投递顺序、等待和抑制条件。
- `examples/overnight-capture.json`、`examples/overnight-policy.json` 与 `examples/overnight-proposed.json` 提供段边界检查、重报、接收组拆分、边界和同时多组发送的代表输入。
- `examples/handoff-*.json` 是上海时区凌晨零点交接的值班归属演练：录制横跨接班批次，覆盖交接边界、排班空窗与旧告警留在同一通知组。
- `examples/fallback-*.json` 是纽约时区夏令时结束的时钟回拨演练：同一本地时刻 `01:30` 对应两个真实时点，值班表展开两个候选交接方案，并覆盖排班空窗与多人同时有效。
- 浏览器的实验档案可下载为 JSON，并通过交接区回读复算。在独立目录运行另一实例即可离线交接。

接口接收 JSON 对象。`GET /api/sample?name=riverside` 读完整演示，`name=handoff` 或 `name=fallback` 读值班演练材料（含 `roster` 与 `anchor`）。`POST /api/validate` 用 `kind` 和 `document` 检查材料，`kind` 支持 `policy`、`capture` 与 `roster`。`POST /api/items` 保存材料，`GET /api/items?kind=policy` 查目录，`GET /api/items/{kind}/{id}` 读取对象，`GET /api/receipt/{id}` 下载档案。`/api/inspect`、`/api/replay`、`/api/explain`、`/api/compare` 和 `/api/seal` 使用 `capture`、`policy`，其中对照使用 `candidate`，瞬时检查另带 `tick`，追查另带 `alert`。值班演练使用 `capture`、`policy`、`roster` 与 `anchor`：`POST /api/oncall/plans` 展开候选交接方案，`POST /api/oncall/replay` 在带可选 `plan_id` 明确选择后重放归属，`POST /api/oncall/seal` 封存演练档案。这些输入可传原对象或已保存 ID。`POST /api/verify` 使用 `archive` 传完整档案或 ID。细则见 `PROJECT_SPEC.md`。

## 验证

`python3 -m compileall -q bellgap` 编译生产模块。`python3 -m bellgap --check all` 启动临时实例并走 15 条真实 HTTP 路径，包括无效策略、重复身份、分组取消、越界检查、档案篡改拒绝，以及值班归属的交接边界、时钟回拨方案选择和演练档案复算。正式自动化测试套件延后。
