# 研究 MCP Server

本次范围是独立的本地研究工具服务和 OpenThesis 客户端，不把研究编排交给知识库产品。
用户已要求直接完成实现、接入与效果测试。保留 Python 架构，使用已安装并锁定的 MCP Python SDK 2.x API。

## 结构与工具

```text
SDKResearchEngine → 持久化额度检查 → ResearchMCPClient → stdio MCP Server
                                                        ├─ OpenAlex HTTP
                                                        ├─ Docling 独立 CPU 进程
                                                        └─ Firecrawl CLI / HTTP
```

| 操作 | 作用 | 返回与限制 |
|---|---|---|
| `openalex_search` | 自然语言发现论文 | 摘要、作者、DOI、原始 OpenAlex ID、可用的 arXiv 副本；每页最多 10 条，最多 5 页 |
| `docling_parse` | 结构化读取 arXiv PDF | 原 PDF 页码、Markdown、表格、PDF SHA-256；默认前 5 页，论文总页数和下载大小受配置限制 |
| `firecrawl_search` | 补充网页搜索 | 最多 5 条；发现结果不是报告证据 |
| `firecrawl_scrape` | 读取公开 HTTPS 网页 | 最多 60000 字符，保留最终 URL 和内容哈希；不开放 crawl、浏览器动作或任意执行 |

三个提供方对应四个可组合操作，均声明只读工具和结构化输出。
主 Agent 通过受控 SDK function tools 使用它们，所有外部操作先记入现有数据库工具预算。
MCP 连接每个研究任务建立一次并随任务关闭；不会导入 Codex 的其他 MCP 工具。

`discover_papers` 保存有 arXiv 副本的候选论文；其他论文只返回元数据并明确全文缺口。
`read_paper` 在启用 MCP 时使用 Docling；关闭时保留原有 pypdf 流程。
主应用负责共享的 arXiv 检索/下载节流，Docling 复用已保存的不可覆盖 PDF 快照。
工作台和工具统一快照命名，arxiv.org/export.arxiv.org 共享键，版本号仍区分。
引擎核对工具来源和原始 PDF 哈希后保存证据，导出报告也附原件哈希。

PDF 与网页证据使用 `source_kind` 区分。网页在模型上下文中无 PDF 页码，在工作台和报告中标为网页摘录。
作者论文结果至少需要引用 PDF；全部引用网页的报告不能声明充分覆盖。
这两条是必要的结构守卫，不能判断引用段落是否真正支持结论，也不能保证混合引用中的实验数值正确。

## 安装与本地使用

```bash
cd /Volumes/Work/github/OpenThesis
uv sync --locked --extra docling
uv run --locked --extra docling docling-tools models download layout tableformer --output-dir ./data/docling-models
cp -n .env.example .env
```

本机已经安装依赖并缓存布局/表格模型到忽略的 `data/docling-models`（约 669 MB）。
本机 `.env` 已从示例创建，启用研究 MCP、设置上述模型路径；目前仍为明确的 demo 模式，没有复制任何密钥。
使用真实研究时，在本地 `.env` 设置 `OPENTHESIS_MODE=live` 与可用的模型/key。

```dotenv
OPENTHESIS_RESEARCH_MCP_ENABLED=true
OPENTHESIS_DOCLING_ARTIFACTS_PATH=./data/docling-models
OPENTHESIS_FIRECRAWL_TRANSPORT=cli
```

Firecrawl CLI 模式使用当前机器 `firecrawl login` 的登录状态；本次真实测试使用了已有登录。
另可设置 `OPENTHESIS_FIRECRAWL_TRANSPORT=api` 与 `OPENTHESIS_FIRECRAWL_API_KEY` 直连官方 v2 HTTP API。
OpenAlex 支持可选的 `OPENTHESIS_OPENALEX_API_KEY`，使用 Bearer header；本次公开测试未使用 key。
不在对话或 Git 文件中放密钥。

```bash
# 独立服务：stdout 专用于 MCP JSON-RPC；诊断写 stderr。
uv run --locked --extra docling openthesis-mcp

# 真实公开源验收，无需模型 key。搜索/抓取可能消耗 Firecrawl 账户额度。
uv run --locked --extra docling openthesis check-mcp --output data/mcp-check.json

# 工作台。demo 模式不调用模型或研究工具。
uv run --locked --extra docling openthesis serve
```

`check-mcp` 自动启动服务，检查论文身份为 arXiv 2210.03629，读取固定 v3 快照前 5 页，再搜索和读取项目网页。
每项保存成功/失败、耗时和来源；会话失败也覆盖指定报告，避免误读旧成功记录。

## Codex 接入

本机已新增全局配置 `openthesis-research`，未改动已有服务。命令为本项目虚拟环境的 Python，参数为
`-m openthesis.mcp.server --no-env-file`，只传绝对的 PDF/Docling 模型目录。
重新加载 MCP 或新开 Codex 会话后可发现新工具；当前对话的工具清单不保证动态更新。

```bash
codex mcp list
```

其他 MCP 客户端可使用同一命令与环境变量；无需开放 HTTP 端口。
独立 `openthesis-mcp` 默认读取当前目录 `.env`，仅识别研究工具配置字段。
应用派生的服务使用 `--no-env-file`，只接收工具配置白名单，不读取模型、数据库或 Dify 凭据。
Docling/Firecrawl 再分别使用最小环境；Firecrawl 可读取其自身 HOME 配置中的登录状态。

## 资源与异常边界

- 客户端固定模块命令、四操作允许列表、调用超时、结构化结果验证。
- 默认 Docling CPU 两线程、3 GB 采样 RSS 预算、240 秒调用上限；独立进程组在超时、取消或结束时回收。
  RSS 是采样限制，不是内核硬限制。进程组实现针对本项目当前 macOS/Linux 本地运行环境。
- OCR 默认关闭，面向有文字层论文；扫描件需显式启用并准备 OCR 模型，当前验收不包括 OCR。
- Docling 的表格结果可能出错；图表曲线、公式及跨页表格不在本次质量保证范围。
- HTTP/CLI 响应上限 2 MB；网页只保留限长正文。工具返回不包含服务错误体、堆栈或认证值。
- Firecrawl 只接收公开 HTTPS 地址，拒绝显式本地/IP、凭据、特殊端口，核对最终地址。
  远端的 DNS 解析与逐跳网络限制由实际 Firecrawl 部署负责，不宣称在本地实现了远端 DNS 固定。
- Firecrawl 读取单 URL，PDF 抓取最多一页；完整论文实验仍走 Docling。
- Dify 仍只管理既有知识库检索，Supabase/记忆方案不因 MCP 接入改变。

## 验证证据与边界

见 [真实工具记录](validation/2026-11-29-mcp-live.json) 和 [审查修复记录](reviews/2026-11-29-mcp-review.md)。
ReAct v3 PDF SHA-256 与此前 arXiv 验收相同。前 5 页提取 19439 字符、1 张表；单独读取第 5 页仍返回原页码 5。
表 1 的 ReAct 行提取 HotpotQA EM 27.4、Fever Acc 60.9，与同一原始 PDF 的独立 pypdf 文字抽取一致。
这验证了一个样本中的表格行/列关联，不是代表性论文表格准确率。

另已完成 [完整 33 页验收](validation/2026-11-29-mcp-full-paper.json)：134325 字符、12 个表格结构候选，
缓存原件与模型下 Docling 耗时 26.16 秒。字符数包含 Markdown 格式，不能作为准确率指标。

离线协议测试通过真实 stdio 传输和 HTTP mock 验证四操作；实际 SDK Runner 脚本模型完成发现→论文读取、网页搜索→证据保存和报告检查。
联网验收是真实提供方调用，但尚无真实模型 key，不能把它描述成自主研究报告的质量评测。
`evals/research_mcp_questions.xml` 是基于固定论文的 10 个待运行模型评测问题，答案已与保存 PDF 文本/实际工具结果核对；尚未运行模型评分。

官方依据：[MCP Python SDK v2](https://py.sdk.modelcontextprotocol.io/v2/)、
[OpenAlex 接口](https://help.openalex.org/api/llm-quick-reference/)、
[Docling 自定义转换](https://docling-project.github.io/docling/_generated/examples/custom_convert/)、
[Firecrawl Search](https://docs.firecrawl.dev/api-reference/endpoint/search)、
[Firecrawl Scrape](https://docs.firecrawl.dev/api-reference/endpoint/scrape)。
