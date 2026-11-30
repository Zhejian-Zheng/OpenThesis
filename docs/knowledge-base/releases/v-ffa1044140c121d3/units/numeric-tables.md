# 阅读实验表格、数值和单位

knowledge_id: numeric-tables
content_sha256: 96130da18720c7ec514ec184a3b1eb2180c3e65a65d58b1a7ed4cbb9beaaa917
review_status: source_checked_ai_not_human
tags: 表格, 数值, 单位, 百分点, 脚注, table

用途：学术方法参考，不能作为目标论文的原文证据。

适用：回答提升多少、哪个设置更好或结果是否稳定。
步骤：一起读取表题、行列名、单位、指标方向和脚注；确认主结果、消融和不同数据集没有错位。区分绝对差、相对变化与百分点；推导数值时展示计算依据，并把作者原始数字与系统计算分开。
证据要求：保留包含数值及其条件的完整片段和原页位置。检查多次运行、误差条、样本量与作者给出的不确定性；没有统计信息时如实说明，不能凭小差异声称显著。
输出：方法、设置、原始值、单位、比较基线、推导过程与限制。
边界：PDF抽取可能打乱列顺序，跨页表格可能缺表头。无法可靠对应时回看原PDF，标记待人工核对，不能猜测缺失数值、符号或公式。

## 一手参考

- [A Dataset of Information-Seeking Questions and Answers Anchored in Research Papers](https://arxiv.org/abs/2105.03011)
- [SciRIFF: A Resource to Enhance Language Model Instruction-Following over Scientific Literature](https://arxiv.org/abs/2406.07835)
