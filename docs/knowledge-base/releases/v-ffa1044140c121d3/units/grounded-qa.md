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
