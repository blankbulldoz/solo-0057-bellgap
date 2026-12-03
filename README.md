# 鸣隙 · 告警演练台

在策略交接前，重放一段告警录制。工作台按接收端显示秒级通知时刻，允许追查任何已触发告警，并用同一录制比较两版策略和封存交接证据。

## 启动

需要 Python 3.11 或以上及支持原生模块的浏览器。运行 `python3 -m bellgap`，在浏览器打开 `http://127.0.0.1:8875`。首次打开会加载内置演练。右侧可导入录制和两版策略，在历史中取回以前导入的版本。`--port` 指定本机端口，`--data` 指定存储目录，默认 `.bellgap-data`。无需安装第三方 Python 包或配置外部告警源。

## 材料与产物

所有材料都显式声明 `unit`：`minute` 或 `second`。回放报告、瞬时裁决和对照结果统一以整数秒表达。

- `examples/riverside-capture.json` 等旧分钟材料是 `bellgap/1` 时期签发的材料，`unit: minute`，可继续直接登记与回放；分钟数值原样带入，换算后在整秒上落点。
- `examples/riverside-seconds-capture.json`、`examples/riverside-seconds-policy.json`、`examples/riverside-seconds-split.json` 是同一分钟内可分辨先后的秒级对照：两个告警各在某个秒触发，首次发送时刻落在两者恢复之间。
- `examples/riverside-seconds-early.json` 与 `examples/riverside-seconds-late.json` 是派生的一对录制：两者都在第 0 秒触发，首次发送时刻是第 121 秒；`early` 在第 120 秒恢复（发送前一刻，不发任何通知），`late` 在第 122 秒恢复（发送后一刻，先发首次、再在第 181 秒发恢复）。两段录制的触发与恢复都落在同一分钟，唯一区别是恢复在发送时刻的哪一侧。
- `examples/riverside-seconds-early-archive.json`、`examples/riverside-seconds-late-archive.json` 把这对结果封存成 `bellgap/2` 档案，可在另一实例离线复算。
- `examples/riverside-seconds-archive.json` 是河岸秒级样例的封存档案。
- `examples/riverside-legacy-archive.json` 是已交给接班人的 `bellgap/1` 档案，包含签发时的分钟录制、策略与报告；按旧规约复算，并可在历史中按旧 ID 取回。
- `examples/overnight-seconds-capture.json`、`examples/overnight-seconds-policy.json` 覆盖恰好落在静默结束、发送时刻与录制右边界的结果。
- `examples/overnight-capture.json`、`examples/overnight-policy.json` 与 `examples/overnight-proposed.json` 提供旧材料中的段边界检查、重报、接收组拆分、边界和同时多组发送的代表输入。

接口接收 JSON 对象。`GET /api/sample?name=riverside` 读完整演示，另有 `name=overnight|seconds|boundary`。`POST /api/validate` 用 `kind` 和 `document` 检查材料（`kind` 也接受 `archive` 以复算旧档）。`POST /api/items` 保存材料，`GET /api/items?kind=policy` 查目录，`GET /api/items/{kind}/{id}` 读取对象，`GET /api/receipt/{id}` 下载档案。`POST /api/convert` 用 `capture`、`policy` 把材料换算成显式秒。`/api/inspect`、`/api/replay`、`/api/explain`、`/api/compare` 和 `/api/seal` 使用 `capture`、`policy`，其中对照使用 `candidate`，瞬时检查另带 `tick`（秒），追查另带 `alert`。这些输入可传原对象或已保存 ID。`POST /api/verify` 使用 `archive` 传完整档案或 ID，`bellgap/1` 与 `bellgap/2` 档案都按其自身规约复算。细则见 `PROJECT_SPEC.md`。

## 验证

`python3 -m compileall -q bellgap` 编译生产模块。`python3 -m bellgap --check all` 启动临时实例并走 15 条真实 HTTP 路径，包括无效策略、重复身份、单位缺失、分组取消、越界检查、秒级边界、分钟换算、旧档复算与档案篡改拒绝。逐秒核对旧材料换算的可复跑脚本在 `scripts/replay_seconds.py`，可在独立目录运行：

- 默认读取 `examples/riverside-legacy-archive.json`，按签发时的 `bellgap/1` 规约复算，再把同一输入按秒级规约重放，逐条核对首次、恢复与重报是否落在相同物理时刻（旧时刻 × 60 = 秒）。
- `--units` 把 `examples/riverside-capture.json` 与 `examples/riverside-baseline.json` 原样带上 `unit: minute`，输出换算后的完整秒级报告，说明旧材料可如何继续使用。
- `--json` 输出结构化核对结果。

从哪一步起必须签发新档案：只要回放了任何秒级材料、改了材料的时刻数值或单位、或改动了策略的等待/间隔/静默边界，就必须用 `/api/seal` 重新封存 `bellgap/2` 档案；旧的 `bellgap/1` 档案只能按原样复算，不能被改写为秒级。

正式自动化测试套件延后。
