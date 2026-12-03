# 微调准备工程实施计划

**Goal:** 实现本地候选采集、人工审核与安全导出、冻结资料评测和报告阶段模型路由，供尚未选定训练基座/硬件的用户开始准备数据。

**Architecture:** 候选与评测资料保存于显式指定的本地文件，沿用 Pydantic、既有原文位置守卫和原子文件发布。捕获默认关闭；开启后只保存成功报告相关的实际可见输入，不保存隐藏推理。独立评测库预装冻结页，工具白名单阻止外部发现与云知识。

**Spec:** `docs/reviews/2026-12-01-fine-tuning-readiness.md` 与 `docs/superpowers/specs/2026-11-29-academic-knowledge-design.md` 的训练数据部分；用户本轮明确先完成准备工程。

## Global Constraints

- 保持已有任务/报告兼容，不修改生产数据库或 `.env`，不启动训练或自动生成“人工审核”标签。
- 不增加训练依赖；所有新增 Python 接口有类型注解，错误与日志不泄露内容和密钥。
- 候选、审核、权利、split 分开；修改目标/证据/输入后原审核失效。未知权利、未审核、撤回或混合论文族 split 阻止导出。
- 导出失败保留旧产物；退出码 0=合格非空，1=门禁失败，2=输入配置错误，3=无合格样本。
- 不自动切换运行模型；报告专用模型可独立设置，默认继续使用研究模型。

## Task 1：候选、审核、导出（独立模块）

Files: `src/openthesis/training.py`, `src/openthesis/training_cli.py`, `tests/test_training.py`。

- [x] 先写失败测试：原文篡改、未审核、未知权利、修改后陈旧审核、论文版本/比较任务跨 split、空导出、失败原子性。
- [x] 实现自包含候选模型、生成/修订/审核/撤回、本地文件读取、论文族 canonical 化及 split 检查。
- [x] 导出训练专用 messages JSONL 与可审计 manifest，不把 dev/test 或审核元数据当训练答案。
- [x] CLI 支持采集真实已完成/partial 任务（拒绝 demo/失败任务）、校验、审核、导出；提供纯合成演示，不能假称真实训练样本。
- [x] 运行目标测试，交回可接入的 parser/handler 接口与调用示例。

## Task 2：冻结资料评测与人工评分（独立模块）

Files: `src/openthesis/benchmark.py`, `src/openthesis/benchmark_cli.py`, `tests/test_benchmark.py`。

- [x] 先写失败测试：页哈希错、引用语义未审核、缺/重复评分、未完成输出、论文组隔离、预算超限。
- [x] 实现冻结问题/论文/页文本输入契约，隔离运行 Agent 或直接阅读；输出保存模型、提示/材料指纹、用量与失败分类。
- [x] 运行时仅加载题目/证据，不把 gold/评分传给模型。生成盲评模板；评分须显式审核者和输出哈希，报告缺评分与全部失败，不推断语义标签。
- [x] 复用 `SDKResearchEngine(..., frozen=True)`；该接口由 Task 3 提供。可注入脚本模型验证，无需付费请求。
- [x] CLI 注册与执行接口交根 agent 集成，目标测试通过。

## Task 3：实际输入捕获、冻结模式与报告路由（主 agent）

Files: `config.py`, `research/context.py`, `research/engine.py`, `worker.py`（按需）, `__main__.py`, `.env.example`, 新增集成测试与使用文档。

- [x] 先测试默认无捕获、开启后内容/配置指纹齐全且无 reasoning/key、捕获失败不改变研究结果。
- [x] `ContextPolicy` 暂存实际过滤后输入及 schema/tool 契约；仅显式开启时写本地捕获文件，保留原文及解析版本/任务绑定以供后续审核。
- [x] `SDKResearchEngine(..., frozen=True)` 不启动 MCP、不校验远程输入、不提供发现/读 PDF/云知识工具，只读隔离库预装证据；禁用方法指导和生产偏好。
- [x] 新增可选报告模型配置与独立端点/密钥，收尾和修复改路由但继续原预算、验证和摘要绑定；研究阶段默认不变。
- [x] 集成 Task 1/2 CLI，补复制可用的合成演示和真实审核说明。
- [x] 全量 pytest、Ruff、格式、CLI 演示、JS 语法及 diff 检查；审查修复后提交本地验证记录。

## Review Focus

1. 两篇论文比较连通多个论文族，不能只检查单一 family_id。
2. 更正过的目标或输入必须使先前审核失效，手改 approved 字段不能绕过内容绑定。
3. 冻结模式无外部工具，即使环境启用了 MCP/Dify 也不外发。
4. 候选/金标准不进入生产知识库，缺人工评分不能报告高语义正确率。
5. 报告端点单独设置后密钥不得落入数据文件或日志；仅有 Chat Completions 支持时明确不兼容当前 Responses 路径。

## 执行与范围记录

候选和评测模块接口独立，由并行 agent 实现；主 agent 负责调用链改动、集成和整体验证。用户已授权完成工程并确认未选定基座/硬件，故本轮交付准备工具，不启动训练。既有未提交文档保留；不提交、推送或重启服务。
