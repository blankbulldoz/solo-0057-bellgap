# 鸣隙 · 告警演练台

在策略交接前，重放一段告警录制。工作台按接收端显示通知时间，允许追查任何已触发告警，并用同一录制比较两版策略和封存交接证据。页面顶部的“维护静默拟定”入口以现行策略为底，按值班员给出的维护对象、时间范围、授权标签键和窗口条数搜索草案，逐案预演保护时限与分钟级减噪效果，草案可登记为策略与草案记录并回到时间线核对。

## 启动

需要 Python 3.11 或以上及支持原生模块的浏览器。运行 `python3 -m bellgap`，在浏览器打开 `http://127.0.0.1:8875`。首次打开会加载内置演练。右侧可导入录制和两版策略，在历史中取回以前导入的版本。`--port` 指定本机端口，`--data` 指定存储目录，默认 `.bellgap-data`。无需安装第三方 Python 包或配置外部告警源。

## 材料与产物

- `examples/riverside-capture.json` 记录一场网关抖动及冷却服务故障。相同根故障关联的目标、同名但异域的告警、静默与分组等待都能在此重放。
- `examples/riverside-baseline.json` 与 `examples/riverside-proposed.json` 对同一录制设定不同的投递顺序、等待和抑制条件。
- `examples/riverside-maint-capture.json`、`examples/riverside-maint-policy.json` 与 `examples/riverside-maint-brief.json` 构成“河岸维护静默拟定”示例：维护变更告警与关键告警共享 `cluster`/`service` 标签，被静默的维护根仍经同域抑制拖住关键目标，拆窗缺口会让通知组提前开组并改变首达。
- `examples/overnight-capture.json`、`examples/overnight-policy.json` 与 `examples/overnight-proposed.json` 提供段边界检查、重报、接收组拆分、边界和同时多组发送的代表输入。
- 浏览器的实验档案可下载为 JSON，并通过交接区回读复算。在独立目录运行另一实例即可离线交接。

接口接收 JSON 对象。`GET /api/sample?name=riverside` 读完整演示，`name=riverside-maint` 另返回维护拟定包 `{capture, policy, brief}`。`POST /api/validate` 用 `kind` 和 `document` 检查材料。`POST /api/items` 保存材料，`GET /api/items?kind=policy` 查目录，`GET /api/items/{kind}/{id}` 读取对象（`kind` 还支持 `draft` 维护草案），`GET /api/receipt/{id}` 下载档案。`/api/inspect`、`/api/replay`、`/api/explain`、`/api/compare` 和 `/api/seal` 使用 `capture`、`policy`，其中对照使用 `candidate`，瞬时检查另带 `tick`，追查另带 `alert`。这些输入可传原对象或已保存 ID。`POST /api/maintenance/plan` 接收 `{capture, policy, brief}`，在值班员给定的维护对象、时间范围、授权标签键与窗口条数内搜索草案，逐案用现行引擎预演，返回 `deliverable`/`infeasible`/`indeterminate` 状态、候选方案的分钟级成员增减与保护时限证据、反例和搜索范围统计；`POST /api/maintenance/register` 按同一授权复核窗口后，把草案策略存为 `policy`、把草案记录存为 `draft`。`POST /api/verify` 使用 `archive` 传完整档案或 ID。细则见 `PROJECT_SPEC.md`。

## 验证

`python3 -m compileall -q bellgap` 编译生产模块。`python3 -m bellgap --check all` 启动临时实例并走 13 条真实 HTTP 路径，包括无效策略、重复身份、分组取消、越界检查和档案篡改拒绝，以及河岸维护示例的多方案取舍、窗口/标签收紧、穷尽无解与预算不足两种证据、草案登记和登记后复算。也可单独运行 `python3 -m bellgap --check maintenance-plan`。正式自动化测试套件延后。
