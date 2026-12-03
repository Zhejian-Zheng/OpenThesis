# 科研工作台能力补齐实施计划

**Goal:** 在本地单用户工作台中补齐结构化阅读/比较、证据不足拒答、逐条纠正与版本、专题复用、研究覆盖状态和真实评测材料入口。

**Spec:** `docs/superpowers/specs/2026-11-30-evidence-reading-workspace-design.md` 与本会话已确认的缺口清单。用户授权实施；基座/硬件仍未选择，人工审核结果不能由代码代造。

**Architecture:** 旧 Report 和引用守卫兼容，新增 typed `workspace` 产物与独立的版本/专题表。引擎提供可选结构化草稿和研究覆盖记录；worker 在租约保护事务中发布 Report 与产物。网页通过版本 API 读取/纠正，评测资料与生产检索隔离。

## 约束

- 不删除现有注释/配置，不切换用户模型，不修改 `.env`；保留工作区已有未提交改动。
- 缺失字段有原因；事实字段引用已校验 Claim，不另编一套证据定位。
- 比较的关键条件缺失/冲突时阻止无条件排名；字符串相等不能证明实验可比。
- 版本发布采用 expected_revision；修改或补证不能静默覆盖旧版与旧审核。
- 人工审核必须显式记录人、范围、时间与版本；模型判断与人工确认分开。
- 用户已明确本地单用户场景；本轮不扩成公网多租户平台或在未知硬件上启动训练。
- 测试先 RED 后 GREEN；真实论文和调用结果与人工金标准分别标记。

## Task A：结构化产物与版本/专题 API

Files: 新增 `workspace.py`、`workspace_storage.py`、`workspace_api.py`、`alembic/versions/0002_workspace.py` 与对应测试。独占这些文件，不修改旧 storage/api/engine/web。

接口：

- `workspace.ReadingDraft`：Pydantic 模型，阅读卡与实验/比较草稿通过 report claim index 关联事实，schema 必须对模型结构化输出友好。
- `workspace.build_workspace(report, evidence, reading=None, plan=None) -> dict`：校验来源和索引，生成自包含产物 payload（含 Report、冻结 Evidence、稳定任务内 claim IDs、阅读卡/比较/覆盖状态、审核记录），未知字段不推断事实。
- `workspace_storage.publish_in_session(session, task_id, payload, reason='research')`：在根 agent 的 `Repository.finish` 既有事务/租约检查内写不可变版本并更新 HEAD；metadata 为 revision/parent/hash。
- `workspace_api.register_workspace_routes(app)`：使用 app.state.repo，GET `/api/tasks/{id}/workspace`，GET `/api/tasks/{id}/workspace/versions`，GET `/api/tasks/{id}/workspace/versions/{revision}`；POST `/api/tasks/{id}/workspace/review` 显式 expected_revision/claim_id/reviewer/decision/reason、可选更正 statement/citations；GET/POST `/api/topics`，GET `/api/topics/{id}`，POST `/api/topics/{id}/items` 绑定 task_id/revision。所有写入检测版本和任务状态，不自动伪造审核。
- 可选补证 POST `/api/tasks/{id}/workspace/followups`：expected_revision、claim_id、question、max_turns/max_tool_calls/timeout_seconds、allow_new_sources=false。默认复制冻结论文/证据到新任务并设置 request.source_scope='frozen'；任务创建和预装资料须原子，不能先排队后补证据。需要新来源时明确新预算/范围。输出 child task 与 parent revision 绑定，不自动合并无审核结果。

- [x] 先测试无依据字段、越界/错论文引用、缺失/不同关键条件、旧报告兼容。
- [x] 实现稳定索引、阅读卡/实验/比较与缺失状态；旧报告只显示确知内容。
- [x] 实现版本 CAS、并发冲突、历史读取、审核失效和专题固定版本引用。
- [x] 实现本地 API 和 Postgres 迁移；补证只使用已冻结资料，明确关联旧版本。
- [x] 目标测试和 CLI/API 夹具通过，交根 agent 集成。

## Task B：网页阅读/比较/纠正/专题视图

Files: `web/app.js`、`web/style.css`、`web/index.html` 与针对网页行为的测试/脚本。

- [x] 保留原生前端与现有学术视觉；读取 workspace（404 回退旧报告），显示阅读卡、实验条件、判断、缺口和版本。
- [x] 每条 Claim 可回原文、明确人工核对、纠正、补证；提交 reviewer/reason/expected_revision，409 重新加载，异步返回不可写错任务。
- [x] 保留旧版报告；新版本修改后标出需要复核的比较/依赖项。
- [x] 支持专题创建、加入固定版本、查看历史引用与“依据更新”状态。
- [x] 新研究请求发送 structured_reading=true；增加子问题输入（可选），预算和缺口显示不换算成阅读百分比。
- [x] DOM/API 合成测试、JS 语法和桌面/移动布局检查。不得把模型语义状态写成人工已审核。

## Task C：真实评测资料准备与细粒度审核

Files: 新增 `evaluation_materials.py`、`evaluation_materials_cli.py`、`evals/research-reading-plan.json`、测试与独立说明；不修改生产引擎/网页/benchmark 既有文件。

- [x] 提供10篇公开 CS/ML Agent/检索论文、5组15问题的选材 manifest，逐一核对官方来源与版本，不伪造论文。
- [x] 显式命令下载/解析并冻结原件、页文本/哈希/解析器版本；支持已下载材料重用，有网络/解析失败安全记录。
- [x] 生成现有 FrozenSuite 可读的材料包与独立、尚未审核的 gold/双人原子主张评分模板；标准答案不进入生产检索。
- [x] 提供两位独立审核者及仲裁绑定入口/检验，统计原子事实支持、条件、遗漏、拒答与严重错误，缺审核不得作通过。
- [x] 使用既有基准 runner 做离线测试；实际模型试跑由根 agent 以有界预算进行，不自动跑大规模训练。

## Task Root：拒答、引擎计划、发布与集成

- [x] 先为 `Report.decision`/`ReportDraft.decision` 写失败测试：answer 必须有主张；insufficient_evidence 必须无主张、有理由、limited。
- [x] 物化与摘要支持纯拒答，不降低有结论时的原文守卫；worker 展示 partial 结果而非伪造主张。
- [x] ReportDraft 可选 `reading: ReadingDraft`，request 新增 structured_reading、subquestions、source_scope（默认兼容旧请求）；引擎提示/schema/预算与捕获同步。
- [x] 持久化子问题、证据目录和已提供窗口的覆盖状态，向模型提供有界工作计划；语义审核状态保留 unreviewed/模型评估，与人审分开。
- [x] Worker 构造 workspace payload；Repository.finish 在当前事务内调用 publish_in_session；注册新 API/CLI。
- [x] 迁移兼容、训练/benchmark 对拒答兼容、端到端 API/网页验证、全量测试与根 agent 代码复核。独立子 agent 因额度中断，未宣称其完成审查。
- [x] 在模型配置/网络可用时做有界真实试跑，报告实际结果；人工评审、完整试点和 GPU 训练分别列状态，不冒充已完成。

## 交付边界

本轮最终报告逐项区分：工程已完成、真实服务已测、已冻结材料、待人工审核、待选基座/硬件。文件式训练数据撤回的既有限制不改称已彻底解决；公网认证/计费/托管部署沿用独立上线设计，不能将本地工具直接宣传为公网可用。

## 2026-12-02 实施结果

工程、浏览器、隔离迁移及两篇真实论文的结构化链路已验收，记录见 `docs/reviews/2026-12-02-research-workspace.md`。10篇材料/15题已冻结，gold与双人评分仍待真人填写；完整质量试点、真实PostgreSQL联调及GPU训练未执行。
