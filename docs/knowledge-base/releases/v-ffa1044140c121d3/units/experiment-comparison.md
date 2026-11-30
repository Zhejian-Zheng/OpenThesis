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
