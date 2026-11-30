# 引用成对建模与预算内修复：实施验收

日期：2026-11-30，Asia/Shanghai。依据用户批准的[失败诊断](2026-11-30-citation-failure-diagnosis.md)实现。未修改用户 `.env`、模型密钥、Dify 文档或原失败任务；未提交推送。

## 修复后的行为

模型生成内部 `ReportDraft`，每条主张只输出 `citations: [{evidence_id,start,end}]`。读取工具和检索片段提供相同的成对位置对象，模型无需重新抄写原文。位置采用 Python/Unicode code point、左闭右开。服务端验证当前任务归属、原页范围、已提供的读取窗口、最少 12 个非多余空白字符及内容哈希，从已保存原文切片构造公开报告的 `evidence_ids` / `supporting_quotes`。

公开 `Claim` 增加可选 `citations` 字段；既有数组保留，历史报告继续可读。发布边界重新检查成对位置与数组/原文一致性。显式选择的有效位置在报告持久化、worker 二次校验后仍保留；同页重复文字无需再猜测唯一位置。没有显式位置的历史报告继续使用原有歧义规则。

普通任务的研究阶段最多使用当前剩余模型轮次减 2，预留无工具收尾和一次修复；两轮小任务只预留一轮收尾。研究阶段花完分配轮次后，强制切换到无工具报告阶段，不再靠提示词期待模型主动停止。普通工具预算保留一个余量，最小三次工具预算保持原上限；报告阶段只渲染已保存原文，不再调用外部服务或模型工具。

不合格报告的错误代码、主张索引和引用索引写入 `report_validation`，完整失败 JSON 不写日志。错误反馈与原文候选在有界模型上下文中提供，最多修复一次；再次失败停止发布。错误展示改为中文并包含主张/引用位置。修复前持久化 `report_repair` 标记，租约恢复和引擎重入不会重置次数；明确的人工重试才开启新预算周期。已有取消、租约和墙钟截止时间继续生效。

`verify_report` 的既有字符串接口保留，便于原评测调用兼容；面向用户的发布异常采用新的中文结构化错误。没有放松原文来源、PDF 结果或摘要绑定门禁。

## 涉及文件

| 文件 | 作用 |
| --- | --- |
| `src/openthesis/domain.py` | 成对位置、结构化引用错误、历史接口兼容、显式位置发布校验 |
| `src/openthesis/research/reporting.py` | 模型草稿、已读取片段登记、服务端构造引文 |
| `src/openthesis/research/engine.py` | 研究/收尾/修复阶段及硬预算预留、安全诊断事件 |
| `src/openthesis/research/context.py` | 工具位置对象、有界修复反馈、实际草稿 schema 计入上下文预算 |
| `src/openthesis/storage.py` | 当前预算周期的持久化修复次数查询，无数据库迁移 |
| `tests/test_citation_repair.py` | 新增 15 项回归：位置、哈希、歧义、未读窗口、修复、重入、取消和预算 |
| `tests/test_sdk_engine.py`、`tests/test_mcp.py`、`tests/http_fixture.py` | 脚本模型升级成对引用格式，保留既有功能断言 |
| `scripts/check_citation_repair.py` | 冻结原任务原文、隔离数据库的有界真实模型验收 |
| `README.md` | 格式兼容、预算预留和失败边界说明 |

## 自动化与安装包

最初 8 个新增回归全部观察失败后实现；后续逐步补充到 15 项。最终全量 **187 passed，17.27 秒**，见[测试摘要](../validation/2026-11-30-citation-tests.txt)。Ruff lint、59 文件格式、JavaScript 语法与 Git whitespace 检查通过。

覆盖包括：中文错误保留主张序号、Unicode 原文切片、越界/过短/哈希错误拒绝、已读取范围限制、重复引文显式位置保留、无效输出最多修复一次、强制收尾、重入不重置次数、最后一轮不额外修复、取消关闭流、格式错误进入修复，以及人工重试开启新周期。

离线构建 wheel，在仓库外真实安装后验证草稿物化、公开报告往返与原文位置保留；见[安装包记录](../validation/2026-11-30-citation-package.json)。

隔离 HTTP 服务使用真实 33 页公开 ReAct PDF 和脚本模型，实际通过上传、SSE 首稿早于终态、断线恢复无重复、报告保存和 PDF 原件下载。最终报告保留 `source_spans_v1` 以及正确位置/哈希，worker 再次校验成功；见[HTTP 验收](../validation/2026-11-30-citation-streaming-http.json)。临时 8017 服务已关闭。

## 真实模型验证

复用原失败任务保存的 Harness 论文 36 页原文，只读提取到临时数据库；禁用新论文发现、研究 MCP 和 Dify。每种情况最多 6 轮、8 次模型工具、120 秒。测试不修改原任务、不保存模型全文或原文片段到诊断 JSON。

| 情况 | 实际结果 | 记录 |
| --- | --- | --- |
| 自然生成 | 通过来源校验，7 条主张，0 引用错误；4 轮研究后强制收尾，总 5/6 轮、7/8 工具、37,818 已返回 tokens；未使用修复 | [自然烟测](../validation/2026-11-30-citation-natural-smoke.json) |
| 注入越界引用后修复 | 通过来源校验，3 条主张，0 引用错误；恰好一次修复，0 工具；共计 2 个模型轮次，其中首轮为零 token 合成故障、实际远端模型请求只有修复一轮，3,754 已返回 tokens | [真实修复烟测](../validation/2026-11-30-citation-injected-repair-smoke.json) |

这些测量验证来源定位、阶段收尾和修复链路，不测学术语义。自然烟测没有遵从提示中的三条数量上限，也没有人工判断主张是否被证据充分支持；因此不能宣称整体研究质量、篇幅控制或零幻觉已经通过。两种协议与原先 12 轮失败任务的预算、输入和发现范围不同，不能拿 token 数直接计算性能增益。

## 部署与原任务

核实 8000 端口进程属于当前仓库且无活跃任务后，正常关闭旧服务并启动修复版本。当前为 live，PID 92780；原任务 `9cde3a20-b5a8-4f27-87c7-ad4bfd03a2d0` 仍保留原失败记录和第一次执行次数，没有自动重跑；见[服务核对](../validation/2026-11-30-citation-service.json)。用户刷新页面后可点“继续研究”，复用保存的原文并开启新预算周期。

## 可复制验证

```bash
cd /Volumes/Work/github/OpenThesis
uv run --locked pytest -q tests/test_citation_repair.py tests/test_sdk_engine.py
uv run --locked ruff check src tests scripts
```

以下真实模型验收会调用配置的模型 API，但不修改原任务：

```bash
uv run --locked python scripts/check_citation_repair.py \
  --source-task-id 9cde3a20-b5a8-4f27-87c7-ad4bfd03a2d0 \
  --output data/citation-smoke.json

uv run --locked python scripts/check_citation_repair.py \
  --source-task-id 9cde3a20-b5a8-4f27-87c7-ad4bfd03a2d0 \
  --inject-invalid-draft --output data/citation-repair-smoke.json
```
