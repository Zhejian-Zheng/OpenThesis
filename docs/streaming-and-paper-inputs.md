# 流式研究、论文输入与长文上下文

## 使用方式

工作台支持研究问题、论文链接、PDF 文件三种输入，可以组合使用，不需要把论文正文复制到问题框。
只提供论文时，界面默认请求分析方法、实验结果与局限。也可把一个论文链接直接放进问题框。

- 论文链接：支持 arXiv abstract/PDF、OpenReview forum/PDF、ACL Anthology 文章/PDF、PMLR 文章/PDF。
  这些固定学术来源逐跳检查重定向。其他出版社、DOI 跳转或需要登录的页面，请下载原件后上传 PDF。
- 文件：浏览器直接发送 `application/pdf`，默认每个文件最大 15 MB、每任务最多 8 篇，且不能超过该任务全文阅读上限。
  内容按 SHA-256 命名并保存，上传本身不等于解析成功；加密、损坏、超页数或无可提取文字的文件会产生明确错误。
- 单篇默认允许最多 150 页，解析仍受字节、页数、正文量、内存和时间预算约束；不是无限长文支持。
- demo 模式演示合成材料与流式交互，不会忽略真实输入后冒充已分析。读取输入论文需要切换 live 并在本地配置模型。

```bash
cd /Volumes/Work/github/OpenThesis
uv sync --locked --extra docling
uv run --locked --extra docling openthesis serve
```

本地 `.env` 中设置 `OPENTHESIS_MODE=live`、可用的 `OPENTHESIS_MODEL` 和 `OPENTHESIS_OPENAI_API_KEY`。
启用研究 MCP 时，arXiv 使用已有 MCP Docling 工具；上传和其他受支持学术链接复用同一个受限 Docling 子进程解析器。
关闭研究 MCP 时保留 pypdf 文字解析。OCR 默认关闭，复杂公式、扫描件和跨页表格仍需专项质量验证。

## 流式语义

主引擎使用实际 SDK `Runner.run_streamed()`，不是等报告结束再拆字符。
模型的结构化输出中，仅公开摘要与结论文本进入草稿流；推理事件、函数参数和工具原文不会作为“思考过程”展示。
草稿始终标为尚未完成引用校验，只有完成引用结构检查并提交任务结果后才展示正式报告。

事件先以当前执行租约写入数据库，再通过 SSE 发送。每个事件有单调 ID，浏览器自动带 `Last-Event-ID` 重连。
关闭页面或断开 SSE 不会取消后台 worker；取消按钮才取消任务，并回收正在进行的 SDK 流／PDF 子进程。
重试或自动接管会创建新的草稿流，避免把不同执行的草稿拼接起来。正式报告失败时，草稿也不会被当作已通过检查的报告。

接口：

```text
POST /api/documents                       application/pdf 原始文件 → document_id
POST /api/tasks                           topic、paper_urls、document_ids、预算
GET  /api/tasks/{id}/stream                text/event-stream；支持 after 与 Last-Event-ID
GET  /api/tasks/{id}/evidence/catalog      offset/limit，只返回目录
GET  /api/tasks/{id}/evidence/{evidence_id} start/length，限长原文与 next_start/has_more
GET  /api/tasks/{id}/pdf?paper_id=...       已保存的原始 PDF
```

SSE 发出 `task_event` 和终态 `done`，空闲连接带 keepalive。`report_start/report_delta` 使用独立 `stream_id`。
代理部署需保留流式传输，禁止缓冲；应用已设置 `Cache-Control: no-cache`、`X-Accel-Buffering: no`。
当前产品仍为本地单用户工作台，远程部署需要另外建立认证与访问控制。

## 上下文边界

原始 PDF 和逐页证据是可持久化的数据；模型输入只是每轮从它们组装的有界视图。

| 层 | 默认边界 |
|---|---|
| 工作上下文 | 12 KB：研究问题、用户指定论文 ID、有限偏好、候选论文简表、最多 24 条证据目录 |
| 单个工具输出 | 8 KB，按最终 JSON 的 UTF-8 序列化大小控制；引号、反斜杠、中文都计算在内 |
| 完整模型输入 | 48 KB，包含系统指令、工作上下文、保留历史、工具参数 schema、输出 schema |
| 输出预留 | 5000 tokens |
| 协议等额外预留 | 4096 tokens |
| 逻辑上下文预算 | 64000 tokens；须低于实际所选模型支持的窗口，应用不根据模型名称猜规格 |

这里使用文本 BPE 模型的保守字节预算，不能理解为“48 KB 等于 48000 实际 tokens”。
它不依赖运行时下载 tokenizer；实际 SDK 返回的输入／输出 token 数另外记录。
协议预留也不是供应商消息开销的精确测量。切换模型时应核对其窗口并相应降低配置。

每次模型请求前通过 `call_model_input_filter` 重新组装工作状态，保留最近可容纳的完整工具交换。
reasoning、commentary、function call 与对应 output 一起保留或丢弃，避免悬空调用和响应依赖缺失。
如果固定状态或最新交换本身超预算，则在调用模型前失败，不能静默发送超量上下文。
明确禁用自动 `previous_response_id` 串联，避免本地裁剪后供应商端仍隐式保留被裁掉的历史。

`read_paper` 只返回最多 12 个证据目录项；目录过大时自动减少条数并给出真实 `next_offset`。
`list_evidence` 可以继续分页；`search_evidence` 返回针对查询的少量片段；`read_evidence` 按偏移继续阅读。
字节预算可能让实际返回字符数小于请求的 length，因此必须跟随 `next_start`，不能自行假设偏移。
UI 也按需展开证据、分页读取，不会自动把所有正文加载到浏览器。

用户指定论文 ID 固定保留在工作上下文。若报告未引用其中某篇 PDF，该任务只能是有限覆盖，并明确列出缺口。
已有上传任务快照在解析前和保存证据前都要与输入文件 SHA-256 相符。
这些机制保护上下文规模与来源关系，仍不能替代结论语义、实验可比性和研究完整性的评测。

## 可复现验收

```bash
uv run --locked --extra docling pytest -q
uv run --locked --extra docling ruff check src tests scripts
uv run --locked --extra docling ruff format --check src tests scripts
node --check src/openthesis/web/app.js
```

真实 HTTP 与浏览器验收使用实际公开 PDF、实际 SDK／解析器／SSE，模型部分明确使用脚本夹具：

```bash
# 终端一：使用一个新建的临时验收目录，不要指向正式数据库。
OPENTHESIS_TEST_DATA_DIR=/private/tmp/openthesis-stream-validation \
  uv run --locked --extra docling python -m uvicorn tests.http_fixture:make_app \
  --factory --host 127.0.0.1 --port 8011

# 终端二：PDF_PATH 指向本地的一份真实 PDF；本文记录使用公开 ReAct v3。
uv run --locked --extra docling python scripts/check_streaming_http.py \
  --pdf "$PDF_PATH" --paper-url https://arxiv.org/abs/2210.03629v3 \
  --scripted-model --output data/streaming-http.json

# 本机已装 Chrome 时使用临时 Playwright 环境，无需改生产依赖。
uv run --locked --extra docling --with playwright python scripts/check_workbench_browser.py \
  --pdf "$PDF_PATH" --output-dir data/browser-check
```

浏览器脚本使用隔离的 headless profile。其他系统可通过 `--chrome` 指定 Chrome/Chromium 路径。
脚本模型验证的是输入、调用、流式和上下文管线，不是自主研究能力，也不报告真实模型质量分数。
参考：[SDK streaming](https://openai.github.io/openai-agents-python/streaming/)、
[模型输入过滤](https://openai.github.io/openai-agents-python/ref/run_config/)。
