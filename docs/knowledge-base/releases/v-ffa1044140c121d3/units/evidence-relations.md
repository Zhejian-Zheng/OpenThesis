# 判断支持、反驳与证据不足

knowledge_id: evidence-relations
content_sha256: 11ca45fd7c4cb3ad05d0a7298373ce09aa81ca0f0918d7d4e0b0ae39ec399f51
review_status: source_checked_ai_not_human
tags: 证据, 支持, 反驳, 蕴含, 不足, entailment

用途：学术方法参考，不能作为目标论文的原文证据。

适用：找到相关片段后，判断它与目标主张的实际关系。
步骤：先固定原子主张，再检查证据中的对象、条件、数值方向与范围是否一致。证据在对应条件下推出该主张才标记支持；明确给出相反发现才标记反驳；只有同主题词、没有必要信息或条件不符，标记证据不足。
证据要求：读取前后文与必要的表格脚注，保留精确摘录与版本位置。缺少证据不是证明主张为假；未搜索到反证也不是证明主张正确。
输出：主张、关系、原文、定位、推理理由和缺失条件；说明该判断由模型提出还是已人工审核。
边界：检索相关度、被引次数和重排分数都不是支持概率。字符串确实出现在原文，只能证明引用来源关系，不能证明引文支持生成的结论。

## 一手参考

- [Fact or Fiction: Verifying Scientific Claims](https://aclanthology.org/2020.emnlp-main.609/)
- [Enabling Large Language Models to Generate Text with Citations](https://arxiv.org/abs/2305.14627)
