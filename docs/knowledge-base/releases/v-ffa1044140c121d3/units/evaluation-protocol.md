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
