# 微调准备工程交付与验收

日期：2026-12-01，Asia/Shanghai。用户明确尚未选择基座/硬件，本轮完成准备工程；未安装训练框架、启动训练、调用真实生成模型、修改 `.env`/生产数据库或重启服务。

## 改了什么

- **实际输入捕获**：默认关闭；开启后，在 live 报告成功提交后原子保存最后一次可见模型输入、schema、工具契约、成对引用稿、原文与版本哈希。排除 provider reasoning，捕获准备/载荷构造/写盘失败均不破坏已完成研究。新解析页保留解析器版本，历史未知版本不能自动推定。
- **候选与导出 CLI**：采集、修订、显式审核、训练/再分发权利分开、撤回、内容哈希绑定、论文族连通组 split 校验、原子发布。arXiv/DOI/上传哈希及应用已支持的 OpenReview、ACL、PMLR 可识别；未引用的请求论文也参与隔离。空训练集退出 3，不发布；门禁失败保留旧产物。
- **冻结评测 CLI**：agent/direct 同模型/同报告规则、临时数据库、原文工具白名单，禁用 MCP、云知识和生产偏好。材料、模型配置、要求及实际模型输入有独立指纹；持久化完整执行计划，删掉失败/跳过行或重复执行键会被拒绝。
- **独立人工评分**：金标准与评审文件不传模型。身份/时间/case/输出哈希显式绑定；评分模板保持未填，缺失和不确定不当正确。报告整份输出级原始计数及计划分母，不宣称原子主张准确率或已完成双人审核。
- **报告阶段模型路由**：可选独立 Responses 模型/端点/密钥，收尾与一次修复继续执行原预算和引用守卫。未配置时保留原研究模型与工具顺序；没有自动切换模型。

操作入口及工业级训练环境分层见[使用说明](../fine-tuning-preparation.md)，设计范围见[实施计划](../superpowers/plans/2026-12-01-fine-tuning-preparation.md)。

## 审查与修复

| 独立审查发现 | 修复与证据 |
| --- | --- |
| 捕获序列化在主调用链抛错，正常任务被改成 failed | 两处捕获准备均有异常隔离；准备/载荷/写盘故障注入测试通过，日志不回显异常正文 |
| 支持的 OpenReview/ACL/PMLR 请求被论文族门禁误拒绝 | 复用现有 `paper_from_url`，保留大小写；正常采集/审核/导出及未引用输入跨 split 测试通过，独立复核关闭 |
| 运行记录删行后可缩小失败分母并显示 complete | 必填独立计划，验证 case×strategy×repeat 完整覆盖；删除成功/失败/跳过或整 case、重复组合均拒绝，独立复核关闭 |

## 验证结果

- 最终全量：**262 passed in 20.97s**，见[原始测试日志](../validation/2026-12-01-fine-tuning-preparation-tests.txt)。
- Ruff lint、122 个文件格式检查、JavaScript 语法与 `git diff --check` 通过。
- 15 项合成 CLI 验收通过：未审核拦截、显式夹具审核、导出、撤回、旧文件保护、空训练集、篡改拦截、盲评和缺评分处理；另完成最终冻结计划的 CLI/JSON 往返校验，见[CLI 记录](../validation/2026-12-01-fine-tuning-preparation-cli.json)。
- 真实 Agents SDK Runner + 脚本模型贯通 agent/direct，两条策略原文守卫通过；测试中的 token 和审核声明均为合成夹具，不是真实费用或人工质量标注。
- `doctor --require-live` 通过，默认捕获和报告专模均关闭；doctor 不探测外部连接。

## 涉及文件

主要新增：`training.py`/`training_cli.py`、`benchmark.py`/`benchmark_cli.py`、`capture.py` 及三组测试、合成 suite、使用说明。现有改动限于 CLI 注册、配置/诊断、Evidence 解析器版本、ContextPolicy、研究引擎和 worker 捕获提交。没有数据库 schema 迁移或训练依赖变更，工作区原有未提交产品文档保留。

## 如何本地验证

```bash
cd /Volumes/Work/github/OpenThesis
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m openthesis training --help
.venv/bin/python -m openthesis benchmark validate --suite evals/benchmark-example.json
node --check src/openthesis/web/app.js
git diff --check
```

## 实际训练前仍需完成的工作

准备工具可用不代表已有合格真实样本、人工语义基线或训练增益。需由实际审核者核对论文、输入和目标，核实训练用途，冻结真实 dev/test，再选择精确基座 revision、tokenizer/template、独立训练环境与硬件。导出是中立报告文本格式，需按选定基座转换并对齐服务输入；当前 Responses 路由不自动兼容只提供 Chat Completions 的推理服务。

文件式撤回不能召回历史 approved 副本、已发布 release 或已训练权重，须由数据负责人处理下游版本。未知别名/近重复需人工提供；完全无证据的纯拒答尚无独立 ReportDraft 协议。累计 token 仅事后观测，不是供应商侧金额硬上限。评分工具接受单审或外部仲裁最终记录，双人独立审核原始记录另行保存。
