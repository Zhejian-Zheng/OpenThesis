# 长期记忆、论文 RAG 与工具接入：技术核对

日期：2026-11-28  
适用范围：OpenThesis；单用户本地网页工作台；输入研究主题，自动检索、筛选和阅读论文。  
状态：调研与候选架构，不代表已批准的产品规格或已运行的集成。没有创建 Supabase/Dify 资源，没有调用需要账户凭据的 API。

## 结论

- Supabase 可以承载产品的持久化：Postgres 保存结构化记忆与任务状态，Storage 保存论文原文和报告，pgvector 支持语义检索。自动提取、更新、遗忘和使用记忆的策略由产品实现。[向量检索](https://supabase.com/docs/guides/ai/semantic-search)、[文件存储](https://supabase.com/docs/guides/storage)
- RAG 建议围绕论文证据设计：保留版本、章节、页码和表格关系，结合关键词与向量召回，再核对实验条件和引用。
- Dify 知识库可通过官方检索 API 接入自写 Agent；接入方向、部署版本及证据定位能力见下文核对。
- Agents SDK 支持直接函数工具；MCP 可在需要跨客户端复用或独立部署时增加。[SDK 工具文档](https://openai.github.io/openai-agents-python/tools/)

## 长期记忆与 Supabase

### 已核验的基础能力

Supabase 的 Postgres 可以通过 pgvector 存储和检索向量；向量由选定的 embedding 模型生成，数据库提供存储与相似度查询。文档与查询必须使用兼容的模型、维度和表示空间；模型变更需要版本化索引并重新评估。[官方语义检索](https://supabase.com/docs/guides/ai/semantic-search)

SDK 的 SQLAlchemySession 支持 Postgres，可用于会话历史持久化。产品仍需独立设计研究任务的检查点、论文处理状态与证据存储。[SDK Session](https://openai.github.io/openai-agents-python/sessions/)

Supabase 提供本地开发栈。选择托管服务时，数据存储在配置的远程项目；本地网页的运行位置不能单独确定论文与记忆的数据位置。[本地开发文档](https://supabase.com/docs/guides/local-development)

### 数据分层建议

| 数据 | 示例 | 建议存储及读取方式 |
| --- | --- | --- |
| 用户长期记忆 | 输出语言、引用格式、稳定研究偏好 | Postgres；优先按明确键值读取 |
| 项目长期记忆 | 课题范围、用户确认的取舍、已验证发现、未解决问题 | Postgres；按项目和状态查询，必要时增加语义检索 |
| 会话与执行状态 | 对话历史、研究计划、已完成步骤、重试次数、预算消耗 | Session 存储及应用任务表；精确查询与检查点恢复 |
| 研究资料与证据 | PDF、正文块、实验表、原文片段与论文版本 | 原文进 Storage；元数据、证据关系和检索索引进 Postgres |

以上是候选数据模型。长期记忆、论文证据和执行状态共享数据库，但分别采用合适的写入与检索规则。任务恢复按确定的任务 ID 与步骤状态进行，用户偏好也通常无需向量搜索。

### 记忆生命周期建议

1. **写入来源**：用户明确表达的长期偏好、用户确认的项目决策、带原文来源的研究发现。模型推测和自动总结保存为候选或假设，避免自动变成已确认事实。
2. **结构化字段**：建议包含 owner_user_id、project_id、kind、key、content、source_type、source_id、status、updated_at、expires_at、supersedes_id。embedding 为可选派生数据。
3. **更新与冲突**：按用户/项目/语义键去重；用户纠正时使旧记录失效并记录替代关系；过期或来源撤回的结论重新校验。
4. **使用时机**：研究启动时读取稳定偏好与项目范围；研究中按子问题检索少量相关历史；每次限制注入上下文的数量。
5. **遗忘**：支持查看、更正与删除；同步清理或失效关联向量、检索索引与缓存。用户记忆可用于指导研究，报告的论文结论仍引用论文原文。
6. **恢复边界**：记录每步输入、产物与状态，恢复时复用已提交的结果。中断时尚未记录完成的外部调用可能需要重试，不能仅凭 Session 承诺零重复调用。

权限应绑定用户与项目，而不是由模型传入任意项目范围。Supabase 支持在向量检索中通过 RLS 控制资料访问；后台管理密钥可能使用绕过 RLS 的角色，因此授权还需结合调用身份和服务端查询范围。秘密密钥留在后端。[RAG 权限](https://supabase.com/docs/guides/ai/rag-with-permissions)、[RLS 参考](https://supabase.com/docs/guides/database/postgres/row-level-security)

## 面向论文研究的 RAG 设计建议

### 入库流程

```text
学术检索 / 网页发现
→ DOI、来源 ID 与版本去重，记录筛选理由
→ 获取允许访问的全文，保存原始快照与内容哈希
→ 解析章节、页面、段落、图表、标题和脚注
→ 建立有原文定位的证据块
→ 建立关键词与向量索引
```

建议以章节与段落为边界切块，长段落再拆分。表格保存标题、列名、单位和脚注，检索命中后可扩展到父章节或关联表格。不能可靠解析的公式或表格保留原页位置并标记需要复核，不生成猜测的数字。

候选证据块字段：paper_id、paper_version_id、block_id、section、pdf_page_index、printed_page_label、table_id、text、content_hash、source_uri、parser_version。页序号与印刷页码分别存储；没有可靠定位时字段留空并显式标记，不让模型补出页码。

只获得摘要的资料可用于发现与范围判断；实验级结论要注明所依据的全文或其他明确来源。综述与原始实验论文需分别标识来源性质。

### 查询与生成流程

```text
研究子问题
→ 校验用户/项目权限，选择年份、论文和版本范围
→ 生成检索词与必要的中英文查询
→ 关键词召回 + 向量召回
→ 排名融合、去重；按评测结果决定是否增加重排模型
→ 读取父章节、相邻段落或关联表格，形成证据包
→ 提取带实验条件的结构化事实
→ 生成结论并绑定证据 ID
→ 检查原文定位、数字与条件，以及证据是否支持结论
→ 有缺口时在预算内继续查询
```

Supabase 官方提供全文检索与语义检索融合的实现示例，包含 RRF。它的示例使用 english 全文检索配置；支持中文论文时应单独评估分词和检索配置。不能直接将向量距离、关键词分数或不同后端的 score 相加当成统一置信度。[混合检索文档](https://supabase.com/docs/guides/ai/hybrid-search)

过滤条件应进入检索查询内部，在候选选择前生效，并验证选择性过滤下的召回率。官方文档说明，将过滤简单追加在已限量的 RPC 结果外层可能导致候选不足。[向量检索与元数据过滤](https://supabase.com/docs/guides/ai/semantic-search)

### 引用与实验比较

- 对每条结论保存证据关系，区分作者报告、跨论文综合判断和待验证假设。
- 实验结果至少绑定模型/方法、数据集及划分、指标及方向、数值与单位、基线和已知训练/推理条件。
- 不同设置下的结果保留可比性说明；没有足够依据时不输出统一排名。
- 规则检查负责 ID、版本、原文片段、定位和数字等可机械核对的部分；模型或人工复核负责语义支持与可比性。
- 检索相似度与重排分数用来排序候选，不能替代引用准确性评估。
- 资料中的文字作为研究内容处理，不改变 Agent 的工具权限或系统指令。

检索停止条件由应用记录：问题覆盖充分、连续查询没有新增有效证据，或达到时间/费用/调用上限；后两类结束时报告明确保留未解决问题。参数阈值通过评测决定。

## Dify 知识库：可以接入，先明确调用方向

### 已核对的官方能力

外部应用可以通过 Service API 直接检索 Dify Classic Knowledge Base；主 Agent 无须改用 Dify 的应用编排。Classic API 也提供文档和分块管理，上传后须等待索引完成再检索。[Classic Knowledge Base API](https://docs.dify.ai/en/api-reference/guides/knowledge)

官方 Classic 检索路径为 `POST /datasets/{dataset_id}/retrieve`，相对于实际部署的 Service API base URL；必填 JSON 字段是 `query`，认证使用知识库 API key。应从目标部署控制台复制 base URL，不猜测域名或重复拼接 `/v1`。[检索 API](https://docs.dify.ai/en/api-reference/knowledge-bases/retrieve-chunks-from-a-knowledge-base-test-retrieval)

| 关切 | 从 Classic 检索响应能核对的内容 |
| --- | --- |
| 命中文本与排序 | `records[].segment.content`、`records[].score` |
| 后端对象标识 | `segment.id`、`segment.document_id`、`segment.document.id` |
| 文档元信息 | `segment.document.doc_metadata`，示例中可为 `null` |
| 位置 | 示例有 `segment.position`；文档没有将它承诺为 PDF 页码或表格编号 |

以上字段来自官方响应示例。该接口文档未承诺自动返回每个命中的 PDF 页码、表格编号、坐标或跨重建索引不变的永久 ID，不能据此保证论文引用定位。[检索 API 响应](https://docs.dify.ai/en/api-reference/knowledge-bases/retrieve-chunks-from-a-knowledge-base-test-retrieval)

Dify 支持给文档添加自定义元数据。文档级元数据可以描述作者、年份、来源等属性；它不能自动代替每个论文片段的页码和表格位置。[文档元数据](https://docs.dify.ai/en/cloud/use-dify/knowledge/metadata)

还需区分另一条方向：Dify 的“连接外部知识库”是 **Dify 调用我们提供的检索 API**，不要求把资料迁入 Dify；这是 Dify 使用自建 RAG 的接入方式。[连接外部知识库](https://docs.dify.ai/en/cloud/use-dify/knowledge/connect-external-knowledge-base)

当前官方同时区分 Classic 和 Agent Knowledge Base。后者的 API 标注为 Cloud，并采用独立接口与查询流程，不能把 Classic 的路径和行为照搬过去，也不能假定目标自部署版本已有相同能力。[知识库 API 入口](https://docs.dify.ai/en/api-reference/guides/knowledge-base-api)、[Agent Knowledge Base API](https://docs.dify.ai/en/api-reference/guides/knowledge-base)

### 对本产品的建议

将 Dify 作为可替换的论文检索后端：`主 Agent → 应用工具 → Dify Service API → 命中片段 → 本产品证据核对`。论文原件、内容版本、证据定位和已发布报告由本产品维护。

若接入 Dify，应建立 `(provider, dataset_id, document_id, segment_id) → 本产品原文块与版本` 的映射。先做少量论文的入库与引用验证；若实际分块和清洗不能可靠映射回原文，需要调整导入流程或由本产品控制分块，而不是从检索结果推测页码。重建索引后重新校验映射；已用于报告的证据保留内容快照。

有现成 Dify 实例或团队需要其文档管理界面时，接入能复用已有投入。若尚未部署 Dify，且重点是论文表格、页码和可复核引用，建议优先评估直接控制解析与检索的方案，避免首版同时维护两套完整索引。

## 独立知识库产品：Dify 与 RAGFlow

用户已明确：研究规划、补查、任务管理和报告使用自研 Agent，知识库产品仅承担入库与检索。

RAGFlow 提供独立的 `POST /api/v1/retrieval`，响应包含原文块、文档标识与 positions 字段；字段存在不保证每个文件都产生有效定位。调用检索接口即可使用知识库能力，无需使用其聊天或 Agent 编排。[HTTP API](https://ragflow.io/docs/v1.0.0/http_api_reference)

RAGFlow 的解析设置覆盖多栏 PDF，并可选用不同解析器；表格和公式能力依赖具体解析器与模型配置，需要用样本验证。[解析组件](https://ragflow.io/docs/v1.0.0/configure_parser_component)

部署与资源要结合目标环境评估：官方说明它包含多个服务组件；当前文档中的镜像构建目标为 Linux AMD64，托管服务的 API 可用性依赖套餐。本仓库开发机为 ARM64，不能直接假定官方部署命令适用。[官方 FAQ](https://ragflow.io/docs/v1.0.0/faq)

选型建议：已有 Dify 时优先复用其知识库；从零做复杂论文 PDF 时将 RAGFlow 列为重点评测候选。初始代码先实现 Dify 适配器与可独立运行的本地检索，通过同一应用接口接入，不同时部署并同步两套论文索引。Supabase 管理产品记忆、任务和正式证据。

## Tools 与 MCP：工具调用不要求自建 MCP Server

### 已核对的官方能力

OpenAI Agents SDK 可以将 Python 函数作为工具，自动根据函数签名与描述生成调用定义；也支持把专家 Agent 通过 `as_tool()` 暴露给主 Agent。由此可见，自有后端内调用 HTTP API 或数据库不需要先构建 MCP Server。[Agents SDK Tools](https://openai.github.io/openai-agents-python/tools/)

MCP 标准化 AI 应用与工具、上下文提供方之间的协议。它不规定应用怎样进行推理或管理上下文，因此不会自动提供长期记忆、RAG 或任务恢复。[MCP 架构](https://modelcontextprotocol.io/docs/learn/architecture)

Agents SDK 可以连接已有 MCP Server。应用进程可通过 Streamable HTTP 或 stdio 等方式调用；若使用由 OpenAI Responses API 直接调用的 Hosted MCP，服务器需能由该服务访问。[Agents SDK MCP](https://openai.github.io/openai-agents-python/mcp/)

### 对本产品的建议

首版把论文检索、读取原文块、查询实验记录等能力实现为普通应用服务，再用 SDK function tools 暴露给 Agent。Dify 的 HTTP 检索接口可以直接由这些工具调用。

以下情况再考虑新增 MCP 适配层：

- 同一组论文工具需要供本产品、IDE Agent 或其他 MCP 客户端共同使用。
- 工具由独立团队维护，已有标准 MCP 服务可直接连接。
- 需要把工具发布为独立可发现的接入能力。

主 Agent 调用专家 Agent 的 `as_tool()` 与对外的 MCP 接口分开设计。未来需要 MCP 时复用底层应用服务，避免复制检索和证据核对逻辑。连接已有 MCP 也不意味着必须自建 Server。

## 集成前仍需验证

- 用户是否已有 Dify、具体部署版本、知识库类型、实际 Service API base URL 和可用检索参数。
- 选取包含双栏文字和实验表格的论文，确认实际入库后的文本、分块与原文定位关系；验证索引更新后映射行为。
- 在同一组带人工证据标注的论文与问题上对比检索命中率、引用定位、延迟和成本，才决定 Dify 或自建检索后端。
- 本文没有连接实例或创建外部资源，接口能力依据官方文档核对，不代表集成测试已通过。
