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
