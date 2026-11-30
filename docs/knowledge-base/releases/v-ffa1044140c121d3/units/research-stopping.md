# 在资料不足与预算约束下结束研究

knowledge_id: research-stopping
content_sha256: 819f3442181c0ca63f0a5ff6cbb55234813ca4dc779073a794a63c5c51662bbf
review_status: source_checked_ai_not_human
tags: 停止条件, 补检索, 预算, 覆盖, 缺口, stopping

用途：学术方法参考，不能作为目标论文的原文证据。

适用：决定继续查证、换检索方向或结束本轮报告。
步骤：记录主要子问题和已有支持，寻找缺失证据或相互冲突的条件；还有预算且新查询可能补足关键缺口时继续。连续查询只得到重复资料时调整关键词或明确当前覆盖上限。预算耗尽时保存已有结果和未解决问题。
证据要求：不能以检索次数或引用数量作为充分性证明；也不能因为已生成流畅答案就停止核查。优先阅读用户指定论文和对核心结论必要的片段。
输出：已覆盖问题、关键未覆盖项、结束原因以及可继续的具体检索方向。
边界：在提示词中加入反思流程不等于复现Self-RAG的训练机制。停止与覆盖判断属于待评测的系统行为；资料不足时保留有限覆盖，不虚构完整研究结论。

## 一手参考

- [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401)
- [Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection](https://arxiv.org/abs/2310.11511)
