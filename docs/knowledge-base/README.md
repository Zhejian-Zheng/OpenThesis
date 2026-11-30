# OpenThesis 学术知识库

本目录交付已经构建的知识文件；当前 Agent 可通过 `search_guidance` 检索本地知识。首批包含 **18 个学术方法单元、11 项一手方法/基准来源**。正文是原创工程方法说明，来源核验涉及题录、摘要和作者资料，尚未经过人工学术审核；没有整篇复制论文或打包公共数据集。

## 应该往 Dify 添加什么

首批加入本目录 `releases/active.json` 指向版本中 `units/` 下的 18 个 Markdown 文件，每个文件一个文档。它们分为：

| 内容 | 文件 |
| --- | --- |
| 核心贡献、结构阅读、原子主张 | core-contribution、paper-reading、atomic-claims |
| 支持/反驳/不足、证据链、引用定位 | evidence-relations、argument-chain、citation-provenance |
| 方法条件、表格数值、实验可比性、反证 | method-conditions、numeric-tables、experiment-comparison、counterevidence |
| 有证据问答、中英检索、综合摘要、研究停止 | grounded-qa、bilingual-retrieval、scientific-synthesis、research-stopping |
| 学术微调候选、数据权利与防泄漏、评测、LoRA/QLoRA | academic-sft、dataset-governance、evaluation-protocol、efficient-adaptation |

这些是**方法知识**。用户正在分析的论文全文、附录、实验表和勘误通过现有论文链接/上传路径进入**任务论文证据库**，保留版本、原PDF哈希和原文页。通用知识不能代替论文事实；不要把方法手册文档 ID 当论文证据 ID。

同一版本还有 `OpenThesis学术知识库.md`，可单文件试用；正式维护优先逐单元导入，以便更新和撤回。Dify Cloud 单文件导入请优先使用本目录的 **[OpenThesis-学术方法知识库-Dify导入.txt](OpenThesis-学术方法知识库-Dify导入.txt)**：它与稳定 Markdown 入口逐字节相同，只更换扩展名，避免 Markdown 抽取器预先按标题拆分。`sources.json` 保存来源 URL、核验范围与许可说明，`manifest.json` 保存文件 SHA-256。方法/基准来源的 11 张题录不代表已读其全部 PDF，也不代表覆盖所有学科。

### 2026-11-30：Cloud 出现 277 / 37 段时

用户 Cloud 截图先显示 277 个逐行碎片，改用自定义分隔符后显示 37 段，其中正文与“一手参考”分开。原文件恰好有 37 个 Markdown 标题：全局说明 1 个、方法主题 18 个、来源标题 18 个。官方 [MarkdownExtractor](https://github.com/langgenius/dify/blob/main/api/core/rag/extractor/markdown_extractor.py) 会在分段前按标题生成多个 Document；分隔符无法把这些 Document 重新合并。此前仅按文件分隔符预测 Cloud 必定得到 18 段不充分，现改用 TXT 导入入口。

在同一个知识库中暂时禁用旧 `.md` 文档，添加上面的 `.txt` 文件。使用 General，Delimiter 精确填写 `---OPENTHESIS-UNIT---`，Maximum chunk length 为 `1024`，Chunk overlap 为当前云端界面接受的 `50` 字符，关闭两项额外文本清洗。先预览每个单元的正文、边界和来源是否同段，再处理索引；不要为了追求段数删除来源。新 TXT 验收后保持旧文档禁用，避免重复检索。知识库 ID 不变。

[TextExtractor](https://github.com/langgenius/dify/blob/main/api/core/rag/extractor/text_extractor.py) 将 TXT 作为完整文本抽取，再进入后续分段。已完成本地检查：TXT 与 MD 字节一致、17 个分隔符、18 个完整单元、单元最大 928 字符，18 个单元均能通过当前 Agent 的原文映射；见[检查记录](../validation/2026-11-30-dify-txt-import.json)。该记录没有模拟或验证云端全部处理流程，最终仍以 Cloud 实际预览和检索测试为准。

## 在截图中的 Dify Cloud 创建

1. 创建一个独立的 **Classic Knowledge Base**，建议名称 `OpenThesis-学术方法`。当前适配不是新 Agent Knowledge Base 的查询协议；在库的 API Access 面板核实类型与 Service API 地址。
2. 在 Import from file 中上传上述 TXT 合并版。若逐单元维护，使用 `units/` 中的内容创建各自的 `.txt` 副本再导入，避开 Markdown 标题预切分；合并文件不承诺单元级增量维护。
3. 预览 General 分段。TXT 合并版使用 `---OPENTHESIS-UNIT---`、1024 字符上限和当前 Cloud 可接受的 50 字符重叠。确认正文、适用条件、边界和来源没有被截掉；标题和 metadata 行不能当作正文已核对的证明。记录实际清洗规则、分隔符、最大长度和重叠设置。长度单位按目标界面说明确认。
4. 配置可用的 embedding 模型。需要 rerank 时再配置相应模型；DeepSeek 对话 key 不等于 embedding/rerank 已可用。先记录基线，再对固定问题比较向量、全文/混合与重排效果。
5. 等索引完成，在 Retrieval Test 用“如何识别论文核心贡献”“两篇实验条件不同能否比较”等问题检查片段。检查原始文字与本地文件一致；正文被改写或命中无法对应本地知识时，Agent 将退回本地检索。
6. 从 Service API 面板复制实际配置到本地 `.env`，密钥不要发到对话。方法库与论文库使用不同 dataset ID。

```dotenv
OPENTHESIS_GUIDANCE_BACKEND=dify
OPENTHESIS_GUIDANCE_DATASET_ID=方法知识库ID
OPENTHESIS_DIFY_BASE_URL=控制台实际Service-API地址
OPENTHESIS_DIFY_API_KEY=知识库服务端密钥
```

以上步骤不会由本地构建命令自动创建 Cloud 资源。用户截图已显示 Cloud 文档可用，但先后有 277/37 段的拆分问题；本地尚未通过 API 验证 TXT 的云端索引和 Agent 联调。公开 API 依据见 [Dify 核对报告](../research/2026-11-29-knowledge-base-dify.md)。

## 当前 Agent 如何使用

默认 `OPENTHESIS_GUIDANCE_BACKEND=local` 即可用，不需要新的 key。`search_guidance` 返回方法单元、来源、hash 与真实审核状态；返回的 `guidance:` ID 不能通过论文引用校验。模型按问题选择是否调用，并非把整包内容常驻放入上下文。

指导检索计入全局工具预算，单任务最多 3 次；同查询缓存，Dify 单次 5 秒/累计 10 秒初始预算，并发调用串行共享缓存，故障后在该任务退回本地。租约接管沿用持久化调用次数；已有指导检索时，因先前远端耗时可能不完整，恢复运行保守使用本地。用户显式重试按现有任务语义重置额度。指标记录 backend、命中数、映射拒绝、缓存与耗时，不记录查询全文和原文。

任务默认 `allow_cloud_knowledge=false`，即使配置了 Dify，也使用本地方法和论文检索。配置 Dify 后，工作台“阅读设置”中显示资料外发选项；每个新任务默认不勾选。API 可显式提交：

```json
{"topic":"分析输入论文的论点与证据","allow_cloud_knowledge":true}
```

该授权允许把当前任务相关的论文文本及检索问题发送至配置的 Dify；新旧任务缺省均为 false。它不改变远程模型接收研究片段的既有行为，因此不能称为零外发或离线模式。已有使用 Dify 的任务若需继续远端入库/检索，应在新的任务请求中明确授权。

## 可复制的构建与检查

在项目根目录执行：

```bash
uv run --locked openthesis knowledge build
uv run --locked openthesis knowledge search --query '如何核查主张和证据的支持关系'
uv run --locked openthesis knowledge evaluate --output docs/validation/2026-11-29-knowledge-controls.json
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
node --check src/openthesis/web/app.js
```

`knowledge` 子命令不需要模型、数据库或 Dify 配置，也不建立外部连接。相同知识资源构建得到相同版本；构建先发布不可变目录再原子更新 `active.json`。已存在版本文件被篡改时拒绝覆盖。输出在当前目录之外时请自行指定 `knowledge build --output ...`。

## 来源更新与检索验证

知识源是安装包内 `src/openthesis/knowledge_data/catalog.json`，修改内容、来源与核验记录后重新测试和构建。逐单元云端更新需要把旧远端文档禁用/删除并核对新文档；当前提供文件导入，不提供自动增量同步/远端对账服务。旧活动来源快照保留用于复核既有报告。metadata 的知识 ID/hash 只帮助缩小映射候选，仍需核对文本。

当前 50 个固定问题为作者编写控制：40 个正向、10 个领域外问题，规范文件为安装包内 `src/openthesis/knowledge_data/controls.json`；从空目录安装运行也可使用默认控制集，另可通过 `--suite` 指定文件。曾观察到中文通用词引起误召回，独立审查又发现英文 train/时间/预算的词义重叠，已用最少匹配词项和覆盖率过滤弱相关项，并保留中英文回归。这仍是词/字符基线，不能保证理解所有歧义；该集合用于开发诊断，**不是人工 held-out**。最终记录见 [检索控制结果](../validation/2026-11-29-knowledge-controls.json)。Recall/MRR 不测引文是否支持结论，不证明零幻觉或用户效率提升。

真实验收还需代表性论文、人工审核的问题/证据、guidance 开关对照、Dify 实际分段与召回、成本和延迟。PaperBrief、语义审核工作流、训练候选自动抽取、实际 GPU 微调与跨任务持久领域库仍是后续阶段，不能由这批知识文件推断已经实现。
