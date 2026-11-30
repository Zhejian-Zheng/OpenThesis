# 为学术任务构造监督微调样本

knowledge_id: academic-sft
content_sha256: dd6c124df11f41cc6b1a1c2e561ed3af23b66477a28e770d1b2b6c0b4f955076
review_status: source_checked_ai_not_human
tags: 学术, 微调, SFT, 指令, 数据, 候选

用途：学术方法参考，不能作为目标论文的原文证据。

适用：将真实论文研究过程转为可追溯的学术训练候选。
步骤：从已保存的报告和原文提取任务候选，覆盖核心论点抽取、证据定位、支持/反驳/不足分类、条件抽取、可比性判断和有证据问答。每条保留任务说明、输入、目标、原始样本ID、论文版本、证据与生成方式。自动产物保持candidate状态。
证据要求：目标答案逐项核对原文、条件与关系；人工审核需真实审核者和记录。引用存在或JSON合法不足以成为训练真值。负例与拒答也要核查其理由。
输出：中立候选记录、审核意见、修订与排除原因；训练格式在基座和chat template确定后转换。
边界：知识库检索不会改变模型权重。SFT候选不是已经完成训练；正式评测答案隔离，不能自动把用户资料或未审核报告加入训练集。

## 一手参考

- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)
- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)
