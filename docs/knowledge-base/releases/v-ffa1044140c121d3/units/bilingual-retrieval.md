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
