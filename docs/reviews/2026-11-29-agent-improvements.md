# OpenThesis Agent 审查、研究取舍与改进验证

日期：2026-11-29，Asia/Shanghai。范围是现有研究 Agent 的检索、证据、报告、模型配置及可验证性。未提交、推送、迁移数据库或修改用户 `.env`。本轮不是工业级质量认证，也没有完成模型微调。

## 审查结论与已实现改动

| 实际缺口 | 本轮实现 | 主要文件 |
| --- | --- | --- |
| 自由生成的摘要未被引用检查覆盖 | 新报告摘要确定性组合前三条不同的已校验主张；引擎与 worker 发布边界均执行 | `domain.py`、`research/engine.py`、`worker.py` |
| 引文有页 ID，但缺少可复查的片段位置 | 保存唯一引文的 Unicode code point `[start,end)`、页序号及内容/PDF/片段哈希；重复引文保留歧义，不猜位置 | `domain.py` |
| 子串计数漏中文长问句、混淆 model/modeling，重复页挤占结果 | 轻量 BM25、Unicode 词项、中文双字词与单字查询、同论文重复页抑制、跨论文多样性 | 新增 `retrieval.py`、`knowledge.py` |
| 远端命中排除了同篇论文全部本地页 | 校验后的 Dify 命中与全部本地页按排名融合，保留互补页 | `knowledge.py` |
| 摘录只围绕 query 首词，可能错过后文目标 | 在原页选择覆盖多个查询词的窗口，保持原文切片与字节上限 | `retrieval.py`、`research/engine.py` |
| 合并知识文件首段的固定前言阻止精确映射 | 只兼容本项目已知固定前言，仍核对单元正文/哈希，拒绝任意前缀 | `guidance.py`、`knowledge_pack.py` |
| 无法关闭方法工具做对照，模型服务地址不能在 `.env` 持久配置 | `guidance_enabled` 同时控制工具与提示；增加可校验的 `model_base_url` 和可选 `model_reasoning_effort` | `config.py`、`api.py`、`validation.py`、`.env.example` |
| Agent 看不到剩余预算，终止输出诊断不足 | 工作上下文提供剩余轮次/工具次数及收尾提示；截断事件保留已返回用量并阻止发布 | `research/context.py`、`research/engine.py` |
| UI 容易把机械来源检查理解为语义正确 | UI/Markdown 明确覆盖为模型判断，区分作者报告/系统综合/假设，标记语义待核验与摘要绑定规则 | `web/app.js`、`api.py` |

`summary_policy=claim_bound_v1` 不证明主张本身正确：主张仍由模型生成，引用存在也不意味着语义支持。`citation_spans` 位于报告 usage；旧报告不回填。词法检索没有新增 embedding 或跨语言语义能力。剩余预算提示也不是模型服从保证，硬预算仍由数据库执行。

## 近期论文实际融入了什么

完整来源、日期、许可和适配限制见[近期研究核对](../research/2026-11-29-recent-agent-improvements.md)。

- [Reason and Verify，2026-03](https://arxiv.org/abs/2603.10143)：借鉴区分检索相关性、来源存在和语义支持的验证层次。当前落地的是来源定位和显式状态，没有复现其神经 verifier 或证明蕴含正确。
- [CHyD，2026-09](https://arxiv.org/abs/2609.10046v2)：借鉴精确证据抽取与摘要约束。当前是应用层后验校验和字符定位；远程 Responses API 没有其 logits 控制面，不能称为约束解码复现。
- [Scientific QA 检索比较，2026-09](https://arxiv.org/abs/2609.38473)：借鉴冻结语料/问题/协议的对照。论文没有证明 RRF 或多工具策略普遍优于简单检索；本轮融合仅为修复已复现的互补页丢失。
- [SimpleMem，2026-01](https://arxiv.org/abs/2601.02553v3)：评估了结构化状态与按需回取的思路，保留原文和标识，未引入其完整服务栈或自动长期事实写入。

ACE、AgentFold 的首发在 2025 年 10 月，作为背景记录，没有包装成最近 12 个月的新论文。

## 验证结果

1. 基线 145 项 pytest；最终 **166 passed，14.20s**，见[原始测试摘要](../validation/2026-11-29-agent-tests.txt)。新增覆盖摘要注入、精确位置、重复文本、Unicode 术语、摘录词边界、远端互补页、指导开关、预算继承、截断用量和诊断脱敏。
2. Ruff lint、54 个 Python 文件格式、JavaScript 语法、Git whitespace 检查通过。
3. 作者构造的 8 个固定检索控制中，旧逻辑 **3/8**、新逻辑 **8/8**，见[对照数据](../validation/2026-11-29-agent-retrieval-controls.json)。它们是开发回归控制，不是独立人工测试集，不能换算为研究回答准确率。
4. 既有方法知识的 40 个正向/10 个领域外控制全部通过，见[50 控制记录](../validation/2026-11-29-knowledge-controls.json)。同样不测语义支持。
5. 离线构建 wheel，并在仓库外真实安装；18 单元、11 来源、默认 50 控制、Unicode 检索模块及空推理配置可用，见[安装包验证](../validation/2026-11-29-agent-package.json)。既有发布包版本与可上传正文未改变。
6. 一次独立只读审查发现的 3 个 Important 和 1 个 Minor 均已修复：错误首行可能回显凭据、Markdown 缺少类型/覆盖说明、Unicode 检索丢失、摘录子串边界不一致。修复后由主线程回归；没有宣称独立审查者重新审过所有后续改动。

## 真实模型结果：仍未验收通过

模型是本地已配置的 `deepseek-flash`。使用此前核实的 ReAct `2210.03629v3` 公开 PDF（33 页，SHA-256 `f285b0971ae4a790e402fb93966bed3adde2cf0a04977d08b2b40d6ab0cace69`），每个变体使用临时数据库、同一问题、8 模型轮次/14 工具/150 秒上限。网络只用于模型；论文发现被禁用，没有调用 Dify。官方 Responses 连通探针完成，见[传输检查](../validation/2026-11-29-model-transport.json)。本轮验证命令覆写了 `OPENTHESIS_MODEL_BASE_URL=https://api.deepseek.com`；日常运行需持久配置该值，用户 `.env` 未被更改。

| 协议 | 方法指导关闭 | 方法指导开启 | 记录 |
| --- | --- | --- | --- |
| 原输出预算、提供方默认推理，诊断复测 | 输出截断；38.45s，已观察 65,954 tokens | 输出截断；42.74s，已观察 49,407 tokens | [诊断](../validation/2026-11-29-agent-guidance-ablation-diagnostic.json) |
| 剩余预算提示、显式 reasoning=none | 报告解析失败；22.48s，82,503 tokens | 报告校验失败；15.96s，27,759 tokens | [有界协议](../validation/2026-11-29-agent-guidance-ablation-bounded.json) |
| 同一有界协议，新增安全错误分类后复测 | 引文不匹配及数量不一致；19.26s，75,581 tokens | 超出轮次；7.88s，80,255 tokens | [分类诊断](../validation/2026-11-29-agent-guidance-ablation-classified.json) |

这些均是失败记录；没有把校验拦截当成成功回答。两种协议间同时有推理/提示变化，不能作单变量性能比较。单次任务的随机输出也不能推导指导开关优劣。提供方默认推理与可见输出共享额度，是初始截断的相关因素；显式关闭后仍有格式、引文和轮次问题，不能归因为单一配置。

指导开启变体没有实际调用 `search_guidance`，因此它只验证“工具/提示暴露”开关，不能测量检索到方法知识后的效果。tokens 仅为服务已返回并观察到的用量；早期截断记录不包含失败终止请求，不能当完整计费总量。新实现已补终止事件返回用量的记录。脚本不保存完整回复、引文内容或上游错误消息，错误只写类型、状态码及固定分类。

## 剩余优先项

1. **预算内报告修复闭环**：预留最终报告轮次；将机械校验的结构化错误送回模型，最多一次修复、共享原任务预算。需要先测试恢复/取消/预算不重置，再做真实模型对照。本轮尚未实现该闭环。
2. **减少模型重新抄写引文**：后续让模型选择 evidence ID 与片段位置，由服务端构造引用；定位仍要人工抽验语义和实验条件。本轮记录的是已输出引文的校验后位置，不能混淆这两种流程。
3. **独立学术评测**：人工标注主张支持/反证、条件可比性、错误拒答和论文核心贡献，固定开发与测试论文族；不要用方法知识库本身的控制问题证明论文阅读质量。
4. **论文阅读卡与训练数据**：保留原文证据、作者结果/系统综合和权利/审核状态，再导出训练候选；当前没有生成未经审核的训练集或进行微调。

## 本地复现

```bash
cd /Volumes/Work/github/OpenThesis
uv run --locked pytest -q
uv run --locked ruff check src tests scripts
uv run --locked ruff format --check src tests scripts
node --check src/openthesis/web/app.js
uv run --locked python scripts/check_retrieval_controls.py --output data/retrieval-controls.json
uv run --locked openthesis knowledge evaluate --output data/knowledge-controls.json
```

真实烟测会消耗模型额度，需要本地已有密钥和上述冻结 PDF，当前预期仍可能非零退出：

```bash
OPENTHESIS_MODEL_BASE_URL=https://api.deepseek.com uv run --locked python scripts/check_agent_ablation.py \
  --pdf data/source-checks/91dfcead-84a3-4f85-b177-28d003ac1d63/09bd32b2aeb0dbd916e3a6ccbf25049b47db20ba3000fb17719fe5df5f95a47b.pdf \
  --reasoning-effort none --output data/agent-ablation.json
```
