# 创建学术知识库 Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans inline in this conversation. Steps are recorded in claude-mem work_state; no commits or extra worktree are requested.

**Goal:** 交付有来源的学术方法知识包，使当前 Agent 能实际检索，并生成可导入 Dify 的文件与固定检索评测记录。

**Architecture:** 版本化知识资源与原文证据分离。独立 guidance 服务提供本地检索和可选 Dify 命中核对，Agent 在现有工具和字节预算内调用。构建命令输出按单元 Markdown、合并试用文件与 manifest；原始论文继续由现有来源/上传链路管理。

**Tech Stack:** Python 3.12、Pydantic、httpx、Agents SDK、pytest；不新增向量数据库或依赖。

**Spec:** ../specs/2026-11-29-academic-knowledge-design.md

## Global Constraints

- 用户在获得 v2 与评审说明后再次明确要求创建知识库；本次按现有对话执行，不重复索取已表达的创建授权。
- 本次交付知识内容、检索接入与验证；PaperBrief/UI 论证关系和实际训练仍属后续产品阶段，不将其状态写成完成。当前用户要求优先得到可用知识库，故先完成原设计 P2 的可独立交付内容。
- 方法知识不得成为论文 Evidence，既有引用校验不放宽；公共资料原文不批量复制，知识正文为原创方法说明。
- 数据包附来源、版本、核验范围和许可记录；不生成虚假的人工标注或质量提升分数。
- 新的 Dify 指导检索按任务明确授权；论文与 query 外发同时受控。未配置 Dify 时本地功能完整。
- Python 加类型注解，遵循现有命名与目录；保留既有注释、用户 .env、模型与其他工具配置，不提交或推送。

## Review Focus

- Dify 返回正确 metadata 却篡改正文，必须拒绝远端命中。
- 任意任务未授权时，不得向 Dify 发送论文或指导查询。
- 源码运行与 wheel 安装均能读取资源；构建失败不改变已发布活动版本。
- 知识 ID 不能通过现有 report 校验充当论文证据。
- 中文、英文、领域外问题的固定控制集须如实报告，不将其当作人工或真实模型质量评测。

## Task 1: 知识资源与本地检索

**Files:** src/openthesis/knowledge_data/catalog.json, src/openthesis/guidance.py, tests/test_guidance.py

**Interfaces:** load_catalog() -> KnowledgeCatalog；search_local_guidance(catalog, query, limit=3) -> list[KnowledgeUnit]。

- 写来源完整性、中英检索、领域外零命中、哈希与坏资源测试，先运行观察失败。
- 创建不少于 16 个有实质内容的学术方法单元和已核对的 11 项来源；人工审核状态如实标记。
- 实现本地词/字符 bigram 排序、不可混淆的 guidance ID 与稳定版本，运行相关测试。

## Task 2: 可导入文件与评测命令

**Files:** src/openthesis/knowledge_pack.py, src/openthesis/__main__.py, tests/test_knowledge_pack.py, evals/guidance_controls.json

**Interfaces:** build_pack(destination, catalog=None) -> dict；evaluate_guidance(catalog, suite) -> dict；knowledge build/search/evaluate CLI。

- 先测试确定性构建、发布失败保留旧版、来源链接和 CLI 不依赖秘密配置。
- 输出 per-unit Markdown、合并试用文件、来源与构建 manifest；不可变版本目录与原子活动指针。
- 冻结 50 个作者编写的控制问题（含至少 10 个领域外/无答案），报告 Recall@3/MRR 与零命中表现，明确非人工 held-out、非模型能力测评。

## Task 3: Agent 与受控 Dify 检索

**Files:** guidance.py, knowledge.py, config.py, domain.py, api.py, research/engine.py, validation.py, web/index.html, web/app.js, .env.example；tests/test_guidance.py, test_config.py, test_sdk_engine.py, test_api.py

**Interfaces:** GuidanceService.session(allow_remote=False) 返回任务级状态；session.search(query) -> (results, metrics)；ResearchRequest.allow_cloud_knowledge 默认 false。

- 先测试远端篡改/歧义/故障回退、默认不外发、最多 3 次调用与 SDK 实际工具可达。
- 独立配置 guidance backend/dataset，复用知识库认证；DifyClient.retrieve 增加可选 retrieval_model，保留原默认调用。
- 每个任务保留缓存、超时和熔断，遵守全局预算，返回本地已核对知识；记录无 query/原文的运行指标。
- 论文入库与检索同受任务授权；工作台在配置 Dify 后展示实际资料外发选项。
- 运行目标与完整回归、Ruff、JS 语法，并构建/检查 wheel 资源。

## Task 4: 交付与审查

**Files:** docs/knowledge-base/README.md, docs/knowledge-base/releases/, docs/validation/2026-11-29-knowledge-controls.json, README.md

- 构建真实知识包，执行固定检索控制集并保存记录；补导入步骤、分段预览、来源更新、样本与真实验收边界。
- 一次独立完整变更审查，核实重要问题并补回归；通过后不重复无关测试。
- 未取得 Dify 账户/API 配置时交付可上传文件，明确云端尚未导入；不声称零幻觉、人工审核或微调增益。

## 执行记录

规范待办以 claude-mem work_state 的“OpenThesis 工业级知识库建设”为准；本段仅记录跨阶段取舍。

Ruling: 先交付本次用户明确索取的知识内容与实际检索入口，PaperBrief 与训练运行独立保留后续状态；若忽略后续阶段，则无法证明最终用户理解效率或微调收益，因此最终报告须保留这些验收缺口。

Ruling: 使用现有 codex 功能分支和工作区，保留所有未提交改动；额外 worktree 会遗漏当前大量未跟踪的实现，成本是本次只保证明确列出的修改边界。
