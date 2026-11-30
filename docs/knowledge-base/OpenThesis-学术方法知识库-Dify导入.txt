# OpenThesis 学术方法知识库

本文件为合并试用版；正式更新建议按 units 中的文件逐项导入。
正文是原创学术方法建议，不能代替目标论文的原文证据。核验范围为一手题录/摘要/作者资料，尚未经人工学术审核。

# 识别论文核心论点与贡献

knowledge_id: core-contribution
content_sha256: d70df569acaee707d485689a378633bc7b58c4ee6cf469d3497313c9e145be22
review_status: source_checked_ai_not_human
tags: 贡献, 核心论点, 一句话, 研究问题, novelty, contribution

用途：学术方法参考，不能作为目标论文的原文证据。

适用：首次接触论文，需要快速知道作者究竟提出和证明了什么。
步骤：先记录研究对象、现有问题与本文新增内容，再读取方法、主要结果和局限。用“针对什么问题，提出什么方法，在什么条件下得到什么发现”组织贡献。把方法创新、数据资源和经验观察分别列出，避免把作者的宣传词直接当成结论。
证据要求：每项贡献都关联已读取的原文；性能贡献还需实验表、指标和比较条件。摘要可用于候选筛选，摘要未提供的细节保持未知。
输出：一句话贡献、研究问题、关键结果、支持位置和限制。若只能读到摘要，明确写成摘要层面的作者陈述。
边界：短摘要帮助定位重点，不证明研究可靠性或跨领域有效性。本单元是依据来源任务设计的工程阅读方法，不能作为目标论文结果的证据。

## 一手参考

- [TLDR: Extreme Summarization of Scientific Documents](https://aclanthology.org/2020.findings-emnlp.428/)
- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)


---OPENTHESIS-UNIT---

# 按结构阅读论文与附录

knowledge_id: paper-reading
content_sha256: 95dda81feae3242aa9070daf34216a3b82d40b444d0fbe039bccd50dc9ab6dc7
review_status: source_checked_ai_not_human
tags: 论文结构, 速读, 精读, 附录, section, introduction

用途：学术方法参考，不能作为目标论文的原文证据。

适用：需要在有限阅读预算内覆盖论文的必要部分。
步骤：浏览标题、摘要和章节目录，定位研究问题；读取方法和假设；围绕关键结果检查表格、实验设置与附录；最后核对局限和相关工作。对每个用户子问题记录已读章节和未读部分，按问题选择下一段，而不是连续把整篇全文塞入对话。
证据要求：保存论文版本、PDF文件哈希、PDF页序号、章节和原文片段。印刷页码与PDF页序号可能不同，无法确认时分别标记。
输出：问题到章节的导航表、已读证据和缺口；图表引用应能回到原页。附录中的重要设置要与正文结果一并读取。
边界：解析器产生的章节与图表结构需要抽查。扫描件、公式或跨页表格不可靠时标记待复核，保留原PDF入口。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [S2ORC: The Semantic Scholar Open Research Corpus](https://aclanthology.org/2020.acl-main.447/)


---OPENTHESIS-UNIT---

# 把复合结论拆成可核查主张

knowledge_id: atomic-claims
content_sha256: 9eebac47e51a476464a2ecd2ed636ddd1105da3a14ff81591b6b4782f327ac50
review_status: source_checked_ai_not_human
tags: 原子主张, 复合结论, 拆解, claim, decomposition, atomic

用途：学术方法参考，不能作为目标论文的原文证据。

适用：一句话包含多项结果、机制解释或推广结论，无法确定同一证据是否都支持。
步骤：将“性能提升、成本下降并适用于所有领域”拆成独立主张；每条说明研究对象、干预或方法、结果与范围。区分作者实验报告、作者推测、系统跨文综合和用户假设，分别登记。
证据要求：每个原子主张单独绑定原文。证据只提到一个数据集时，主张范围也限于该设置；观察到关联不能自动改写为因果。机制说明需要作者明确分析或对应实验。
输出：主张列表、陈述类型、支持证据、适用条件和未证实部分。对同一片段支持的重复主张去重。
边界：分解与引用字符串校验不能代替语义审核。模型提出的主张关系先记为待核查，不能凭结构正确就标成人工确认。

## 一手参考

- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)
- [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)


---OPENTHESIS-UNIT---

# 判断支持、反驳与证据不足

knowledge_id: evidence-relations
content_sha256: 11ca45fd7c4cb3ad05d0a7298373ce09aa81ca0f0918d7d4e0b0ae39ec399f51
review_status: source_checked_ai_not_human
tags: 证据, 支持, 反驳, 蕴含, 不足, entailment

用途：学术方法参考，不能作为目标论文的原文证据。

适用：找到相关片段后，判断它与目标主张的实际关系。
步骤：先固定原子主张，再检查证据中的对象、条件、数值方向与范围是否一致。证据在对应条件下推出该主张才标记支持；明确给出相反发现才标记反驳；只有同主题词、没有必要信息或条件不符，标记证据不足。
证据要求：读取前后文与必要的表格脚注，保留精确摘录与版本位置。缺少证据不是证明主张为假；未搜索到反证也不是证明主张正确。
输出：主张、关系、原文、定位、推理理由和缺失条件；说明该判断由模型提出还是已人工审核。
边界：检索相关度、被引次数和重排分数都不是支持概率。字符串确实出现在原文，只能证明引用来源关系，不能证明引文支持生成的结论。

## 一手参考

- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)
- [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)


---OPENTHESIS-UNIT---

# 组织论点到证据的完整链条

knowledge_id: argument-chain
content_sha256: 0ba1253a0789c5ef38cc51b263557535f0d5b591ddc58202f6eb4b80db236ad8
review_status: source_checked_ai_not_human
tags: 证据链, 论证, 反证, 前提, 推断, argument

用途：学术方法参考，不能作为目标论文的原文证据。

适用：用户想追踪作者从数据走向结论的路径。
步骤：从主要主张向下列出必要前提、实验观察和原文位置，标明哪些步骤是作者解释，哪些是系统综合。把限定条件放在对应边上，并单列反证、替代解释和仍缺失的连接。引用关系只表示提及来源，不能自动当成支持关系。
证据要求：跨章节组合时分别保留每段的出处；多跳推断需要每一跳都有明确依据。引用外部研究的结果时，优先读取该研究原文，暂未获得时明确为转述。
输出：主张→观察→原文的可点击关系，以及条件、推理来源和待核查节点。
边界：图画得完整不等于逻辑成立。不要用模型补写未出现的机制或中间步骤；在链条缺口处保留未知，而不是用流畅叙述掩盖。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)
- [Structural Scaffolds for Citation Intent Classification in Scientific Publications](https://arxiv.org/abs/1904.01608)


---OPENTHESIS-UNIT---

# 提取方法、数据与实验条件

knowledge_id: method-conditions
content_sha256: 242c94177d890bfaa65e88a4a93e1fba7730b69f323946a327e13ba57957ab07
review_status: source_checked_ai_not_human
tags: 方法, 条件, 假设, 实验设置, dataset, split

用途：学术方法参考，不能作为目标论文的原文证据。

适用：解释论文方法，或为结果比较、复现和训练准备结构化信息。
步骤：分别记录任务定义、输入输出、模型与版本、数据来源、训练/验证/测试划分、预处理、基线、指标方向、训练与推理条件。先提取原文明确给出的值；未给出的字段写未知，并记录需要查阅的附录或代码位置。
证据要求：每组设置绑定对应章节或表格，避免把另一实验、消融或附录配置合并到主实验。作者代码和正文冲突时同时记录版本和差异，等待核实。
输出：方法摘要及带来源的条件表；区分已提取事实、复现假设和缺失项。
边界：同一模型名称可能对应不同checkpoint、prompt或资源预算。数据集名称一致也不能证明划分、过滤或评价协议相同。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)


---OPENTHESIS-UNIT---

# 阅读实验表格、数值和单位

knowledge_id: numeric-tables
content_sha256: 96130da18720c7ec514ec184a3b1eb2180c3e65a65d58b1a7ed4cbb9beaaa917
review_status: source_checked_ai_not_human
tags: 表格, 数值, 单位, 百分点, 脚注, table

用途：学术方法参考，不能作为目标论文的原文证据。

适用：回答提升多少、哪个设置更好或结果是否稳定。
步骤：一起读取表题、行列名、单位、指标方向和脚注；确认主结果、消融和不同数据集没有错位。区分绝对差、相对变化与百分点；推导数值时展示计算依据，并把作者原始数字与系统计算分开。
证据要求：保留包含数值及其条件的完整片段和原页位置。检查多次运行、误差条、样本量与作者给出的不确定性；没有统计信息时如实说明，不能凭小差异声称显著。
输出：方法、设置、原始值、单位、比较基线、推导过程与限制。
边界：PDF抽取可能打乱列顺序，跨页表格可能缺表头。无法可靠对应时回看原PDF，标记待人工核对，不能猜测缺失数值、符号或公式。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)


---OPENTHESIS-UNIT---

# 判断跨论文实验是否可比

knowledge_id: experiment-comparison
content_sha256: c4d076df9422a3e901511fa59394e82a08d56c15bd4e8233b3755158de00d753
review_status: source_checked_ai_not_human
tags: 实验比较, 可比性, 数据集, 划分, 指标, 基线

用途：学术方法参考，不能作为目标论文的原文证据。

适用：对多篇论文的方法优劣进行比较或排名。
步骤：先对齐任务、数据集与版本、测试划分、指标定义及方向、基线、模型规模、训练数据、提示词和推理预算。为每个比较维度标记一致、不同或未知；必要时回读原文的设置与附录。
证据要求：两篇论文各自的结果与条件分别引用。相同指标名称不代表相同评价协议；不同测试集上的分数不能直接相减生成统一排名。报告资源效率也需相同硬件或清楚说明差异。
输出：条件对齐表、可以比较的结果、无法比较的原因以及需要补做的共同实验。
边界：当关键条件不同或未知时，给出分条件观察，不下总体优劣结论。作者自己的比较结论仍应核对基线是否在相同设置下评测。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)


---OPENTHESIS-UNIT---

# 识别局限、失败案例与反面证据

knowledge_id: counterevidence
content_sha256: 086f1e591f118432fd98e110d72e98726688e949847cfc8a3c51f77c06ca088c
review_status: source_checked_ai_not_human
tags: 局限, 失败案例, 反证, 消融, 外部有效性, limitations

用途：学术方法参考，不能作为目标论文的原文证据。

适用：判断主要结论的边界，以及是否存在被摘要省略的失败情况。
步骤：读取limitations、消融、鲁棒性实验、分组结果和附录；检查哪些场景性能下降，哪些方法组件没有贡献，作者是否讨论替代解释。区分作者明确承认的限制和系统根据已读证据提出的疑问。
证据要求：反驳或限制需要对应原文；“本文未讨论”与“现实中不存在”分别表达。消融变化能说明特定设置中的组件作用，不能自动证明一般机制。
输出：限制、证据位置、受影响主张、可推广范围和下一步验证问题。
边界：仅观察到平均性能可能掩盖少数群体失败。若未读到足够的分组信息，说明覆盖缺口，不编造负例或把没有报告的结果解释为负结果。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)


---OPENTHESIS-UNIT---

# 保留引用、原文位置与版本

knowledge_id: citation-provenance
content_sha256: c205351c7fab805cf2e1c8109b918c426307eaadc47bfb1ce5d867ec31733479
review_status: source_checked_ai_not_human
tags: 引用, 页码, 摘录, 哈希, DOI, 版本

用途：学术方法参考，不能作为目标论文的原文证据。

适用：把报告中的每个事实连接到可重现的原文。
步骤：记录canonical论文标识、具体版本、原PDF哈希、PDF页序号、章节和精确摘录。多条引文分别绑定各自主张，网页来源明确标为网页，不伪装成论文页。引用另一篇论文时记录引用用途：背景、方法采用或结果比较。
证据要求：摘录必须存在于冻结原文；清洗或排版导致文本变化时保留映射。相同句子重复出现且位置不确定时，不猜测唯一页码。
输出：主张到证据的映射、原文引用、位置和版本，以及单列的语义审核状态。
边界：引用完整性、定位正确性、引文是否支持结论、结论是否真实是不同问题。通过哈希和字符串检查不能自动标成“学术结论已验证”。

## 一手参考

- [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)
- [S2ORC: The Semantic Scholar Open Research Corpus](https://aclanthology.org/2020.acl-main.447/)


---OPENTHESIS-UNIT---

# 进行有证据的学术问答与拒答

knowledge_id: grounded-qa
content_sha256: c2311fc43979cd9bdf9d7eb495b9371e582ec38cd607536b1e782c3adf19f63c
review_status: source_checked_ai_not_human
tags: 问答, 无答案, 拒答, 证据不足, unanswerable, grounded

用途：学术方法参考，不能作为目标论文的原文证据。

适用：用户问方法细节、关键发现或论文没有回答的问题。
步骤：将问题拆成可回答子项，定位相关章节，读取满足问题所需的完整证据。能够回答的部分分别给出结论和出处；只有部分信息时明确部分回答；论文未提供必要信息时说明缺口及可补查位置。
证据要求：作者报告与系统推断分开，保留必要条件。对错误前提先指出与原文的冲突，再回答合理部分；不要为了给出完整答案而补写未报告的数据或实验。
输出：直接回答、支持片段、适用条件、未回答部分。拒答应具体说明缺少什么资料，而不是笼统声称自己无法处理。
边界：相关片段存在不代表问题可回答。方法手册能够指导回答流程，但不能代替目标论文原文；正式测试的标准答案不进入检索库。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)


---OPENTHESIS-UNIT---

# 中英文术语、缩写与查询扩展

knowledge_id: bilingual-retrieval
content_sha256: 22e3f20a6da0b6f386e140a9e3f41c96060e5eac8ccff3733264fb80dbb92473
review_status: source_checked_ai_not_human
tags: 中英文, 跨语言, 检索, 缩写, 术语, DOI

用途：学术方法参考，不能作为目标论文的原文证据。

适用：中文问题检索英文论文，或术语存在缩写和多种写法。
步骤：保留原问题，将关键概念、英文全称、缩写、模型名和必要约束分别列出。用中英文短查询获取候选，核对标题和摘要，再按子问题进入全文。对DOI、论文ID和模型标识优先保留精确字符。
证据要求：扩展词只用于寻找资料，不构成论文事实。缩写有歧义时根据作者定义和上下文消歧；不能把另一领域的同名概念直接合并。涉及用户私密内容的查询遵守实际外发授权。
输出：原问题、采用的术语/别名、候选来源和仍未命中的概念。
边界：字符检索是轻量基线，多语言语义模型也需要实际验证。分别测同义问法、中英互查和数值检索；不能用一个关键词命中宣称解决了跨语言召回。

## 一手参考

- [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401)
- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)


---OPENTHESIS-UNIT---

# 跨论文综合与忠实摘要

knowledge_id: scientific-synthesis
content_sha256: f98e067d4d1537c4fd67728f1d9bca4a15067717e50226a617d90bfe48f7936c
review_status: source_checked_ai_not_human
tags: 综述, 综合, 摘要, 冲突, 观点, synthesis

用途：学术方法参考，不能作为目标论文的原文证据。

适用：将多篇论文组织成围绕研究问题的简洁回答。
步骤：先按问题、方法、条件和发现建立对照，再合并重复且可对应的结论。把共同发现、互相冲突的结果和未解决问题分别写出；标明每种观点来自哪些论文。摘要先选择已核查主张，再压缩表达，不增加新的事实或扩大范围。
证据要求：综合判断需要覆盖参与该判断的各方原文。引用用途与支持关系分别检查；多数论文提及一个观点不自动等于已经证实。
输出：一句话要点、若干带证据主张、条件与分歧、覆盖缺口和后续问题。
边界：单篇论文或仅摘要的材料不足以代表整个领域。保持作者观察、系统综合与假设的标记，不用确定性语气掩盖有限覆盖。

## 一手参考

- [TLDR: Extreme Summarization of Scientific Documents](https://aclanthology.org/2020.findings-emnlp.428/)
- [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)
- [Structural Scaffolds for Citation Intent Classification in Scientific Publications](https://arxiv.org/abs/1904.01608)


---OPENTHESIS-UNIT---

# 在资料不足与预算约束下结束研究

knowledge_id: research-stopping
content_sha256: 819f3442181c0ca63f0a5ff6cbb55234813ca4dc779073a794a63c5c51662bbf
review_status: source_checked_ai_not_human
tags: 停止条件, 补检索, 预算, 覆盖, 缺口, stopping

用途：学术方法参考，不能作为目标论文的原文证据。

适用：决定继续查证、换检索方向或结束本轮报告。
步骤：记录主要子问题和已有支持，寻找缺失证据或相互冲突的条件；还有预算且新查询可能补足关键缺口时继续。连续查询只得到重复资料时调整关键词或明确当前覆盖上限。预算耗尽时保存已有结果和未解决问题。
证据要求：不能以检索次数或引用数量作为充分性证明；也不能因为已生成流畅答案就停止核查。优先阅读用户指定论文和对核心结论必要的片段。
输出：已覆盖问题、关键未覆盖项、结束原因以及可继续的具体检索方向。
边界：在提示词中加入反思流程不等于复现Self-RAG的训练机制。停止与覆盖判断属于待评测的系统行为；资料不足时保留有限覆盖，不虚构完整研究结论。

## 一手参考

- [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401)
- [Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection](https://arxiv.org/abs/2310.11511)


---OPENTHESIS-UNIT---

# 为学术任务构造监督微调样本

knowledge_id: academic-sft
content_sha256: dd6c124df11f41cc6b1a1c2e561ed3af23b66477a28e770d1b2b6c0b4f955076
review_status: source_checked_ai_not_human
tags: 学术, 微调, SFT, 指令, 数据, 候选

用途：学术方法参考，不能作为目标论文的原文证据。

适用：将真实论文研究过程转为可追溯的学术训练候选。
步骤：从已保存的报告和原文提取任务候选，覆盖核心论点抽取、证据定位、支持/反驳/不足分类、条件抽取、可比性判断和有证据问答。每条保留任务说明、输入、目标、原始样本ID、论文版本、证据与生成方式。自动产物保持candidate状态。
证据要求：目标答案逐项核对原文、条件与关系；人工审核需真实审核者和记录。引用存在或JSON合法不足以成为训练真值。负例与拒答也要核查其理由。
输出：中立候选记录、审核意见、修订与排除原因；训练格式在基座和chat template确定后转换。
边界：知识库检索不会改变模型权重。SFT候选不是已经完成训练；正式评测答案隔离，不能自动把用户资料或未审核报告加入训练集。

## 一手参考

- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)
- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)


---OPENTHESIS-UNIT---

# 训练数据的来源、权利与论文族划分

knowledge_id: dataset-governance
content_sha256: aa43b6b772b08f2b6b5023bb71e098a253463b167131a9c317a4114a0980c97a
review_status: source_checked_ai_not_human
tags: 数据治理, 许可, 权利, 训练, 再分发, 泄漏

用途：学术方法参考，不能作为目标论文的原文证据。

适用：准备可审核、可删除、避免测试泄漏的数据版本。
步骤：按canonical DOI/arXiv标识和版本族分组，跨来源检查同论文的摘要、段落、问答、翻译和生成样本。按论文族划分训练、开发和测试，并保留原始任务split。冻结数据文件、哈希、来源版本、许可声明和审核记录。
证据要求：代码、标注、摘要、全文与模型权重可能有不同许可；公开可访问不能自动视为训练或再分发许可。分别记录训练用途与再分发状态，未知则保持unknown，避免用当前主分支声明覆盖旧数据包。
输出：来源清单、分组映射、审核/权利状态、撤回与版本记录。用户资料的候选快照仍应跟随同意范围和删除要求。
边界：样本量不是质量保证，自动去重也可能漏掉同论文变体。正式评测标签不进入检索或训练，开卷评测只开放其允许的论文原文。

## 一手参考

- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)
- [S2ORC: The Semantic Scholar Open Research Corpus](https://aclanthology.org/2020.acl-main.447/)
- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)


---OPENTHESIS-UNIT---

# 分别评测检索、引用、语义与用户效率

knowledge_id: evaluation-protocol
content_sha256: dcca2c7e86a156eee303179965c90e8ea672d4f78f144daf80b9136fe3cf946d
review_status: source_checked_ai_not_human
tags: 评测, 指标, Recall, MRR, 准确率, 引用完整性

用途：学术方法参考，不能作为目标论文的原文证据。

适用：判断知识库或模型变化是否真正改善学术任务。
步骤：冻结代表性论文、问题、参考证据、无答案和条件不可比样例；记录真实标注来源。检索层测召回与排序；引用层测定位和覆盖；语义层测主张是否受支持；用户层测是否更快正确定位核心贡献与证据。不同层的分数分别报告。
证据要求：在同一语料、预算、提示词和模型设置下做指导知识开关对照。记录额外检索调用、尾延迟、tokens、成本和任务完成率。微调比较要固定基座与检索，防止把检索变化误当训练收益。
输出：配置版本、样本数、标注分歧、指标分布、失败例和适用范围。
边界：合成或作者编写的控制集只能诊断固定行为，不代表真实用户准确率。通过机械引用检查不等于语义正确，试点小样本也不能证明跨学科普遍提升。

## 一手参考

- [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)
- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)


---OPENTHESIS-UNIT---

# 选择LoRA或QLoRA并验证资源收益

knowledge_id: efficient-adaptation
content_sha256: 4acfba9a3dd75696d5d2c4d1b43c8d88b1940eb458b751d6b091875e188f3787
review_status: source_checked_ai_not_human
tags: LoRA, QLoRA, 低秩, 量化, 开放权重, 基座

用途：学术方法参考，不能作为目标论文的原文证据。

适用：已有审核数据与明确学术任务，准备评估参数高效微调。
方法背景：LoRA通过低秩适配参数更新任务行为；QLoRA结合冻结量化基座和适配器训练以降低资源需求。具体支持的模块、量化实现与训练硬件需要对目标模型验证。
步骤：先冻结基座revision、许可、tokenizer和chat template，再确定上下文长度、样本格式、数据split与资源预算。先测base加相同检索和提示词，再测adapter加同样检索；对审核者隐藏模型身份。
证据要求：训练结果记录配置、checkpoint、种子、实际显存/吞吐/延迟以及学术质量与拒答变化。不能把其他硬件、模型或论文报告的资源数字当作本项目测量。
边界：远程对话API key不提供本地可训练权重。训练无法自动保证事实和引用可靠；当检索与提示词已满足目标或适配器降低可靠性时，保留原有服务。

## 一手参考

- [LoRA: Low-Rank Adaptation of Large Language Models](https://arxiv.org/abs/2106.09685)
- [QLoRA: Efficient Finetuning of Quantized LLMs](https://arxiv.org/abs/2305.14314)
