# 学术论文理解、证据链与微调：一手来源核对

日期：2026-11-29。目标：帮助用户快速把握论文核心论点、核查证据链，并为学术任务微调积累可追溯数据。

状态：研究发现与候选来源目录。本次核对论文题录、摘要、作者仓库及官方数据集卡；没有逐页复核全部 PDF，没有下载或复制完整数据集，没有训练或评测模型，也没有产生经过人工审核的训练样本。以下中文说明为原创方法摘要，不能替代论文原文证据。

## 对 OpenThesis 的建议

把三类资产分别管理：通用知识库保存论文阅读方法、任务定义和工具资料；论文证据库保存原始版本、页面与精确摘录；训练和评测集保存任务输入、目标输出、证据关系及审核记录。这是本项目的设计建议，不是以下论文共同给出的现成产品架构。

首批优先覆盖“一句话贡献—研究问题—方法—关键结果—证据—适用条件—局限”这条阅读路径。SciTLDR 支持极短摘要任务设计，QASPER 支持全文问答与证据定位，SciFact 支持主张核查，ALCE 支持引用质量评估，SciRIFF 支持学术指令任务组织。后续再按用户真实论文补充跨学科、中文、表格、公式及统计推断样本。[SciTLDR 论文](https://aclanthology.org/2020.findings-emnlp.428/)、[QASPER 论文](https://arxiv.org/abs/2105.03011)、[SciFact 论文](https://aclanthology.org/2020.emnlp-main.609/)、[ALCE 论文](https://arxiv.org/abs/2305.14627)、[SciRIFF 论文](https://arxiv.org/abs/2406.07835)

## 核实的来源目录

年份采用首次论文发表或预印本年份；与当前修订版分开记录。作者列为第一作者及等人，完整作者表以所链接原始记录为准。

| 来源 ID | 论文、作者及年份 | 可借鉴的任务或方法 | 在本项目中的使用边界 |
| --- | --- | --- | --- |
| `qasper` | [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)，Pradeep Dasigi 等，2021 | 根据论文全文回答研究问题，并给出支持答案的证据 | 原始任务聚焦 NLP 论文；摘要只用于提出问题，完整回答需定位全文。数据中的证据文本不能自动变成当前 PDF 的页码。 |
| `scifact` | [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)，David Wadden 等，2020；DOI `10.18653/v1/2020.emnlp-main.609` | 对科学主张检索摘要，判断支持或反驳，并标注理由句 | 是摘要层面的科学主张核查任务；不能据此声称模型已能验证完整论文的方法有效性或因果结论。 |
| `scicite` | [Structural Scaffolds for Citation Intent Classification in Scientific Publications](https://arxiv.org/abs/1904.01608)，Arman Cohan 等，2019；DOI `10.18653/v1/N19-1361` | 根据上下文区分引用用于背景、方法还是结果讨论 | 引用用途分类不等同于证据蕴含判断；“引用过”不能直接标成“证明了”。[官方数据卡](https://huggingface.co/datasets/allenai/scicite) |
| `alce` | [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)，Tianyu Gao、Howard Yen、Jiatong Yu、Danqi Chen，2023 | 将答案正确性和引用质量分开评价，检查生成内容与所引资料的关系 | 原始基准覆盖 ASQA、QAMPARI、ELI5；借鉴评测维度，不把原基准分数当作学术论文分析能力。[作者仓库](https://github.com/princeton-nlp/ALCE) |
| `sciriff` | [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)，David Wadden 等，2024 预印本；当前页面为 2025 年 v4，注明 EMNLP 2025 | 将信息抽取、摘要、问答、主张核查、分类组织成带详细指令和结构化输出的学术任务 | 是从多个已有数据集整理而来的任务集合；需要保留原任务、原样本和 split，不能把所有配置混成一个可任意训练的文件。[官方数据卡](https://huggingface.co/datasets/allenai/SciRIFF) |
| `s2orc` | [S2ORC: The Semantic Scholar Open Research Corpus](https://aclanthology.org/2020.acl-main.447/)，Kyle Lo 等，2020；DOI `10.18653/v1/2020.acl-main.447` | 学术全文结构、文献引用以及图表提及与对象的关联 | 自动解析的章节和引用关系是候选结构，不是人工验证的主张—证据标签。当前 API 版和最初发布版有实现及许可差别。[作者仓库](https://github.com/allenai/s2orc) |
| `lora` | [LoRA: Low-Rank Adaptation of Large Language Models](https://arxiv.org/abs/2106.09685)，Edward J. Hu 等，2021 预印本 | 冻结原权重，训练低秩适配参数，作为学术任务微调的候选技术 | 只提供参数高效适配方法；不会自动保证学术事实正确、引用可靠或训练数据质量。[官方实现](https://github.com/microsoft/LoRA) |
| `qlora` | [QLoRA: Efficient Finetuning of Quantized LLMs](https://arxiv.org/abs/2305.14314)，Tim Dettmers、Artidoro Pagnoni、Ari Holtzman、Luke Zettlemoyer，2023 | 对冻结的量化基础模型训练 LoRA 适配器，降低微调资源需求 | 能否训练取决于具体基础模型、序列长度、批大小和硬件；本次没有做显存或训练吞吐测量。[官方实现](https://github.com/artidoro/qlora) |
| `rag` | [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401)，Patrick Lewis 等，2020；核对页面为 v4 | 将可检索的外部资料与生成模型结合，区分参数知识与外部知识 | 原论文研究的是特定 RAG 训练架构；本项目调用外部知识库属于工程上的检索增强应用，不能据此声称复现了原论文训练方法。 |
| `self_rag` | [Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection](https://arxiv.org/abs/2310.11511)，Akari Asai 等，2023 预印本 | 借鉴按需检索以及对资料相关性、生成内容和支持关系进行反思的任务设计 | 原方法包含训练得到的 reflection tokens；给现有提示词加入“自我检查”不等于实现或复现 Self-RAG。 |
| `scitldr` | [TLDR: Extreme Summarization of Scientific Documents](https://aclanthology.org/2020.findings-emnlp.428/)，Isabel Cachola、Kyle Lo、Arman Cohan、Daniel Weld，2020；DOI `10.18653/v1/2020.findings-emnlp.428` | 将论文压缩为突出核心内容的极短摘要，利用作者和专家摘要作为参考 | 极短摘要只承担快速定位贡献的任务；细化证据、实验条件和局限要另行读取原文。[官方数据卡](https://huggingface.co/datasets/allenai/scitldr) |

## 许可与版本：按实际资产记录

下表记录一手页面的明确声明及未核实处，不将代码许可外推为论文、数据、模型权重的统一许可。实际纳入训练前应冻结下载版本、文件哈希和当时的声明；`unknown` 表示当前尚无足够证据确认该资产的许可范围。

| 来源 | 已核实的声明 | 尚需保留的边界 |
| --- | --- | --- |
| QASPER | [官方数据卡许可段](https://huggingface.co/datasets/allenai/qasper#licensing-information)声明数据集为 CC BY 4.0。 | 原论文、上游论文全文及后续自行下载 PDF 的许可分别记录；不把数据卡声明扩大为全部论文的概括授权。 |
| SciFact | [当前上游 LICENSE.md](https://raw.githubusercontent.com/allenai/scifact/master/LICENSE.md)分别声明：`claims_*.jsonl` 的主张和证据标注 CC BY 4.0；`corpus.jsonl` 摘要 ODC-By 1.0；代码 Apache 2.0。 | [官方 HF 数据卡](https://huggingface.co/datasets/allenai/scifact#licensing-information)仍写 CC BY-NC 2.0，[SciRIFF 来源表](https://huggingface.co/datasets/allenai/SciRIFF#task-provenance)也保留旧的 NC 标记。当前主分支声明不能自动适用于旧下载包；先核对具体版本、文件与对应声明。 |
| SciCite | [仓库 LICENSE](https://raw.githubusercontent.com/allenai/scicite/master/LICENSE)为 Apache 2.0。 | [官方数据卡](https://huggingface.co/datasets/allenai/scicite)的 dataset license 是 `unknown`，许可说明也未补齐。语料文本的授权范围保持 `unknown`，不能仅凭代码仓库许可将原文加入训练发行包。 |
| ALCE | [仓库 LICENSE](https://raw.githubusercontent.com/princeton-nlp/ALCE/main/LICENSE)为 MIT。 | ASQA、QAMPARI、ELI5 和检索语料的具体版本及上游许可本次未分别核实，数据资产标为 `unknown`，不以仓库 MIT 替代。 |
| SciRIFF | [官方数据卡](https://huggingface.co/datasets/allenai/SciRIFF#license)声明 ODC-By，并在 task provenance 列出各原始数据集的许可。 | 数据卡的 ODC-By 不消除上游数据集限制；其来源表包含 NC 和未明确许可的项目，需按任务筛选。 |
| S2ORC | [官方仓库许可与版本说明](https://github.com/allenai/s2orc#license)明确当前 API 版为 ODC-By 1.0，原版使用非商业许可。 | 原始论文内容仍需核对；旧版与当前 API 版的许可和解析实现不能混同。记录 release ID，不使用含糊的“最新版”作为训练数据版本。 |
| LoRA | [官方代码许可](https://raw.githubusercontent.com/microsoft/LoRA/main/LICENSE.md)为 MIT。 | 基础模型、学术训练语料和论文 PDF 的使用范围不由代码 MIT 决定；本次未逐个核实，分别保持 `unknown`。 |
| QLoRA | [官方代码许可](https://raw.githubusercontent.com/artidoro/qlora/main/LICENSE)为 MIT；[仓库说明](https://github.com/artidoro/qlora#license-and-intended-use)单独指出 Guanaco 模型还受 LLaMA 许可约束。 | 不把某个训练框架的许可视为所有基础模型、训练数据或生成样本的许可。 |
| RAG | 已核对 [原论文记录](https://arxiv.org/abs/2005.11401)。 | 本次未单独核实拟下载的代码、训练数据和论文文件许可，分别为 `unknown`；当前只记录题录、链接和原创方法概括。 |
| Self-RAG | 已核对 [原论文记录](https://arxiv.org/abs/2310.11511)。 | 本次未单独核实其代码、反思标注数据和模型权重许可，分别为 `unknown`；当前只记录题录、链接和原创方法概括。 |
| SciTLDR | [官方数据卡许可段](https://huggingface.co/datasets/allenai/scitldr#licensing-information)声明 Apache License 2.0；[作者仓库](https://github.com/allenai/scitldr)也包含该许可。 | 记录所用 A、AIC 或 FullText 配置和原始 `paper_id`。自行扩充的论文及新的全文不自动继承数据卡许可。 |

## 首批能力覆盖矩阵

这是面向当前产品目标的建议验收矩阵，不是已经测得的模型能力。

| 能力 | 优先参考 | 建议的验收样例 | 不能只靠什么判断通过 |
| --- | --- | --- | --- |
| 快速提取核心论点 | SciTLDR、QASPER | 生成一句话贡献，再展开研究问题、方法、主要发现及适用范围，每个事实可回到原文 | 摘要读起来流畅或与标题词汇相似 |
| 定位支撑证据 | QASPER、S2ORC | 对指定问题找出跨章节的必要段落；保留版本、章节、PDF 页序号、偏移与原文摘录 | 向量相似度高，或只找到一个相关段落 |
| 核查主张是否受支持 | SciFact | 同一主题分别设置支持、反驳、证据不足样例，要求理由与精确片段对应 | 引文字符串存在于原文 |
| 理解引用在论证中的作用 | SciCite | 区分背景引用、方法采用与结果比较，再单独判断支持关系 | 引文数量或被引次数 |
| 生成可核查报告 | ALCE | 分别检查主张覆盖、引用正确性、引用完整性、答案正确性与拒答 | 只算引用数量或通用语言相似度 |
| 保留条件并比较研究 | QASPER、SciRIFF | 提取数据集、划分、指标方向、基线、模型配置及限制；设置条件不可比的反例 | 两篇论文都出现同名指标 |
| 整理学术指令样本 | SciRIFF | 每条记录保留原始任务、输入、目标、来源、split、审核状态；结构化输出可验证 | 模型自评“高质量”或一次 JSON 校验 |
| 选择适配技术并测效率 | LoRA、QLoRA | 固定模型和数据比较任务效果、延迟、显存、吞吐及失败率 | 直接引用另一模型或硬件上的论文成绩 |
| 在缺证据时继续检索或停止 | RAG、Self-RAG | 需要补证据时检索；预算结束或仍无支持时显式保留缺口 | 无限制检索或让模型反复自我肯定 |

## 证据链与训练样本的建议字段

以下为本项目设计建议，不是现有 API 或已落地的数据模型。

- 来源：`source_id`、canonical DOI/arXiv ID、版本、获取日期、原文 SHA-256、解析器版本、许可范围与声明 URL。
- 证据：`evidence_id`、原文版本、章节、PDF 页序号、段落/表格 ID、字符偏移和精确摘录。原文不可定位时保留缺口。
- 主张：原子主张文本、关系 `supports` / `refutes` / `insufficient`、指向证据、实验条件、是否为作者报告或跨论文综合、标注来源和审核状态。
- 引文：单独保存 `cites` 与引用用途；只有核查后才附加支持或反驳关系。引文图不是天然的证据蕴含图。
- 样本：任务类型、输入、目标输出、负例类型、原始数据集/样本 ID、split、生成方法、审核记录和可追踪的修订历史。

论文事实必须引用保存的原文。知识卡可以解释“如何读实验表”，不能被当成某篇论文实验结果的证据。

## 防止训练与测试互相污染

这些是本项目应采用的评测设计要求；本次尚未执行数据清洗、划分或模型训练。

1. 先以 canonical 论文 ID 和版本族分组，再划分训练、验证和测试；同一论文的摘要、段落、问答、翻译、合成指令与不同版本进入同一组。
2. 同一论文可能同时出现在 QASPER、SciRIFF、S2ORC 或自采语料中。跨来源按 DOI/arXiv ID、题名与作者信息去重，近重复检查再补正文证据；身份不确定时保留待审，不默认互不重叠。
3. 保留官方任务 split。SciRIFF 官方把训练混合和 held-out 任务分开；[仓库](https://github.com/allenai/SciRIFF)及[数据卡](https://huggingface.co/datasets/allenai/SciRIFF)提供相应入口，测试目标不能混进训练数据。
4. 论文理解的开卷评测允许检索测试论文原文，但答案、人工理由和评分标签仅供评分；训练评测协议应明确这一点。检索库不能悄悄包含标准答案文件。
5. 同时保留支持、反驳、无答案、原文损坏、只得摘要和实验条件不可比的例子。拒答任务也需验证其证据缺口确实存在。
6. 自动生成样本标为候选。原文存在、结构合法与语义支持是不同检查层；“人工审核通过”必须对应真实审核记录。LLM 裁判结果不能改名为人工标签。
7. 冻结一次发布的来源清单、样本哈希、训练/验证/测试分组以及模型/提示词/检索配置；效果与效率在相同协议下比较，再决定是否采用微调。

## 仍未核验

- 尚未按完整 PDF 逐页核对这 11 项研究的所有方法细节、表格和实验结果；本文没有复述其性能数值。
- 尚未获得用户实际论文样本，未证明这些以英文资料为主的任务能覆盖中文论文、所有学科、复杂公式、跨页表格或临床结论核查。
- 尚未下载或冻结任一数据集版本；SciFact 的新旧许可声明冲突需要在实际取数时按版本核对。
- 尚未清理跨数据集重叠、确认全部基础模型及语料许可、生成正式训练集或执行 LoRA/QLoRA；没有可报告的训练收益。
- 本报告只建立知识与评测来源基础，不代表 Dify 云端已导入、检索召回已达标或当前 Agent 已能调用通用知识库。
