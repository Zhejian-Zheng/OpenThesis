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
