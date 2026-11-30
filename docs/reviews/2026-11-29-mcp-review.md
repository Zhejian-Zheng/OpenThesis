# 研究 MCP 接入审查与验收

## 独立审查

按用户此前要求，继续由独立 `gpt-6.2-astra / xhigh` Agent 做只读审查。
审查范围为 MCP 服务/客户端、三个提供方、Docling 进程、研究引擎接入、诊断、证据契约及测试。
没有读取真实密钥、修改代码或重复调用线上服务。

首轮未发现 Critical，提出 6 项 Important 和 3 项 Minor。
修复核对又发现 1 项兼容性 Important 与 1 项错误输出 Minor。以下均已修复并由主线程测试验证，
不把主线程验收描述成独立审查者对最后代码的再次全库背书。

| 发现 | 修复与验证 |
|---|---|
| MCP 重新加载应用 `.env`，工具子进程继承应用秘密 | 独立 `ResearchToolSettings`；派生 MCP 使用 `--no-env-file`；两个工具分别使用环境白名单。测试无效应用 dotenv 不影响 MCP，工具配置不包含应用凭据。 |
| 短命后代让 RSS 监控提前退出，回收可能遗留后代 | 分别忽略退出子进程，持续检测；独立 POSIX 进程组，有界回收并同时保护 AnyIO/原生 asyncio 取消。实际子进程取消、后代终止和模拟短命进程后超限均有回归。 |
| CLI 响应超限后 PIPE 可能使 wait 卡住 | stdout 使用独占临时文件，执行中监测大小，最终有界读取 2 MB；超时/超量共用进程组回收。用实际 Python 子进程写 3 MB 的回归在期限内结束。 |
| 网页可作为唯一论文实验依据，模型上下文漏来源类型 | 作者结果至少引用 PDF，全网页不能声明充分覆盖；检索、恢复和读取均包含 `source_kind`，网页不向模型提供占位 PDF 页码。 |
| Docling 和工作台 PDF 快照定位不同，丢弃原件哈希 | 统一 arXiv/export 快照键；父应用共享检索/下载节流，工具复用不可覆盖原件；核对 Docling 来源与原件 SHA-256，随证据保存。真实 SDK 脚本模型测试拒绝错误的 PDF 哈希。 |
| Firecrawl 保存原始 URL，未核对实际最终来源 | 优先使用并校验 `metadata.url`；原始和最终 URL 不同、最终 URL 为本地地址均有回归。 |
| 重读网页可能返回 60000 字全文 | 首次与缓存都只给 4000 字预览及完整长度，全文通过证据偏移读取。 |
| 验收仅检查标题含 ReAct | 同时匹配确切基础 arXiv ID 2210.03629，文档使用已知 v3 快照。 |
| 会话失败时旧成功报告可能保留 | `check-mcp` 的失败也覆盖指定可写报告。 |
| 统一快照键导致旧 export 文件不可下载 | 只对已验证 arXiv URL 兼容旧文件名；必要时以不覆盖的硬链接提升为新键，保留原件。API 实测仅有旧文件的任务仍可下载。 |
| 输出路径不可写时错误处理再次失败 | 写失败报告失败后输出安全 stdout JSON 并返回 2；目录目标有回归。 |

## 验证结果

- 全量 **88 passed**（13.95 秒）；Ruff lint、37 文件格式检查、前端 JS 语法检查通过。
- 安装的 MCP Python SDK 2.3.0；按实际源码验证 Context、snake_case 字段、结构化输出及 stdio 生命周期，未套用旧 FastMCP API。
- 真实 stdio 协议：发现四操作及输入/输出 schema，拒绝不在白名单中的调用。
- 实际 SDK Runner 脚本模型：OpenAlex 发现 → Docling 阅读，Firecrawl 搜索 → 网页保存，引用检查；持久化 4 次工具调用、5 次模型调用。错误快照不能进入正式 PDF 证据。
- `openthesis-research` 已注册到本机 Codex；按注册的实际命令和环境初始化会话并列出四个操作。
- 本机创建 `.env`，仍为 demo，无模型 key；研究 MCP 已启用，模型目录已配置。未创建云资源。

## 真实效果样本

[前 5 页记录](../validation/2026-11-29-mcp-live.json) 与
[完整论文记录](../validation/2026-11-29-mcp-full-paper.json) 均为通过真实 MCP 的实际提供方调用，没有模型生成或合成降级。

| 检查 | 观察结果 |
|---|---|
| OpenAlex | 找到正确 ReAct 论文、DOI、arXiv 副本及相关研究 |
| Docling 前 5 页 | 19439 字符，1 个表格结构 |
| Docling 完整论文 | 33 页，134325 字符，12 个表格结构候选，26.16 秒；PDF 和模型已在本地缓存 |
| 指定第 5 页 | 返回原页码 5；表 1 的 ReAct 行为 HotpotQA EM 27.4、Fever Acc 60.9，与同一 PDF 的 pypdf 文本一致 |
| Firecrawl 搜索 | 项目主页、官方代码库、arXiv 三条结果 |
| Firecrawl 抓取 | 项目页正文 4395 字符，保存最终 URL 和 SHA-256 |

两个 Docling 样本的 PDF SHA-256 均为
`f285b0971ae4a790e402fb93966bed3adde2cf0a04977d08b2b40d6ab0cace69`，与此前公开源验收原件相同。
字符数增加包含 Markdown/表格格式，不能据此判断召回质量提升；结构候选数量也不是正确表格数量。

尚无真实模型 key，未执行自主研究报告质量评分。10 个固定论文参考问题在
`evals/research_mcp_questions.xml`，仅核对参考答案，未声称运行模型评测。
OCR、跨页表格、公式和跨论文实验可比性仍需有代表性的标注样本。

## 复跑

```bash
cd /Volumes/Work/github/OpenThesis
uv sync --locked --extra docling
uv run --locked --extra docling pytest -q
uv run --locked --extra docling ruff check src tests
uv run --locked --extra docling ruff format --check src tests
node --check src/openthesis/web/app.js
uv run --locked --extra docling openthesis check-mcp --page-end 40 --output data/mcp-check.json
codex mcp list
```

Firecrawl 复测可能消耗其账户额度；MCP 检查不调用模型，不需要 OpenAI key。
