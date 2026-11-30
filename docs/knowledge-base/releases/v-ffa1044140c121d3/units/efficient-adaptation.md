# 选择LoRA或QLoRA并验证资源收益

knowledge_id: efficient-adaptation
content_sha256: 4acfba9a3dd75696d5d2c4d1b43c8d88b1940eb458b751d6b091875e188f3787
review_status: source_checked_ai_not_human
tags: LoRA, QLoRA, 低秩, 量化, 开放权重, 基座

用途：学术方法参考，不能作为目标论文的原文证据。

适用：已有审核数据与明确学术任务，准备评估参数高效微调。
方法背景：LoRA通过低秩适配参数更新任务行为；QLoRA结合冻结量化基座和适配器训练以降低资源需求。具体支持的模块、量化实现与训练硬件需要对目标模型验证。
步骤：先冻结基座revision、许可、tokenizer和chat template，再确定上下文长度、样本格式、数据split与资源预算。先测base加相同检索和提示词，再测adapter加同样检索；对审核者隐藏模型身份。
证据要求：训练结果记录配置、checkpoint、种子、实际显存/吞吐/延迟以及学术质量与拒答变化。不能把其他硬件、模型或论文报告的资源数字当作本项目测量。
边界：远程对话API key不提供本地可训练权重。训练无法自动保证事实和引用可靠；当检索与提示词已满足目标或适配器降低可靠性时，保留原有服务。

## 一手参考

- [LoRA: Low-Rank Adaptation of Large Language Models](https://arxiv.org/abs/2106.09685)
- [QLoRA: Efficient Finetuning of Quantized LLMs](https://arxiv.org/abs/2305.14314)
