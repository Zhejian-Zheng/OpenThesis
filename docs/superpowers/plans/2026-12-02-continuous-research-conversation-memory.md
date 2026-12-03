# 连续科研会话与记忆实施计划

> **For agentic workers:** Use isolated file ownership for independent components; root integrates shared call sites and performs final review. 用户已明确要求“开始实施代码”，直接执行，不再重复设计或执行方式审批。

**Goal:** 报告后可在原会话持续追问，默认显示简短研究说明，加入可审计上下文检查点与有来源、可撤销的长期记忆。

**Architecture:** 应用数据库保存Conversation/Message/Turn；现有Task承担每轮执行。会话存储、上下文/记忆和网页按明确接口独立开发，根agent修改既有Worker、Repository、引擎与迁移并完成集成。

**Tech Stack:** Python/FastAPI/SQLAlchemy、既有Agents SDK、原生JS/CSS、SQLite与PostgreSQL Alembic。

**Spec:** `docs/superpowers/specs/2026-12-02-continuous-research-conversation-memory-design.md`

## Global Constraints

- 保留当前工作区未提交变更；不修改 `.env`，不运行GPU训练或自动填造人审。
- Python加类型，保持现有命名风格与目录；不为新功能替换框架。
- 旧Task/报告/引用与训练审核继续兼容；所有科学事实继续通过Report/Citation守卫。
- 会话、轮次、产物分开；每轮预算独立且实际使用可追溯。空闲会话不调用模型。
- 测试先RED后GREEN；基线测试、合成集成、真实模型与人工质量分别标记。
- 本工作区含用户已有脏修改且.git只读，在当前工作区按文件隔离，不提交或覆盖已有工作。

## Review Focus

- 两个Worker领取同一会话：最早轮次单活跃，过期租约可接管，后续轮次不得提前读取未完成结果。
- 重试POST/取消/服务崩溃：一个用户消息、一份正式回复，旧attempt草稿不能覆盖新稿。
- 老版本“第二条”和同名e1：固定task/revision/claim与任务内证据，歧义需澄清。
- 记忆修订/撤销并发生成：权威revision/状态终检阻止过期结果提交，不依赖异步通知及时。
- 长输入与源内注入：必需约束超限明确失败，不静默裁掉否定/纠正，不将来源文本升级成指令。

## Task A：会话数据、API和事件（独占新conversation*.py及其测试）

**Files:** Create `conversation.py`, `conversation_store.py`, `conversation_api.py`, `tests/test_conversation*.py`。

**Interfaces:**
- `register_conversation_routes(app)` 使用app.state.repo/settings；路由同spec第13节。
- `POST /api/conversations` 接收 `{title?,topic_id?,task_id?}`；返回conversation对象，导入旧Task幂等。
- `POST /api/conversations/{id}/messages` 接收 `{content,idempotency_key,request?:ResearchRequest,artifact_ref?,source_policy:'existing'|'allow_new'}`。request.topic须与content一致。返回 `{message,turn,task}`。
- `GET /api/conversations` 返回 `{conversations:[]}`；GET详情返回 `{conversation,messages,turns,event_cursor}`；消息分页返回相同快照形状。`GET /stream?after`发送`conversation_event`，不因单Task完成关闭。
- 事件 `{id,conversation_id,turn_id,task_id,attempt,kind,payload,created_at}`；kind为`message_accepted/research_update/report_start/answer_delta/turn_finished/turn_failed/memory_changed`；payload包含text/stream_id/message/artifact_ref等必要字段。
- `claim_task(repo,owner,seconds,*,now=None,mode=None)->dict|None` 保留旧Task领取，额外做会话顺序/active指针与锁。
- `lock_for_task(session,task_id)->None`：Conversation→Task锁顺序的入口；旧Task无操作。
- `record_event(session,task_id,kind,message)->None`：原EventRow及公开outbox同事务，原事件id唯一映射；public说明调用根agent提供的`progress.public_update(kind,message)->str|None`。
- `finish_in_session(session,task_id,status,report,usage,workspace_ref=None)->dict|None`：正式消息、Turn、active指针和完成事件同事务，返回assistant消息（含conversation_id）供根agent更新检查点。usage可含`conversation_reply:{kind,text}`用于无科学主张的澄清/确认。
- `task_context(repo,task_id)->dict|None` 返回会话id、当前user消息、按已完成Turn重组的history、topic_id、context_epoch、artifact_ref；上下文服务消费此接口。不得加载未来排队用户消息。

- [x] 写并观察RED：幂等、串行两Worker、冻结补证、固定版本、重连、取消与导入。
- [x] 实现typed领域模型和原子存储/API；首轮输入使用既有validate_inputs，随访复制/绑定选定冻结证据，来源授权不暗中扩大。
- [x] 目标测试与Ruff通过；供根agent集成。对现有storage/api/worker/web均不直接编辑。

## Task B：上下文与长期记忆（独占新longterm/context_compiler模块及测试）

**Files:** Create `longterm.py`, `memory_api.py`, `research/context_compiler.py`, `tests/test_longterm.py`, `tests/test_context_compiler.py`。

**Interfaces:**
- `register_memory_routes(app)` 提供作用域记忆列表、创建/修订/撤销；`/api/longterm-memories`，expected_revision冲突409。
- `compile_context(repo,task_id,request,budget:int)->dict|None` 经`conversation_store.task_context`加载，输出有界conversation/history/checkpoint/memories及manifest引用；新鲜记忆权威SQL过滤、相关性排序、task-scoped源指针。普通Task返回None。
- `validate_in_session(session,task_id)->None` 提交前校验该Task已使用的context_epoch、记忆revision/status和产物依赖；过期抛安全ResearchError。须在根agent的finish事务调用。
- `checkpoint_in_session(session,message:dict)->None` 由正式assistant消息更新确定性有来源检查点，旧稿和机器摘要不升级为事实。
- 使用真实SQL存储版本化memory_items、memory_links、context_checkpoints、context_manifests；旧偏好显式兼容，无自动来源外发。manifest按每次调用记录hash、源版本与计量方式，不复制原始reasoning。
- 工作检查点保留用户原文与完整约束，超限失败；近期完整轮次优先，旧轮次保留原始SQL；语义摘要和历史召回尚未实现；输入预算测量使用现有保守UTF8上界，清楚标注非精确分词。

- [x] 写并观察RED：scope隔离、修订/撤销、旧记忆排除、来源hash、超限、否定/纠正、过期依赖阻止发布。
- [x] 实现SQL版本与召回、检查点/manifest、API及终检；不直接改现有context/storage/worker/API。
- [x] 目标测试、格式通过；报告尚未覆盖的能力，不虚称向量或供应商计数已实现。

## Task C：网页持续对话（独占web目录和新浏览器验收脚本）

**Files:** Modify `web/app.js/index.html/style.css`; Create `scripts/check_conversation_browser.py`。

- [x] 新研究创建Conversation后发送首条消息，沿用已有PDF上传和ResearchRequest字段。
- [x] 按会话展示用户/助手消息与连续简短research_update，详情日志可展开；报告仍使用现有workspaceNode。
- [x] 常驻追问输入框、排队/取消/重试、来源范围控件；绑定正在查看的artifact_ref。旧Task列表可导入会话，不丢旧报告回退。
- [x] 订阅conversation_event，按id/attempt/stream_id去重，终态保持会话，重连/刷新快照恢复；异步防串会话，保留输入与滚动位置。
- [x] 提供记忆查看/撤销入口（新API形状以Task B实际契约同步），不把候选/模型提示显示成人审。
- [x] 浏览器真实DOM/API夹具覆盖10轮、完成后追问、断线去重、并发切换、移动390像素及旧页面兼容；JS语法检查。

## Task Root：集成与完整验收

**Files:** Existing `storage.py`, `worker.py`, `api.py`, `research/engine.py/context.py/reporting.py`, `domain.py/config.py`, migration与集成测试；Create `progress.py`。

- [x] 在写代码前添加公开说明、会话执行、澄清/确认与端到端发布的失败测试。
- [x] Repository.initialize注册新表；claim委托A；_guard先锁Conversation；所有Task事件通过A.record_event；finish在租约事务内做B.validate、workspace发布、A.finish、B.checkpoint；cancel/retry同步Turn且保留预算语义。
- [x] 公开说明只针对实际操作、阶段和已校验候选；每轮12条/2000字上限，原始reasoning不展示或入记忆。
- [x] 引擎识别会话Task并使用会话专用结构化草稿；普通解释仍有Claim守卫，澄清/确认可无Report，通过Outcome可选reply发布；旧Task输出schema保持不变。
- [x] ContextPolicy调用B.compile_context，纳入预算；新增可配置分阶段工作/工具/收尾预算但保留旧默认，未知tokenizer标estimate。
- [x] API注册与feature配置、Alembic0003、旧Task/偏好导入、SQLite与PG离线迁移验证。
- [x] 全量pytest/Ruff/JS、临时数据库HTTP+SDK、桌面/移动浏览器和本地只读HTTP验收；结果已保存。
- [ ] 有界真实模型烟测：自动审批拒绝外发，未执行；待明确授权，不绕过。
- [x] 根agent复核并修复独立审查已发现的问题；更新文档与验收记录，确认空闲后启动新版本地服务，不重跑历史任务。
- [ ] 修复后的完整独立最终复审：子agent额度耗尽，根agent回归通过不替代独立复审。

## 执行记录

用户已批准书面设计并要求开始代码；执行不再等待流程性批准。独立文件组件按parallel-agents技能并行，所有共享调用链由根agent修改。Git提交不在本轮授权要求内且.git只读，保留当前分支与未提交改动。

## 2026-12-03实施结果

本地工程验收已完成，376项pytest通过；持续会话桌面/移动各18项，旧工作台各10项，SQLite迁移和PG离线DDL通过。详见[验收记录](../../reviews/2026-12-03-continuous-conversations.md)。完整设计中的语义压缩/召回、逐供应商精确计量、物理清理、PG真实并发、正式模型与人审评测尚未完成，不能把本计划勾选解释为工业化目标全部达成。
