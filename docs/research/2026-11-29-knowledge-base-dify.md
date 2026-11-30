# OpenThesis 知识库：Dify Cloud 官方能力与接入边界

核对日期：2026-11-29（Asia/Shanghai）。这是公开文档与现有源码核对记录，未登录用户工作区、未读取 API key、未调用实际知识库。公开文档与 `main` 源码可能继续变化，目标工作区的 Service API 面板与实际响应是上线验收依据。

用户已确认使用 `https://cloud.dify.ai/datasets/create`，范围为“通用知识＋指定研究领域论文”；随后明确目标为快速提取论文核心论点、核查证据链，并积累学术模型微调数据。本文仅提出内容组织与验证建议，没有修改应用接口或实现新检索子系统。

## 1. 先确认知识库类型

Dify Cloud 当前同时提供 **Classic Knowledge Base** 与 **Agent Knowledge Base**。Classic 允许手工控制分段、索引和检索；Agent Knowledge Base 提供 Fast、Deep、Research 深度与不同的内容管理方式。官方说明允许大部分 Classic 库升级为 Agent 库，反向转换不支持。[官方类型比较](https://docs.dify.ai/en/cloud/use-dify/knowledge/overview)

`/datasets/create` 是控制台创建页面，不是 Service API 端点，单靠它无法确定具体知识库类型或 API 契约。截图中的文件、Notion、网站三种来源及分步处理界面与 Classic 创建流程相符；这是界面判断，仍应进入库的 **API Access / Service API** 面板核实。截图显示当前上传入口一次最多一个文件、每文件 15 MB；本次可交付一个小型 Markdown 文件，按工作区实际限额上传，无需预设套餐升级。

| 核对项 | Classic | Agent Knowledge Base |
|---|---|---|
| 官方接口入口 | `dataset_id`，以 `/datasets/...` 管理与检索 | 端点以 `/knowledge-fs/spaces/<knowledge_base_id>` 结尾 |
| 典型查询 | `POST /datasets/{dataset_id}/retrieve` | 先 admission 获取查询 token，再提交原始 request，读取 SSE |
| OpenThesis 当前适配 | 已有基础适配，尚待真实账户联调 | 未实现 |

两种库共用知识库 API key 体系，但 key 必须覆盖目标库，API 契约分别定义；共享 key 不意味着接口兼容。控制台 URL、应用 Chat API key、知识库 Service API 地址不能互换。[知识库 API 认证与范围](https://docs.dify.ai/en/api-reference/guides/knowledge-base-api)

新 Agent 知识库的查询以 `answer.done` 为成功标志；HTTP 200 后仍可能出现 `answer.error`。官方还区分生成的短文本与 `metadata.evidenceBundle` 中的检索内容。这一契约与当前 `records[].segment` 解析不同，本次沿用 Classic 时不应混接。[Agent Knowledge Base API](https://docs.dify.ai/en/api-reference/guides/knowledge-base)

## 2. 现有 OpenThesis 实际支持什么

一手代码：[`knowledge.py`](../../src/openthesis/knowledge.py)、[`config.py`](../../src/openthesis/config.py)、[`README.md`](../../README.md)。

当前 `DifyClient` 支持：

1. `POST /datasets/{id}/document/create-by-text`：以 `high_quality`、`process_rule.mode=automatic` 创建论文文本，记录返回的 document ID 与 batch。
2. `GET /datasets/{id}/documents/{batch}/indexing-status`：异步轮询索引状态。
3. `POST /datasets/{id}/retrieve`：发送 `query`，读取 `records`。

以上路径与当前 Classic 文档一致；创建是异步流程，不能以创建请求成功代替索引完成。[文本创建接口](https://docs.dify.ai/en/api-reference/documents/create-document-by-text)、[Classic 操作流程](https://docs.dify.ai/en/api-reference/guides/knowledge)

当前客户端没有暴露每次请求的混合检索、Top K、rerank 或 metadata 过滤配置；检索调用仅提交 `query`。Classic 检索接口限制 query 最多 250 个字符，返回片段包含 `segment.document_id`、`segment.content` 和分数。Economical 索引始终走关键词检索，忽略 `retrieval_model.search_method`。[检索接口](https://docs.dify.ai/en/api-reference/knowledge-bases/retrieve-chunks-from-a-knowledge-base-test-retrieval)

**通用知识直接上传到现有论文库，当前 Agent 不会自动获得这些知识。** `KnowledgeService.retrieve()` 只收集本次任务里索引完成的论文 document ID；`map_hits()` 要求命中的 document ID 能映射回本任务论文，且片段能唯一定位到已保存原文。手工上传的科研方法或产品说明不满足该映射，会被丢弃。这是当前证据边界，应保留其含义。

当前也没有已实现的跨任务全局论文库去重或全局文档版本管理。一次上传、切换 dataset ID、在 Dify 中测试命中，都不能单独证明 OpenThesis 的 Agent 已能消费该资料。

## 3. 适合当前 Agent 的知识分层（建议）

这是依据现有产品职责提出的组织方式，不是 Dify 强制架构：

| 层 | 内容 | 使用与溯源要求 |
|---|---|---|
| 运行规则 | 工具权限、预算、引用约束、取消与恢复 | 由提示词和代码明确执行；检索结果作为资料，不能改变这些规则 |
| 常驻科研知识 | 问题分解、检索策略、论文阅读、方法和实验比较、统计局限、研究诚信、综述结构 | 独立通用知识集合；返回知识文档 ID、版本、标题、来源与章节，作为方法指导 |
| 产品与工具参考 | arXiv、Docling、Firecrawl、Dify 的具体能力、失败处理与配置边界 | 以已验证源码和官方文档为准；记录核对时间，接口事实按版本更新 |
| 领域论文 | 用户选定领域的真实论文、原始 PDF、附录、勘误 | 区分元数据、摘要、原文、作者结论与本系统推断；正式论文结论仍依赖可定位原文 |
| 用户偏好 | 用户确认的研究方向、语言和报告偏好 | 继续通过现有关系记忆保存，与论文事实分别读取 |

建议为常驻资料与论文证据分别设定检索入口、返回结构和引用规则。常驻方法资料命中不能伪装成论文页码；论文证据继续走当前原文映射与哈希校验。本期按学术论文理解、论断验证和学术微调收录种子来源；用户实际上传论文的学科覆盖仍需用真实样本验证。

RAG 原始工作把参数知识与外部检索记忆结合，但不等于用一个静态文档覆盖所有领域。这里选择任务相关、可更新、带来源的内容，是本项目工程建议。[Lewis 等，RAG，2020](https://arxiv.org/abs/2005.11401)

## 4. Classic 分段与检索的官方能力

### 分段

Classic 支持 General 与 Parent-child 等模式。General 直接返回命中块；Parent-child 用较小子块匹配，再返回更完整的父块。父块可按段落组织，或用整文作为父块。当前官方界面的最大 chunk length 按**字符**说明，不能把它直接解释为 token。chunk mode 创建后不可切换，其他分段参数可调整。[官方分段说明](https://docs.dify.ai/en/cloud/use-dify/knowledge/create-knowledge/chunking-and-cleaning-text.md)

工程建议：短小、单主题方法卡先用 General；长方法文档和论文可评测 Parent-child。不要先合成一篇无层次的长文本。让每节能独立说明定义、适用条件、步骤、失败条件与来源；保留表格标题、单位、公式上下文和代码标识。分隔符使用正文中不会自然出现的边界，并在导入预览检查实际块数与内容。

### 索引、embedding 与 rerank

High Quality 使用 embedding 建立向量索引，可选向量、全文、混合检索；Hybrid 可以使用语义与关键词权重，也可使用 rerank 模型。rerank 模型需先在 Model Provider 中配置。High Quality 创建后不能回退为 Economical。[官方索引与检索说明](https://docs.dify.ai/en/cloud/use-dify/knowledge/create-knowledge/setting-indexing-methods.md)

项目应分别核实生成、embedding、rerank 模型的可用性；拥有 DeepSeek 生成 API key，不能作为 embedding 或 rerank 已配置的验收依据。当前 Classic 指南提供 `Get Available Models`，`model_type=text-embedding` 与 `rerank` 用于查询对应模型。[Classic 模型查询说明](https://docs.dify.ai/en/api-reference/guides/knowledge#look-up-available-models)

工程建议：同一索引的文档与查询使用相同 embedding 模型和维度；变更模型时重建并回归索引，不混用旧向量。用中英双语问题、术语缩写、DOI、模型名和数值查询分别评测；先比较纯关键词、向量和混合基线，再决定是否增加 rerank。Top K、权重和阈值均须基于固定评测调参，不能直接认定文档默认值最优。

### Metadata 过滤

Classic 支持自定义 document metadata 与检索过滤；公开 `main` 的 `RetrievalModel` 将 `metadata_filtering_conditions` 放在 `retrieval_model` 内，支持服务器端按文档 metadata 约束候选。[官方模型源码](https://github.com/langgenius/dify/blob/main/api/services/knowledge/entities/knowledge_entities.py)、[Metadata 操作入口](https://docs.dify.ai/en/api-reference/guides/knowledge#manage-metadata-fields)

建议稳定记录 `knowledge_kind`、`source_id`、`source_url`、`source_version`、`content_sha256`、`language`、`topic`、`published_at`、`verified_at`、`status`。Dify 自定义字段类型须映射到目标版本支持的 string、number、time；先实际验证过滤字段与操作符。metadata 过滤不能替代应用授权，特别是跨用户、跨租户库。

## 5. 可复现的验收步骤

### 仓库现有适配器回归

在仓库根目录执行：

```bash
uv run --locked pytest tests/test_knowledge.py tests/test_config.py -q
```

这仅验证本地契约与映射，不证明已连接真实 Dify。本文没有运行该命令；最终实施需记录实际输出。

### 目标 Cloud 工作区核验

1. 在库内 Service API 面板确认 Classic、实际 API base URL、dataset ID、key scope；记录库名与类型，不在报告中记录 key。
2. 配置实际 embedding。若选择模型 rerank，再配置实际 rerank；记录 provider/model 名称和分段设置。
3. 导入一份来源已登记的测试 Markdown，轮询到 `completed`；人工检查片段是否保留标题、条件、单位与来源。
4. 通过 Classic `/retrieve` 与控制台 Retrieval Test 执行相同 query，核对命中文档 ID、片段、分数与数量。测试正确片段、同义问法、中英互查、无答案问法、过期版本和冲突来源。
5. 在 OpenThesis 发起真实任务，分别证明通用知识入口可消费方法资料、论文入口可定位 PDF 原文；任一入口未实现就记录未完成，不能只用 Dify 命中截图宣称端到端完成。

### 检索与回答质量

冻结问题、预期文档/章节、允许答案、禁止推断和无答案样本；开发集用于调参，保留独立验证集。统计 Recall@K、排序指标、无答案误召回、证据支持率、引用正确率、延迟与调用成本。样本应覆盖当前任务类型，而不只覆盖容易命中的关键词。BEIR 的跨任务与跨领域评测表明检索方法的表现依赖任务，不能用单一查询或单一模型排名替代本产品评测。[Thakur 等，BEIR，2021](https://arxiv.org/abs/2104.08663)

发布时同时保留来源清单、知识文件版本与哈希、分段/模型配置、固定评测集、实际结果、变更记录和回退版本。内容更新后重复同一组检查；外部接口说明记录核对时间与目标部署版本。

## 6. 尚未确认的事项

- 用户工作区内实际创建的库类型、所选 embedding/rerank、权限与套餐限额。
- 用户实际论文的学科分布、收录时间范围与代表性验收样本；已确认的本期主题为学术论文理解、证据链与学术微调。
- Cloud 实例对公开 `main` 的 metadata 和模型参数支持是否完全一致。
- 通用知识被当前 Agent 消费的独立入口与引用结构，仍需按主设计实现或明确暂未接入。
- 真实模型的检索质量、拒答与实验可比性，必须另做实际评测。

这些是验收待办，不是已完成的工业级运行能力。
