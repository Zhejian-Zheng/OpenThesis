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
