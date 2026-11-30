# 引用守卫控制样例

学术方法检索另有 50 个固定控制问题，规范资源在 `src/openthesis/knowledge_data/controls.json`，运行 `uv run --locked openthesis knowledge evaluate`。它们用于本地检索开发诊断，不是人工学术正确率或模型质量评测；详情见 [知识库说明](../docs/knowledge-base/README.md)。

`provenance_controls.json` 为合成语料，不对应真实论文，也不是人类专家标注集。它检查证据 ID、原文摘录、来源与哈希的守卫是否发生回归。

```bash
uv run openthesis evaluate evals/provenance_controls.json \
  --output data/evaluation-report.json
```

退出码 0 表示所有 `expected_provenance_valid` 与守卫结果一致；1 表示出现回归；2 表示输入或输出配置无效。它不表示报告的语义正确性已经通过。

两个控制样例专门暴露守卫的边界：

- 原文正确、引用有效，但结论把分数改成另一个数值。
- 引用来自不同数据集的实验结果，却据此直接比较方法优劣。

这些样例会出现在 `provenance_valid_but_reference_unsupported`。`support_label` 是文件提供的参考标记，`label_source=synthetic_reference` 明确表示来源；评测没有调用模型裁判。后续可加入实际论文和 `human_review` 标记，但应先真正完成相应人工审核。
