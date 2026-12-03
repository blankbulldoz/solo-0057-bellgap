# 鸣隙 · 告警演练台

在策略交接前，重放一段告警录制。工作台按接收端显示通知时间，允许追查任何已触发告警，并用同一录制比较两版策略和封存交接证据。

## 启动

需要 Python 3.11 或以上及支持原生模块的浏览器。运行 `python3 -m bellgap`，在浏览器打开 `http://127.0.0.1:8875`。首次打开会加载内置演练。右侧可导入录制和两版策略，在历史中取回以前导入的版本。`--port` 指定本机端口，`--data` 指定存储目录，默认 `.bellgap-data`。无需安装第三方 Python 包或配置外部告警源。

## 材料与产物

- `examples/riverside-capture.json` 记录一场网关抖动及冷却服务故障。相同根故障关联的目标、同名但异域的告警、静默与分组等待都能在此重放。
- `examples/riverside-baseline.json` 与 `examples/riverside-proposed.json` 对同一录制设定不同的投递顺序、等待和抑制条件。
- `examples/overnight-capture.json`、`examples/overnight-policy.json` 与 `examples/overnight-proposed.json` 提供段边界检查、重报、接收组拆分、边界和同时多组发送的代表输入。
- `examples/overnight-part1.json` 与 `examples/overnight-part2.json` 把凌晨录制在第 8 分钟切成相邻两段，切点处有等首发的组、已发送待更新的组和恰好发生在右段第一分钟的事件。`examples/overnight-gap2.json` 与前一段组成中间漏录五分钟的材料：右边界上 `control` 已换标签恢复再触发，`old-east` 在缺口中恢复。`GET /api/sample?name=overnight-split` 读相邻分段，`name=overnight-gap` 读漏录分段。
- 浏览器的实验档案可下载为 JSON，并通过交接区回读复算。在独立目录运行另一实例即可离线交接。

接口接收 JSON 对象。`GET /api/sample?name=riverside` 读完整演示。`POST /api/validate` 用 `kind` 和 `document` 检查材料。`POST /api/items` 保存材料，`GET /api/items?kind=policy` 查目录，`GET /api/items/{kind}/{id}` 读取对象，`GET /api/receipt/{id}` 下载档案。`/api/inspect`、`/api/replay`、`/api/explain`、`/api/compare` 和 `/api/seal` 使用 `capture`、`policy`，其中对照使用 `candidate`，瞬时检查另带 `tick`，追查另带 `alert`。这些输入可传原对象或已保存 ID。`/api/splice` 使用 `segments`（二至八段录制，可带 `start` 观察起点）与 `policy`，把几段录制按观察区间接着回放并给出每处交接的时钟分类；`/api/seal` 同样接受 `segments` 封存分段实验。`POST /api/verify` 使用 `archive` 传完整档案或 ID。细则见 `PROJECT_SPEC.md`。

## 验证

`python3 -m compileall -q bellgap` 编译生产模块。`python3 -m bellgap --check all` 启动临时实例并走 14 条真实 HTTP 路径，包括无效策略、重复身份、分组取消、越界检查、相邻分段拼接、漏录缺口交接和档案篡改拒绝。正式自动化测试套件延后。
