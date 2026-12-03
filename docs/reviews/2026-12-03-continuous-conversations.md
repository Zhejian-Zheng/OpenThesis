# 持续科研会话工程验收

日期：2026-12-03（Asia/Shanghai）。本轮实现已批准设计的本地持续会话基础，包括报告后追问、简短研究说明、上下文检查点、版本化记忆和发布终检。保留既有工作区修改，未更改 `.env`、训练权重或填写人工审核。使用方法见[持续会话说明](../continuous-conversations.md)。

## 已交付

| 能力 | 当前行为 |
| --- | --- |
| 持续会话 | Conversation 保存长期对话，Turn 对应一次现有 Task；报告完成后保留输入框与事件连接，空闲不调用模型 |
| 顺序与恢复 | 同会话最早轮次串行领取；幂等键绑定正文；租约和 attempt 阻止旧执行者覆盖；快照／outbox／游标恢复；SQLite 事件 ID 不因删除复用 |
| 研究说明 | 实际操作与阶段的短模板，单轮最多 12 条／2000 字；隐藏原始 reasoning、上游错误正文；草稿与正式答案分开 |
| 科学回答 | 延续报告、原文位置与引用守卫；无报告确认／澄清只显示可信应用模板，模型自由文本不成为正式回复 |
| 产物绑定 | task/revision/claim/hash 固定引用；默认追问首次执行前跟随最新 HEAD；显式历史选择固定；更正后的旧摘要可见但标记过期 |
| 上下文 | 当前完整输入、历史用户原文约束、预算内完整轮次、相关记忆与选定主张；检查点可重建；必要内容超限明确失败 |
| 长期记忆 | SQL 版本、作用域、来源哈希、状态、CAS 修订／撤销；旧偏好兼容且被动导入不能复活已撤销记录 |
| 事务终检 | 正式答案、报告产物、检查点与完成事件同事务；发布前验证 epoch、记忆版本、来源和产物 HEAD |
| 用量与接管 | 主研究／报告逻辑调用保存请求包哈希和 estimated 字节计量；已返回 usage 幂等累计；崩溃后的 started 请求在接管时标为 unknown_usage |
| 删除边界 | 删除会话正文、清理派生上下文、撤销依赖记忆、阻断旧任务／证据／工作区公共 API；不可变原件物理回收仍待 |
| 网页兼容 | 十轮追问、排队／取消／重试、消息分页、固定主张、来源扩展、记忆撤销、晚返回防串会话；旧任务可导入，feature 关闭保留旧流程 |

主要文件：`conversation*.py`、`longterm.py`、`memory_api.py`、`research/context_compiler.py`、`research/dialogue.py`、`progress.py`；集成于 `storage.py`、`worker.py`、`api.py`、`research/engine.py`、`research/context.py`、`workspace_storage.py`、`web/`，迁移为 `0003_conversations.py`。测试和浏览器脚本位于仓库现有目录，未替换编排框架。

## 复核发现与修复

1. 确认／澄清标签可以包裹未经引用的事实。改为固定应用模板，移除 reply_text 增量展示，并在存储发布入口再次归一化。恶意 50% 结果标记不能出现在最终消息、公开任务事件或 usage；实际 SDK Runner 回归覆盖。
2. 人工更正报告后默认追问仍选旧版本。默认引用更新为最新 HEAD，选中主张进入上下文，旧助手摘要标记为历史；生成中的新更正使依赖失效。另补“入队后、更正后才领取”的 RED→GREEN，首次执行重新绑定默认来源，明确选择的旧版本仍固定。
3. 保留的不可变证据／产物可能在会话删除后重新登记为有效记忆。来源校验现在检查任务删除状态和作用域；更正时派生记忆 superseded，事后显式创建的历史来源记忆也不自动召回。
4. 崩溃的模型调用会一直停在 started。领取新 attempt 的同一事务把旧 started 调用标为 unknown_usage，只计一次；正式 finish 合并既有未知用量，不覆盖为零。
5. 前端 memory_changed 复用了终态更新分支，曾把未完成轮次临时显示为完成。现在仅终态事件改轮次状态；新增真实 DOM 回归同时检查历史摘要警示和未知用量展示。

独立组件审查提出了重要问题，之后由根 agent 修复并运行回归；子 agent 额度耗尽，未取得修复后的完整独立复审结论，不能将本记录称作独立审查全部通过。

## 验证证据

- 全量 pytest：**376 passed in 25.52s**，见[原始日志](../validation/2026-12-03-conversation-tests.txt)。包括实际 FastAPI／Worker／SDK Runner 的十轮脚本模型集成，以及恶意无报告回复发布检查；未访问外部模型。
- Ruff lint／107 个 Python 文件格式、JS 语法和 diff 空白检查通过，最终命令与结果汇总见[验证清单](../validation/2026-12-03-continuous-conversations.json)。
- 隔离 Chrome、真实 DOM、本地 API/SSE 夹具：持续会话桌面1440和移动390各 **18 项**；旧工作台各 **10 项**。见[会话桌面](../validation/2026-12-03-conversation-browser.json)、[会话移动](../validation/2026-12-03-conversation-browser-mobile.json)、[旧页桌面](../validation/2026-12-03-workspace-browser.json)、[旧页移动](../validation/2026-12-03-workspace-browser-mobile.json)。夹具不代表真实模型端到端质量。
- SQLite 临时库 upgrade→downgrade 0001→upgrade、外键完整性通过；PostgreSQL DDL／RLS 离线编译通过，**真实 PostgreSQL 未运行**。[迁移记录](../validation/2026-12-03-conversation-migration.json)
- 本地服务8000启动新版；health feature、OpenAPI会话／记忆入口、静态页面与脚本、2份历史报告导出均通过。3个历史任务保留，0个排队／运行任务；只做GET，没有重跑历史研究或新建模型请求。[本地HTTP记录](../validation/2026-12-03-conversation-http.json)

可复制验证命令：

```bash
cd /Volumes/Work/github/OpenThesis
.venv/bin/pytest -q
.venv/bin/ruff check src tests scripts alembic
.venv/bin/ruff format --check src tests scripts alembic
node --check src/openthesis/web/app.js
git diff --check
.venv/bin/python scripts/check_workspace_migration.py
.venv/bin/python scripts/check_conversation_browser.py
.venv/bin/python scripts/check_conversation_browser.py --width 390
.venv/bin/python scripts/check_workspace_browser.py
.venv/bin/python scripts/check_workspace_browser.py --width 390
```

## 仍未完成的目标

本轮完成本地会话与记忆的工程基础，不等于[完整设计](../superpowers/specs/2026-12-02-continuous-research-conversation-memory-design.md)所有工业化和质量门槛完成。

| 设计目标 | 尚缺证据／实现 |
| --- | --- |
| 长会话语义记忆 | 当前保留全部用户约束原文，预算最终会用尽；无自动决策／待办抽取、语义压缩、跨会话语义检索或 FTS／向量索引。X01 仅验证精确保留／显式超限，没有压缩质量结论 |
| 模型容量与计量 | 总输入仍48,000序列化字节，计量为UTF-8保守估计；未实现供应商精确tokenizer或完整模型能力注册表 |
| 完整调用账单 | 可选语义辅助评审仍沿用既有轮次与token计量，未纳入逐exchange清单；HTTP运输重试／供应商实际计费不可推算 |
| 数据删除 | 原始文件与不可变证据／产物行仍由删除覆盖层隔离，未完成实际垃圾回收；导出、备份、供应商留存需分别处理 |
| 故障与规模 | 已验证SQL事务回滚、跨Repository并发领取、租约接管和浏览器重连；未做真实PostgreSQL并发、操作系统 kill 故障矩阵、共享事件代理或多租户负载验收 |
| 研究质量 | 无正式多轮真实模型对照、完整记忆基准或人工语义评分；未声称准确率提高、引用零幻觉或达到生产质量门槛 |

有界真实模型检查脚本已准备在 `scripts/check_conversation_live.py`：隔离数据库、两条合成消息与一条测试偏好、冻结来源、关闭研究MCP和方法知识库；每轮最多3次模型请求／3次工具／90秒。它只检验执行与持久会话流程，不评估记忆回答准确率或科学正确性。

**自动审批限制：**真实模型脚本的执行被自动审批审查拒绝，理由是会使用现有凭据向外部提供方发送对话与偏好，尚缺这项外发的明确授权；未绕过或执行该请求。[状态记录](../validation/2026-12-03-conversation-live.json)明确标记 not_run。另一次把私有实现／测试细节写到外部记忆服务的操作也被拒绝；未重试该内容，详细交付只保存于本地仓库并在最终回复链接。
