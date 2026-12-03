# 持续科研会话与长期记忆

报告现在是会话中的一份版本化产物。每条用户消息创建一个有独立预算的研究轮次，仍由原来的 Task/Worker 执行；一轮结束不会结束会话，也不会在空闲时持续调用模型。当前面向本地单用户，未提供公网身份或多租户权限。

## 网页使用

1. 创建研究，输入问题并按需上传 PDF 或填写论文链接。默认展示简短、基于实际操作的研究说明；详细事件可以展开，不显示模型原始推理。
2. 报告完成后，使用保留的输入框继续追问。可以在前轮运行时排队，同一会话按顺序执行；取消一轮不会删除整个会话。
3. 选中具体主张或历史报告后发问，会绑定任务、版本和主张。没有明确选择版本的追问，在首次执行时绑定最新报告；报告人工修订后，旧助手摘要会标记为历史内容。生成期间依赖发生变化时，过期结果不能提交。
4. 追问默认只用已选报告的冻结材料。需要新增材料时显式选择允许新来源，远端知识库授权仍单独受原有设置控制。
5. 在记忆入口查看作用域、来源和版本，按需撤销。旧研究任务可以导入会话，旧输入和报告保留，不伪造过去的研究说明。

确认收到、目标不清时的澄清使用应用固定模板。科学事实仍必须走带引用的报告校验；确认模板不会直接发布模型提供的自由文本。

## 上下文与记忆

每次主要研究／报告模型请求重新编译输入：当前完整要求、所有历史用户约束、预算内最近完整轮次、选定产物和相关记忆。超过必需约束预算时明确失败，不静默截掉否定或纠正。论文正文留在证据库，模型通过有界目录与原文窗口读取；历史助手文字、记忆和摘要均不能代替论文原文证据。

检查点可从原消息重建。调用清单保存上下文 epoch、消息和来源哈希、记忆版本、产物 HEAD、最终应用请求包哈希与 UTF-8 字节数；不复制原始推理。成功提交在同一事务中复核租约和依赖，防止撤销记忆、修订报告或删除会话后仍发布旧结果。

记忆有 global/topic/conversation 三种作用域，以及 candidate/active/conflicted/superseded/revoked/expired 状态。全局只接收明确声明的偏好；研究资产需要可校验的来源。修订生成新版本，撤销使用 expected_revision 防止覆盖并发修改。被更正产物的派生记忆失效；历史产物可以显式查看，但不会作为当前研究记忆自动召回。旧 `/api/memories` 与新版本化偏好保持一致，撤销后不会被被动导入复活。

当前召回使用词项相关性；检查点完整保留用户文本，尚无语义压缩、自动决策／待办抽取或 FTS／向量索引。对话累计约束最终可能超过预算，需要缩小范围或建立新会话。这不是无限上下文。

主要研究／报告调用按逻辑 exchange 记录 started/completed/unknown_usage，租约接管会把上个 attempt 未返回的请求标为未知，已返回 token 幂等累计。供应商内部 HTTP 重试和未知请求的实际计费无法推算。可选语义辅助评审仍使用既有轮次／token 预算记录，尚未纳入逐 exchange 清单；不能把主链路清单理解为完整供应商账单。

## 配置与迁移

无需修改现有 `.env` 就会默认启用会话；以下为 `.env.example` 中的可选配置：

```dotenv
OPENTHESIS_CONVERSATIONS_ENABLED=true
OPENTHESIS_CONTEXT_CONVERSATION_BYTES=6000
OPENTHESIS_CONTEXT_REPORT_BYTES=6000
OPENTHESIS_CONTEXT_REPORT_WINDOW_BYTES=1200
```

这些是会话块、收尾上下文和单页收尾窗口配额。总请求仍受 `OPENTHESIS_CONTEXT_MAX_INPUT_BYTES=48000`、工作状态与输出预留共同限制；UTF-8 字节是保守估算，尚无供应商精确 tokenizer。48,000 字节是应用限制，不是模型标称容量。提高单项配置不代表模型将实际接收那么多历史。

SQLite 本地启动通过现有初始化创建新增表；PostgreSQL 需先备份再迁移：

```bash
cd /Volumes/Work/github/OpenThesis
.venv/bin/alembic upgrade head
.venv/bin/python -m openthesis serve
```

新迁移为 `0003_conversations.py`，包含会话、消息、轮次、公开事件、记忆版本与链接、检查点和调用清单。关掉 feature 后网页回到旧任务流程，不会删除数据。现有表缺少 Alembic 版本记录时应先核对实际 schema，不要直接 stamp 或删除表。

## HTTP 入口

创建会话和提交消息：

```bash
curl -fsS -X POST http://127.0.0.1:8000/api/conversations \
  -H 'Content-Type: application/json' -d '{"title":"论文方法核对"}'
# 将返回的 id 替换到下方；同一消息重发必须复用 idempotency_key。
curl -fsS -X POST http://127.0.0.1:8000/api/conversations/会话ID/messages \
  -H 'Content-Type: application/json' \
  -d '{"content":"请核对论文的实验条件","idempotency_key":"question-1"}'
```

| 接口 | 用途 |
| --- | --- |
| `GET /api/conversations/{id}` | 消息／轮次／任务快照及事件游标 |
| `GET /api/conversations/{id}/messages?after=0&limit=200` | 按消息 seq 分页，最多 200 条 |
| `GET /api/conversations/{id}/stream?after=0` | 持续 SSE；支持 Last-Event-ID；游标失效要求重新加载快照 |
| `POST /api/conversations/{id}/turns/{turn_id}/cancel` | 取消指定轮次 |
| `POST /api/conversations/{id}/archive`、`/restore` | 归档／恢复会话 |
| `DELETE /api/conversations/{id}` | 删除覆盖层及派生失效 |
| `GET/POST /api/longterm-memories` | 查询／明确写入版本化记忆 |
| `PATCH /api/longterm-memories/{id}` | 带 expected_revision 修订 |
| `POST /api/longterm-memories/{id}/revoke` | 带 expected_revision 撤销 |

具体 JSON schema 以本地 `/openapi.json` 为准。`artifact_ref` 可含 `task_id/revision/claim_id/payload_hash`；旧无版本报告使用 `report_hash`。`source_policy` 为 `existing` 或 `allow_new`。已有后续轮次时，不能重写旧轮次历史，需用新消息重新研究。

删除会话会取消任务、清除会话正文及派生上下文、撤销依赖记忆，并让旧任务／报告／证据 API 返回不存在。不可变原件和历史工作区行目前由删除覆盖层隔离，物理文件与行的垃圾回收尚未实现；导出、备份和供应商留存也不会自动删除，不能承诺物理彻底擦除。

## 本地验收

```bash
cd /Volumes/Work/github/OpenThesis
.venv/bin/pytest -q
.venv/bin/ruff check src tests scripts alembic
.venv/bin/ruff format --check src tests scripts alembic
node --check src/openthesis/web/app.js
.venv/bin/python scripts/check_workspace_migration.py
.venv/bin/python scripts/check_conversation_browser.py
.venv/bin/python scripts/check_conversation_browser.py --width 390
```

浏览器脚本需要本机 Google Chrome，使用临时独立 profile 和本地 API/SSE 夹具。测试包含实际 SDK Runner 与脚本化模型，不等于真实模型质量。SQLite 迁移已实测，PostgreSQL 仅离线 DDL 编译；真实数据库并发、完整多轮真实模型与人工评测见[验收记录](reviews/2026-12-03-continuous-conversations.md)。
