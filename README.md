# OpenThesis
An AI research assistant built with the OpenAI Agents SDK for literature discovery, paper analysis, research synthesis, and thesis writing support.

首版提供单用户本地网页工作台。输入研究问题后，主 Agent 使用受限工具检索 arXiv、读取 PDF、补查证据并生成报告。Dify 只通过知识库 API 接入；研究编排、任务状态、长期记忆和报告由本项目管理。

已支持论文链接和 PDF 上传，不需要粘贴全文。研究进度与报告草稿通过可恢复 SSE 实时显示；长论文原文保存在证据库，模型仅接收分页目录和有限片段，每轮执行上下文预算检查。使用方式和边界见 [流式输出与论文输入](docs/streaming-and-paper-inputs.md)。

网页新任务现在生成论文阅读卡、实验条件与比较视图，支持逐条核查、更正、冻结材料补证、历史版本和专题固定引用。模型语义提示与人工核查分别记录，缺少证据时可明确拒答。使用方式见[科研工作台](docs/research-workspace.md)，验证结果见[工程验收](docs/reviews/2026-12-02-research-workspace.md)。[研究者试点协议](docs/evaluation/2026-11-30-researcher-pilot.md)的完整真人试点仍待执行。

已实现持续科研会话：报告完成后可在原会话继续追问，默认显示简短研究说明，支持固定报告版本、上下文检查点和有来源、可撤销的长期记忆。使用与边界见[持续会话说明](docs/continuous-conversations.md)，本地验证与尚未完成的生产能力见[工程验收](docs/reviews/2026-12-03-continuous-conversations.md)。[原设计](docs/superpowers/specs/2026-12-02-continuous-research-conversation-memory-design.md)保留完整目标，不代表其中每项能力均已实现。

## 本地运行

需要 Python 3.12+ 和 uv。在仓库根目录执行：

```bash
uv sync --locked --extra docling
cp -n .env.example .env
uv run --extra docling openthesis
```

启动命令默认等同于 `uv run openthesis serve`；`uv run openthesis --help` 可查看诊断与验收子命令。

打开 <http://127.0.0.1:8000>，接口文档在 <http://127.0.0.1:8000/docs>。

OpenAPI JSON 可通过 `/openapi.json` 本地读取；Swagger UI 的脚本与样式来自 CDN，需要浏览器能够访问该资源。

`.env.example` 显式启用 `demo`：使用标识清楚的合成材料，不调用模型或真实学术源。它用于验证界面、任务、记忆和证据闭环，不能用于评价论文研究质量。

真实研究需要在 `.env` 设置：

```dotenv
OPENTHESIS_MODE=live
OPENTHESIS_OPENAI_API_KEY=你的密钥
OPENTHESIS_MODEL=你账户可用的模型名称
```

使用其他兼容 Responses API 的服务时，可在 `.env` 持久配置 `OPENTHESIS_MODEL_BASE_URL`；例如 DeepSeek 官方地址为 `https://api.deepseek.com`。密钥仍填写到本地 `OPENTHESIS_OPENAI_API_KEY`。可选 `OPENTHESIS_MODEL_REASONING_EFFORT` 仅向支持的模型传入推理强度，留空保留提供方默认；支持值仍以实际提供方为准。推理与可见报告可能共享输出额度，不能只按可见答案长度配置 `OPENTHESIS_CONTEXT_OUTPUT_TOKENS`。

本地 `local` 使用适合小语料的 BM25 词法检索：Unicode 词项、中文双字词及单字查询，按页抑制同论文重复文本。Dify 经原文校验的命中与本地候选按排名融合，避免漏掉同篇论文的其他相关页；这不提供跨语言语义匹配。实际模型权限与结构化输出兼容性需要使用账户验证。没有密钥时真实任务返回 503，不会自动降级成演示报告。

## Dify 仅作知识库

已创建可用的[学术方法知识库与 Dify 导入包](docs/knowledge-base/README.md)：18 个有来源的方法单元、独立 Agent 检索工具和 50 个固定检索控制问题。本地默认可用；方法知识与当前任务论文原文分开处理。

`OPENTHESIS_GUIDANCE_ENABLED=false` 同时移除方法检索工具和对应提示，可用于相同论文、模型及预算下的开关对照。该开关不会关闭论文证据检索。

```bash
uv run --locked openthesis knowledge build
uv run --locked openthesis knowledge search --query '如何提取论文核心论点和证据链'
uv run --locked openthesis knowledge evaluate --output data/knowledge-controls.json
```

任务默认不向 Dify 外发论文或 query；配置远端方法/论文库后，可在工作台阅读设置中逐任务允许，或提交 `allow_cloud_knowledge=true`。远程模型仍按现有配置接收原文片段，该开关仅控制知识库服务。

已有 Dify Classic 知识库时配置：

```dotenv
OPENTHESIS_KNOWLEDGE_BACKEND=dify
OPENTHESIS_DIFY_BASE_URL=https://你的服务地址/v1
OPENTHESIS_DIFY_DATASET_ID=知识库ID
OPENTHESIS_DIFY_API_KEY=知识库API密钥
```

Service API 地址应从实际部署控制台复制。适配器直接使用 create-by-text、索引状态和 retrieve 接口，不调用 Dify Chatflow、Workflow 或 Agent API。高质量索引需要 Dify 中已有可用的 embedding 配置。当前新 Cloud Agent Knowledge Base API 与 Classic 不同，不能直接替换配置。

论文原文先保存到本产品，再导入 Dify。只有匹配到已保存论文原文的命中才会返回正式证据；命中内容无法定位时不猜测页码。Dify 超时等错误记录为任务事件，研究工具会明确降级到已保存资料的本地关键词检索。入库 POST 结果不确定时保留 `uncertain`/`creating` 状态，不盲目重复创建；需要在目标 Dify 对账处理。

当前导入映射按研究任务隔离，同一论文在不同任务中可能重复导入。跨任务资料库去重、索引清理和运营管理属于后续迭代。RAGFlow 为候选替换后端，当前未实现其适配器。

## 持久化与 Supabase

SQLite 默认写入 `data/openthesis.db`；论文原始 PDF 在 `data/papers/`。这些本地文件已忽略，不会进入 Git。用户研究偏好通过工作台主动写入、更新和删除；生成报告不会自动升级成长期事实。

连接 Supabase Postgres 时，将服务端数据库连接字符串配置为 `OPENTHESIS_DATABASE_URL`，使用 SQLAlchemy 的 `postgresql+asyncpg://` URL。密码中的保留字符需要正确 URL 编码；连接与 SSL 参数使用目标项目的实际设置。执行迁移后启动：

```bash
uv run alembic upgrade head
uv run openthesis
```

Postgres 不在应用启动时自动修改 schema；SQLite 本地模式可自动初始化。Postgres 初始迁移会对业务表启用 RLS，不创建面向浏览器的直接访问策略；应用使用具有所需权限的服务端连接。本版是单用户应用，不提供多租户权限模型，数据库凭据始终只在服务端。

当前 PDF 产物仍在本地目录；若后端换成远程 Postgres，PDF 目录也需随应用备份。Supabase Storage 上传与语义记忆索引尚未实现；简单偏好采用关系表精确读取。

## 任务与证据边界

- 任务状态：`queued → running → completed / partial / failed / cancelled`。取消、重试与任务事件可在网页操作。
- 数据库租约允许过期任务被接管；旧执行者不能覆盖取消状态或新租约的结果。首次重启可能要等待原租约到期，默认最多 60 秒。
- 已保存论文与证据可复用；中断时尚未完成的模型调用可能重做，不保证外部请求恰好一次。
- 自动接管继承已消耗的工具次数、模型轮次及首次执行开始的墙钟截止时间；停机时间也计入时间预算。人工重试保留证据，并明确开启新预算周期。当前周期用量在任务详情返回，历史已报告的模型用量保留在事件中；中断时未返回的模型调用不能推算实际计费 token。
- 限制全文数量、工具次数、模型轮次、下载字节数、PDF 页数与任务时间。当前不提供基于实时模型价格的货币预算。
- 默认单进程 worker；arXiv 客户端在应用内共享 3 秒限流和查询缓存。不要通过多个 Uvicorn worker 绕过该限制。
- PDF 下载只允许 arXiv 白名单路径，重定向逐次检查；每次下载独占临时文件，已发布快照不能被旧执行者覆盖。原有 pypdf 解析有 CPU、墙钟和 RSS 守卫，默认 RSS 阈值 512 MiB（`OPENTHESIS_MAX_PDF_MEMORY_MB` 可配置）。启用研究 MCP 后使用 Docling 布局与表格提取，独立进程默认 3 GiB 采样 RSS 预算；OCR 默认关闭且尚未做扫描件质量验收。当前目标为 macOS/Linux，采样限制可能短暂越过阈值，复杂公式及跨页表格仍需专项验证。
- 每条结论必须给出本任务证据 ID 和逐一匹配的原文摘录，保存的文本哈希也会被核对。模型现在生成成对的 `citations: [{evidence_id,start,end}]`，直接选择工具提供的原文位置；服务端检查范围、已读取片段及原文哈希，再构造既有 `evidence_ids` / `supporting_quotes` 字段。公共报告增补可选 `citations` 位置字段，历史报告继续可读。PDF 证据保存原始 PDF SHA-256，页码为 PDF 页序号；网页单独标为摘录。论文作者结果至少需一条 PDF 证据，全网页报告不能声明充分覆盖。
- 新报告摘要确定性引用前三条不同主张的陈述，不另生成事实。`usage.citation_spans` 保留引文的原文字符位置（Unicode code point、左闭右开）、内容/PDF/引文哈希；显式选择的位置经过验证后保留，同页重复文本也无需猜测位置。没有位置的历史引文仍按唯一匹配定位，歧义时留空。`summary_policy=claim_bound_v1` 标明摘要绑定规则。覆盖程度由模型判断，界面和 Markdown 区分作者报告、系统综合与待验证假设。
- 研究阶段硬性保留最后两轮额度，用于无工具的报告收尾及至多一次修复；最小两轮任务保留一轮收尾。普通工具预算留一个余量，修复只用本地已保存原文，不再调用外部工具。修复次数先记录到当前任务周期的事件中，租约接管不会重置；人工重试开始新周期。`report_validation` 只保存错误码和主张/引用索引，不记录失败模型全文。无法修复时显示中文原因与位置并停止发布。剩余预算、取消、墙钟截止时间仍由现有任务机制执行。
- 上述规则验证来源关系与原文摘录；语义蕴含、实验可比性和研究完整性仍需人工样本评测。报告显式保留局限与未解决问题。

服务默认只监听 `127.0.0.1`。这是本地单用户产品；公网、多用户部署应先补认证、授权与额度控制。SDK tracing 默认关闭，避免默认上传研究内容；日志不打印密钥和完整模型响应。

## 代码结构

```text
src/openthesis/
  domain.py       请求、论文、证据、报告与引用校验
  storage.py      任务租约、事件、论文、证据与显式记忆
  knowledge.py    本地关键词检索与 Dify 知识库适配
  retrieval.py    多语言词法召回、排名融合及原文摘录窗口
  research/       arXiv、PDF 读取、Agents SDK 主研究引擎
  mcp/            独立研究工具服务、客户端、三个提供方与真实验收
  worker.py       持久化任务执行、续租、取消与终态保护
  api.py          HTTP API 与应用生命周期
  web/            本地工作台
alembic/          数据库迁移
tests/           契约、外部接口、SDK 循环与 API 行为测试
```

## 开发验证

微调准备工具已提供本地候选采集、修订审核、用途权利与论文族导出门禁、冻结资料对照评测及报告阶段模型路由。操作见[微调准备工程](docs/fine-tuning-preparation.md)；捕获默认关闭，不会自动训练或审核模型输出。

```bash
uv sync --locked --group dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
node --check src/openthesis/web/app.js
```

配置诊断不打印密钥、数据库用户名/密码或远程连接字符串，也不会建立外部连接：

```bash
uv run openthesis doctor
uv run openthesis doctor --require-live
```

`--require-live` 在缺少模型配置时返回非零；配置齐备也不等同于账号权限、模型兼容性或网络已联调成功。

近期论文取舍与本轮改进见[研究核对](docs/research/2026-11-29-recent-agent-improvements.md)及[代码审查与验证记录](docs/reviews/2026-11-29-agent-improvements.md)。

无需模型密钥即可独立验证公开论文检索、下载和受限解析。该命令访问公开 arXiv，默认缓存 PDF 到忽略的 `data/source-checks/`，并可输出不含正文的 JSON 记录：

```bash
uv run openthesis check-sources --query 'ti:ReAct AND ti:Synergizing' \
  --output data/source-check-report.json
uv run openthesis evaluate evals/provenance_controls.json \
  --output data/evaluation-report.json
```

引用评测使用明确标识的合成控制语料，区分来源结构有效与结论受支持；它既不是模型裁判，也不是学术准确率分数。说明见 [评测样例](evals/README.md)。

HTTP 演示（先启动服务）：

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS -X POST http://127.0.0.1:8000/api/tasks \
  -H 'Content-Type: application/json' \
  -d '{"topic":"Agent 的持久化记忆如何设计？"}'
```

测试中的 arXiv/Dify 使用 HTTP MockTransport，SDK 集成测试使用脚本化模型运行实际 Runner 与函数工具。它们不等同于真实模型、Dify 实例或 Supabase 的联网验收。选型来源见 [技术调研](docs/research/2026-11-28-memory-rag-tools.md)，实现边界见 [首版设计](docs/superpowers/specs/2026-11-28-research-agent-design.md)。

独立模型审查与修复记录见 [初始代码 Review](docs/reviews/2026-11-29-initial-review.md)。

新增诊断与评测入口经过 [增量 Review](docs/reviews/2026-11-29-validation-cli-review.md)。[真实 arXiv/PDF 检查记录](docs/validation/2026-11-29-arxiv-check.json)与[合成引用控制记录](docs/validation/2026-11-29-provenance-controls.json)分别保留了验证边界。
## 研究 MCP 工具

已实现独立 stdio MCP Server，接入 OpenAlex、Docling 和 Firecrawl，并接入现有研究引擎。
完整配置、Codex 接入、工具契约与测试边界见 [研究 MCP 说明](docs/mcp-server.md)。

```bash
uv sync --locked --extra docling
uv run --locked --extra docling openthesis check-mcp --output data/mcp-check.json
```
