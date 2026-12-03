# 科研工作台补齐与验收

日期：2026-12-02（Asia/Shanghai）。范围为本地单用户Agent的准备与阅读工作台工程。保留工作区既有修改，未选择训练基座/硬件、未启动权重训练、未更改 `.env`。

## 已实施

| 能力 | 实现与边界 |
| --- | --- |
| 结构化阅读 | 阅读卡、实验条件、条件比较通过已校验主张索引引用事实；缺失与冲突显式表示，来源不符或越界拒绝发布 |
| 证据不足 | Report/草稿支持纯拒答，无需伪造一条事实；回答仍必须有主张及有效引用 |
| 研究覆盖 | 子问题、提供窗口、候选回答与缺口持久化；不输出理解百分比或自动事实正确率 |
| 模型语义提示 | 独立模型请求共享任务预算；检查数量、条件和支持，截断引用的正向评价降为不确定；结果从不冒充人工认可 |
| 版本与纠正 | Worker在租约事务内发布报告及不可变工作台版本；人审显式身份/范围/理由及expected_revision；纠正同步更新摘要/引用绑定，旧审核失效，相关比较撤去旧排名 |
| 冻结补证 | 原子创建带新预算的子任务并复制父版本材料，默认禁止新来源，不自动改写父版本 |
| 专题复用 | 专题项固定版本/哈希；HEAD变化提示依据更新，历史版本及其导出保持不变 |
| 网页 | 阅读/实验/判断视图、回原文、核查、更正、补证、专题、版本；旧报告回退，409重载，异步防串任务，重试保留旧产物 |
| 真实评测准备 | 10篇固定版本PDF、5组15题、页文本/哈希/解析器、未审核gold模板；双人原子评分与第三人仲裁入口 |
| 向后兼容 | 旧捕获按原序列化报告验哈希；旧答案基准指纹及人工审核绑定稳定；新增默认值不使未改动的旧训练批准失效，非默认行为变化仍使审核失效 |

主要文件：`domain.py`、`research/{reporting,planning,engine,context}.py`、`semantic.py`、`workspace*.py`、`storage.py`、`worker.py`、`api.py`、`web/`、`evaluation_materials*.py`、`training.py`、`benchmark.py`、`alembic/versions/0002_workspace.py`。测试与脚本见[使用说明](../research-workspace.md)。

## 验证与实测

- 全量pytest：302项通过，详见[原始日志](../validation/2026-12-02-workspace-tests.txt)。Ruff检查/格式、JS语法与diff空白检查通过。
- 真实Chrome与模拟API：桌面1440×1000、移动390×1000各10项场景通过，包含历史版本、人工核查字段、固定专题、补证新预算、冲突刷新、晚返回防串任务、旧报告/拒答、重试保留旧产物。分别见[桌面记录](../validation/2026-12-02-workspace-browser.json)、[移动记录](../validation/2026-12-02-workspace-browser-mobile.json)。这不是生产模型端到端浏览器质量评分。
- 隔离SQLite迁移upgrade/downgrade/upgrade与外键检查通过；PostgreSQL DDL离线编译通过，未连接真实PostgreSQL。[迁移记录](../validation/2026-12-02-workspace-migration.json)
- 真实公开材料准备：10/10论文、15/15问题就绪，总计172页解析文本。原件/页文本位于 `/private/tmp/openthesis-real-reading-2026-12-02-live`；该目录临时，需操作者长期归档或按CLI重建。[完整清单](../validation/2026-12-02-research-reading-materials.json)
- 本地8000服务已启动新版，OpenAPI新字段/工作台路由、专题API、旧报告导出和子问题表单检查通过，无排队/运行中任务，无新增模型调用。[HTTP记录](../validation/2026-12-02-workspace-http.json)

### 真实模型烟测

同一现有 `deepseek-flash`、48,000字节输入限制，冻结ReAct v3与Reflexion v4全部52页，6次模型请求/8次工具调用/180秒上限，在独立临时数据库运行。

早期3次调试运行均被报告schema检查拦截，未发布：输出未遵循JSON，单纯增加格式指令仍不足。随后将收尾/修复输入改为持久化状态与已暴露引用窗口，不携带旧工具调用历史。第4次成功发布纯拒答，同时暴露目录与引用片段偏向第一篇论文的问题。新增先失败的回归后，对目录做跨论文采样，收尾提供各论文首页片段并保留研究窗口。

最终第5次运行：4条主张、2张阅读卡、2组实验条件、1项比较；0引用错误，两个子问题均为候选回答；5次模型请求、5次工具调用、29,983观察token、输入峰值25,090字节、0修复。模型提示3条支持、1条部分支持。人工状态仍为unreviewed。[最终记录](../validation/2026-12-02-workspace-live-balanced.json)

前4次记录也保留：[初次失败](../validation/2026-12-02-workspace-live.json)、[安全字段诊断](../validation/2026-12-02-workspace-live-diagnostic.json)、[格式指令复测](../validation/2026-12-02-workspace-live-json.json)、[拒答结果](../validation/2026-12-02-workspace-live-final.json)。5次调试运行合计200,024观察token；这些是排障执行记录，不是正式评测分母或准确率。本轮未运行完整30输出的agent/direct配对试点，也未填造任何人审结论。

### 迁移验证中的失误

最初脚本误用了 `DATABASE_URL`，项目实际前缀为 `OPENTHESIS_`，因此连接到本地配置库；在0001首次创建已存在的 `research_tasks` 时即失败。原研究表未替换或删除，3条历史任务保留、完整性检查ok，无工作台表被该失败迁移创建。库中存在空 `alembic_version` 元数据表，可能由此次尝试创建；没有擅自删除无法确认历史的空表。脚本已改成临时工作目录、绝对Alembic配置路径和正确变量，之后全部隔离迁移验证通过。新版服务随后通过正常SQLite初始化补齐工作台表。

## 仍需外部证据的事项

工程入口完成不代表研究准确率达标。尚需两位独立研究者填写gold/原子评分与必要仲裁、核实训练/再分发用途权利、执行共享材料视图和同预算的完整配对试点。全文direct输入可能超过当前48KB，必须在实验前明确共同视图或预算，不能只缩减某一策略、删掉失败样本。

正式微调还需选定可训练基座、硬件、训练方案与推理兼容契约，再在独立训练环境执行并通过冻结测试集。公网身份/租户/计费及真实Supabase联调不在本地工作台交付内。子agent因额度中断未完成最后独立审查；本轮最终代码复核和验证由根agent完成，不宣称独立评审通过。

当前模型标称约1M token，而项目实际为48KB序列化输入；本轮未扩容。模型官方容量与接口资料见[DeepSeek模型页](https://api-docs.deepseek.com/quick_start/pricing/)、[Responses API](https://api-docs.deepseek.com/api/create-response/)。
