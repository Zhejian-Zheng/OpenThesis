# 初始代码独立审查与修复记录

## 审查范围与方法

审查模型：`gpt-6.2-astra`，推理强度 `xhigh`，使用独立上下文，按用户明确要求执行。审查者只读，没有修改源码、Git HEAD 或索引，也没有派生其他审查者。

审查对象为 `codex/research-agent-mvp` 工作区的完整初始实现。基线提交为 `b8429e19c9807feedcfefef21bf4db6ed3aa7a44`；源码尚未提交，因此审查包含新建、未跟踪的实际文件，而不是只读取空的提交差异。

审查结论：演示版可运行；发现 7 项 Important，应修复后交付真实研究初始版。未发现 Critical。审查者独立运行当时测试为 24 passed。下表为主 Agent 随后完成的修复及回归；修复后未另行声称完成第二次独立模型复审。

## Important：全部已修复

| 编号 | 原始发现与影响 | 修复 | 主要验证 |
| --- | --- | --- | --- |
| I1 | SDK 同轮并行读取可突破篇数上限，重复论文可创建多个 Dify 文档；并行搜索也有候选准入竞态 | 全文与入库关键区使用任务内锁，锁内重读状态；候选登记单独加锁；模型并行关闭只作辅助 | `test_parallel_read_tools_respect_paper_limit_and_import_once`，先观察两篇越过一篇上限的失败，再修复为一次下载、一次入库 |
| I2 | 旧租约执行者可覆盖最终 PDF，或清理另一执行者的 `.part` | 每次下载使用唯一临时文件，原子首次发布；既有文件内容不同则报冲突，不覆盖 | `test_download_never_overwrites_a_published_snapshot`，失败后修复通过 |
| I3 | 自动恢复重置次数、模型轮次、时间和用量 | 在租约事务中预约工具与模型额度，保存已报告 token；首次领取持久化截止时间；自动接管继承，人工重试开启新周期并保留原文 | `test_automatic_resume_keeps_spent_tool_budget`、`test_model_request_budget_is_reserved_before_recovered_calls`、`test_recovered_task_cannot_restart_an_expired_wall_budget`、`test_manual_retry_starts_new_budget_but_keeps_original_evidence` |
| I4 | Dify 正常返回空数组时漏掉本地原文，已恢复的 paused 文档也无法继续 | 对未完成索引或无可映射命中的资料做本地补查、去重并记录降级；已有文档和 batch 时可再次 GET 状态，结果不确定的创建仍不盲目重发 | `test_empty_dify_results_still_search_unindexed_originals_and_resume_paused`，失败后修复通过 |
| I5 | PDF 仅有 CPU/墙钟限制，正文长度检查无法约束解析峰值内存 | macOS/Linux 父进程用 psutil 监测子进程 RSS，超限回收；Linux 额外设置地址空间限制；保留 CPU、时间和文本上限 | `test_pdf_parser_stops_child_when_rss_exceeds_budget` 和正常 PDF 解析测试；本机 macOS ARM64 实测。RSS 为采样守卫，不能描述为 macOS 内核硬上限 |
| I6 | 本机服务信任任意 Host，请求来源比较缺乏可信锚点 | 所有路由启用 localhost/127.0.0.1 Host 白名单，保留跨站写拒绝 | `test_untrusted_host_is_rejected_for_reads_and_writes`，失败后修复通过 |
| I7 | 空白来源、缺失哈希的记录可通过引用校验 | 校验时要求去空白后来源非空、哈希存在且与原文一致；正常数据由保存流程计算哈希 | `test_blank_source_and_missing_hash_fail_closed`，失败后修复通过 |

I3 的工具预算回归先观察到恢复后产生 6 次证据读取（额度应为 3 次），修复后仅记录 3 次。模型预约发生在真实 SDK 的 `on_llm_start`，用量回写发生在 `on_llm_end`；脚本化模型测试验证重入执行时第二个模型没有被调用。

## 其他发现与处理

- Swagger UI 被全局 CSP 阻止：为文档入口提供专属 nonce 策略，工作台保留严格策略；OpenAPI JSON 在本地可读。外部 UI 资源仍依赖 CDN。回归 `test_api_documentation_has_an_executable_content_policy`。
- 完成任务反复下载全部原文、事件只读前 200 条：先查询任务版本，稳定版本跳过详情请求；事件采用 `after` 游标分页；先读任务状态再读取详情，避免终态版本缓存了较早的证据快照。已通过 JavaScript 语法与本地 HTTP 检查，未声称浏览器自动化验收。
- Dify 相同文字对应多页：要求匹配位置唯一，无法唯一定位时跳过该候选；可由本地检索返回原页。回归 `test_repeated_source_text_does_not_invent_one_page_location`。
- 无密钥时创建与重试行为不一致：二者共用就绪检查，在重新排队前返回 503。回归 `test_live_retry_requires_the_same_readiness_as_creation`，失败后修复通过。

## 独立审查已核对、未列为缺陷的事项

- 取消与完成的数据库竞争有事务保护，旧执行者不能覆盖终态；正常关闭保留租约、到期后恢复符合已记录行为。
- Dify 使用 batch 查询索引状态，并按文档 ID 取值；结果不确定时拒绝盲目重发创建请求合理。
- arXiv Atom PDF 链接识别、逐跳白名单和本地文件名派生符合当前边界。
- OCR、复杂表格结构化、跨任务 Dify 管理、Supabase Storage、语义记忆、多用户授权为已明确的后续范围；语义蕴含和实验可比性仍需要研究质量评测，不能用本次引用结构检查代替。
- 真实 OpenAI、Dify 和 Supabase 没有在本轮连接；脚本模型、MockTransport、SQLite 和离线 Postgres DDL 只能证明各自覆盖的控制流与契约。

## 最终验证记录

主 Agent 修复后运行：36 个 pytest 用例通过；ruff lint 与 format、JavaScript 语法检查通过。真实本机 HTTP 演示链路已验证安装入口、health、创建任务、worker、原文证据、报告与网页；SQLite Alembic 升级/差异检查与 Postgres 离线 DDL 另行验证。

可复现命令见仓库 README。后续真实服务验收应使用账户可用的模型、目标 Dify 版本、Supabase 连接以及带人工证据标注的代表性论文。
