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
