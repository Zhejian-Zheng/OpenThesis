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
