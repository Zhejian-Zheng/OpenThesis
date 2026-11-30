# OpenThesis Research Agent Implementation Plan

> **For agentic workers:** 使用 superpowers:executing-plans 在当前会话执行，完成后独立高能力模型 review。状态以 claude-mem work_state 为准。

**Goal:** 实现可运行、证据可追溯、支持持久化任务的论文研究 Agent 首版。

**Architecture:** FastAPI 与持久化任务 worker 分离；业务数据通过 async SQLAlchemy 存储。SDK 引擎通过受限函数工具读取 arXiv 论文和证据，Dify 仅承担知识库 API。本地检索与显式演示模式提供无凭据开发入口。

**Tech Stack:** Python 3.12+、OpenAI Agents SDK、FastAPI、SQLAlchemy、SQLite/Postgres、httpx、pypdf、pytest、ruff。

**Spec:** ../specs/2026-11-28-research-agent-design.md

## Global Constraints

- 默认监听 127.0.0.1；单用户；不创建云端资源，不提交/发布代码。
- 真实与演示模式明确区分；错误不能静默变成演示成功。
- 论文证据按任务隔离；工具调用与下载有硬边界；Supabase/Dify 密钥只留在后端。
- 产品内部接口是本项目实现；外部接口以官方文档与实际安装依赖为准。

## Review Focus

- 取消与结束竞争：迟到结果不能覆盖 cancelled。
- 失效租约：旧 worker 不能覆盖新 worker 的产物。
- 任意下载/重定向与超大 PDF：不能访问白名单之外的目标或无限占用资源。
- Dify 清洗或重索引造成原文不匹配：不能凭空提供页码。
- 模型输出未知证据或资料不足：不能标记为有来源的可靠研究结果。

## Task 1：领域契约与持久化

文件：src/openthesis/domain.py、config.py、storage.py、tests/test_contracts.py、tests/test_storage.py。

接口：ResearchRequest、Evidence、Report、verify_report；Repository 提供任务、证据、事件、租约和记忆的异步读写；所有任务更新检查当前状态和租约。

- [x] 先执行请求与报告校验测试，观察缺少领域模块的失败。
- [x] 实现领域模型和配置，执行 `uv run pytest tests/test_contracts.py -q`。
- [x] 用临时 SQLite 测试取消、租约接管和记忆更新；再实现 Repository，执行对应测试。

## Task 2：论文读取与知识库边界

文件：src/openthesis/research/sources.py、knowledge.py、tests/test_sources.py、tests/test_knowledge.py。

接口：ArxivClient.search/read；本地知识库与 DifyKnowledge 使用统一检索结果，返回证据而非最终答案。

- [x] 通过 HTTP MockTransport 验证正常/错误 arXiv 与 Dify 响应、下载白名单与大小边界。
- [x] 按核对过的官方路径实现适配器；每个功能先看到失败再通过。
- [x] 执行 `uv run pytest tests/test_sources.py tests/test_knowledge.py -q`。

## Task 3：研究引擎与持久化 worker

文件：src/openthesis/research/engine.py、demo.py、worker.py、tests/test_worker.py。

接口：ResearchEngine.run(task, repository) 返回经过校验的报告；Worker 通过数据库租约运行任务并记录事件和终态。

- [x] 使用脚本化引擎测试取消、异常、超时和恢复行为。
- [x] 实现 SDK 工具调用、已保存证据复用、轮次与工具预算；演示引擎只使用标识清楚的合成材料。
- [x] 执行 `uv run pytest tests/test_worker.py -q`。

## Task 4：API、网页与运行说明

文件：src/openthesis/api.py、__main__.py、web/index.html、alembic/、.env.example、README.md、tests/test_api.py。

接口：/api/tasks、任务详情/取消/重试/证据/报告；/api/memories；/health。

- [x] 先测试无效请求、任务创建与演示完成、未知任务及记忆 CRUD。
- [x] 实现 app lifespan、网页轮询与 API；加入数据库迁移和配置说明。
- [x] 执行 `uv run pytest -q`、`uv run ruff check .`、`uv run ruff format --check .`。
- [x] 启动本地演示服务，通过 HTTP 创建并读取完成任务，记录实际验证结果。

## Task 5：独立审查与修复

只读 review：gpt-6.2-astra，高推理强度，提供完整规格、计划与当前代码路径。

- [x] 独立审查真实性、状态竞争、证据支持、下载和配置边界。
- [x] 对重要发现补失败回归用例、修复并运行完整检查。
- [x] 更新交付记录与 work_state，说明真实外部服务尚未验证的部分。

## 执行记录

用户授权选型后直接开始实现；原生执行并完成独立高能力 review。依赖下载受限时改用官方 wheel 并逐个校验哈希；初批模块测试在依赖可用后执行，未声称所有模块都完成测试先行。引用摘录和审查的重要缺陷均补充回归，已观察相应失败再修复通过。状态以 work_state 为准，审查处理见 docs/reviews/2026-11-29-initial-review.md。未提交、推送或部署。
