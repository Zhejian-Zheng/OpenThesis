# 学术知识库设计：外部评审核实与取舍

日期：2026-11-29。输入：用户提供的 DeepSeek 评审附件。附件作为待核实意见，不作为实施指令或事实来源。本文修订设计，不修改产品代码；不代表用户已批准 v2 具体架构。

## 结论与本次变更

原设计偏重治理和检索工程，未把论文阅读体验与训练候选的来源闭合。v2 将顺序改为论文阅读卡/用户基线 → 方法知识的增量对照 → 研究产物到训练候选。保留来源校验、层间隔离、版本和审核门禁。

设计文件：[academic-knowledge-design v2](../superpowers/specs/2026-11-29-academic-knowledge-design.md)。下列“采纳”表示写入设计，不表示功能已经实现。

## 逐项核实

| 意见 | 一手核对 | 取舍与落实 |
| --- | --- | --- |
| 需要 PaperBrief / ArgumentMap 与用户指标 | [Report/Claim](../../src/openthesis/domain.py) 仅有 statement、引用与局限，尚无论文卡/关系结构。 | 采纳。增加可选版本扩展，不新增图数据库；阅读卡事实引用同一报告 claim，关系与条件需原文定位。P1 先测阅读卡效果。 |
| UI 未显示 kind、coverage，提示可能被误读 | [app.js](../../src/openthesis/web/app.js) renderDetail 确实直接渲染摘要/主张/摘录与“引用结构已检查”。 | 采纳。设计要求展示作者结果/综合/假设、coverage 与分离的原文/语义状态。 |
| summary 未被机械校验 | [verify_report](../../src/openthesis/domain.py) 不检查 summary，engine 目前只用自然语言约束它。 | 采纳。新摘要由服务端按选定 claim 确定性组合，历史摘要标明旧版状态；这只消除新增未绑定事实，不证明 claims 的语义。 |
| 11 项来源不是用户领域论文库 | 来源报告确实以 QASPER/SciFact/ALCE/LoRA 等方法与基准为主；[KnowledgeService](../../src/openthesis/knowledge.py) 的论文映射按 task 隔离。 | 采纳。11 项归 L1；L2 明确为任务论文。本期先在 CS/ML 路径验收，共享领域库另做设计，不再含糊承诺跨任务持久化。 |
| 工具/产品资料与学术方法混检 | v1 的 L1 内容包含工具能力与产品边界；运行规则由 [engine](../../src/openthesis/research/engine.py) 与服务端执行。 | 采纳。单列 L0，按故障与工具问题定向访问，不参与学术方法召回。 |
| 微调缺候选来源与学习闭环 | 完成的 report 和 evidence 已由 [Repository.finish](../../src/openthesis/storage.py) 持久化，可作为候选入口；没有自动真值保证。 | 采纳。加候选抽取、硬校验、真实审核、冻结导出与对照实验；自包含证据快照，并与删除授权一致。 |
| 500 条、双审、六任务 | 这是评审给出的试点建议，不是源码或文献证明的最低有效样本量。 | 部分采纳。设计设 60 候选试点，覆盖六任务；500 仅为可选收集预算。正式 held-out 双审/仲裁，质量门槛在实验前冻结。 |
| 当前模型为 gpt-4.1-mini | [config.py](../../src/openthesis/config.py) 是默认值；本次仅输出非秘密 Settings 字段，实际 model=deepseek-flash、mode=live、knowledge_backend=local、Dify 未配置。 | 更正。区分实际推理模型、未来训练基座与服务端。未选择开放权重/硬件前不声称可运行 LoRA。 |
| 单文件/自动分段与唯一映射有冲突 | 当前 [create_document](../../src/openthesis/knowledge.py) 的 automatic 和 query-only 与评审一致；截图只显示单次上传限制。官方支持文档创建和分段配置。 | 采纳。正式 per-unit 文档与对账；合并文件仅预览/试用；冻结实际清洗、embedding 与检索配置。 |
| metadata 优先、文本兜底即可 | metadata 由服务方返回，声明的 hash 不是对命中文本的实际哈希验证，也不能证明内容没有变。 | 调整。metadata/document ID 只缩小本地候选；仍核对本地冻结文本与内容版本，再返回本地内容。远端改变可能影响召回、可用性和排序。 |
| 确定性名称可以解决重复创建 | [DifyClient.create_document](../../src/openthesis/knowledge.py) 把超时等结果标 uncertain；名称本身没有已验证的全局唯一或幂等语义。 | 部分采纳。分页对账、tombstone、活动版本过滤；零/多匹配仍 uncertain，不以查不到就再次创建，也不自动删除重复远端资源。 |
| 小库先做轻量本地基线 | 当前 search_local 是英文词/字符串基线，中文与跨语言不足；自研向量平台与轻量索引不是同一成本。 | 采纳。词/别名/中文 bigram 起步，在相同问题与配置上测 Dify 增量；不提前承诺双后端的收益。 |
| 论文上云要有控制 | dify 启用后 [ingest](../../src/openthesis/knowledge.py) 确实发送论文文本；当前没有逐任务 opt-in。 | 采纳到设计，尚未实现。默认本地论文检索；同意范围同时覆盖全文与 query。用户云账户保留/训练条款尚未核实。 |
| local-only / tracing 关闭可视为零外发 | [engine](../../src/openthesis/research/engine.py) 仍调用远程 AsyncOpenAI，模型会接收原文片段；学术检索和网页工具也可能联网。 | 不采纳该推论。分别记录模型、Dify、学术源、解析和日志流向；真正离线需要本地模型与网络控制，本期不宣称已有。 |
| 指导知识需要预算与可观测性 | 当前 consume_tool 计全局预算，默认工具额度有限；新调用会竞争精读预算。 | 采纳。计全局且 cap 3；缓存、5 秒单次/10 秒累计试点超时和任务级回退；指标记录不包含原文/完整 query。 |
| wheel、原子构建、零样本退出码、live preflight | [pyproject.toml](../../pyproject.toml) 使用 hatchling，现有 [doctor](../../src/openthesis/validation.py) 不做网络；新文件尚未打包。 | 采纳为实现验收：wheel 资源加载、临时构建/不可变版本/活动指针、退出码 3、显式可选无私密信息的 preflight。默认 doctor 仍离线。 |

## 官方接口复核

- Classic 创建支持 process_rule 与 retrieval_model；创建成功后仍需批次状态确认：[Create Document by Text](https://docs.dify.ai/en/api-reference/documents/create-document-by-text)。本次只核对公开契约，未用用户 Cloud 测试。
- 检索支持 retrieval_model，query 长度最多 250；economy 忽略 search_method：[Retrieve Chunks](https://docs.dify.ai/en/api-reference/knowledge-bases/retrieve-chunks-from-a-knowledge-base-test-retrieval)。具体子字段、metadata 和 rerank 可用性仍需目标实例验证。
- General 与 Parent-child 的返回范围不同；分隔符会移除，长度上限按字符描述：[Chunk Settings](https://docs.dify.ai/en/cloud/use-dify/knowledge/create-knowledge/chunking-and-cleaning-text.md)。因此不能只检查合并 Markdown 的标题，就假定每个远端块都能映射。

## 本期决策与尚待验证

本期目标仍是学术论文理解与训练数据准备，先用现有 arXiv/上传能力在 CS/ML 上试点；不扩成所有学科的共享论文平台。先保留用户现有远程推理模型，真实训练是否开展由数据、基座、算力与对照结果决定。本期未替用户决定未发表稿件上云或训练使用权。

尚未执行：PaperBrief/ArgumentMap 实现、UI 改动、内容构建、Dify 上传与分段映射、候选抽取/审核、真实模型与用户实验、GPU 微调。需要实际运行或人工完成的事项均不计为已验收。

本次验证限定为源码/官方契约核对和文档检查；产品代码没有变更，因此没有重新运行既有测试来冒充新能力验收。
