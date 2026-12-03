# 科研工作台使用说明

本地单用户工作台面向少量论文的贡献、实验条件与证据核对。网页新任务默认请求结构化阅读和模型语义提示；原 API 请求默认保持旧报告模式。

## 研究、核查与复用

1. 输入问题和论文链接/PDF，可填写最多6个子问题。原文入库保存，模型收到分页目录和有限原文窗口。
2. 在“阅读卡 / 实验条件 / 判断”间切换。未提取、未报告、不可用、冲突分别显示；“未提取”不代表作者未报告。解析页数、提供片段与候选回答均不等于模型理解。
3. 每条事实关联任务内稳定的主张 ID，引用定位冻结页的 Unicode 字符区间。“回到原文”打开对应证据。模型语义提示包括支持、部分支持、未支持、矛盾、不确定，不构成人工认可。
4. “我已核对 / 指出问题”要求显式填写核查者、范围和理由。更正文本或引用会产生新版本，旧版本和旧审核保留；相关实验/比较需复核，原排名撤去。并发提交冲突返回409并重新加载最新版本。
5. “补查证据”创建独立子任务，默认仅用父版本的冻结原文，开启表单列出的新预算。补证结果不自动合并回父版本。API 可显式申请新来源；网页入口保持冻结范围。
6. 专题固定引用某个任务版本。后续版本发布时提示“依据更新”，旧引用不改变。历史版本只读，可分别导出 Markdown；重试期间仍能查看上次发布版本及本次草稿。

缺乏可支持事实时，`decision=insufficient_evidence`、`claims=[]`、`coverage=limited`，并给出 `abstention_reason`。这不是执行失败，也不是对该拒答是否合理的自动证明。

## API 与部署

新任务的可选字段：`structured_reading`、`subquestions`、`semantic_review`、`source_scope`。最后一个为 `open` 或 `frozen`；普通任务默认为 `open`。模型语义提示共享任务的模型请求、时间与 token 观察计数，没有额外无限预算。预算不足或审核失败时明确记录状态。

工作台 API：

- `GET /api/tasks/{id}/workspace`、`/workspace/versions`、`/workspace/versions/{revision}`。
- `POST /api/tasks/{id}/workspace/review`：`expected_revision`、`claim_id`、`reviewer`、`decision`、`reason`、`checked_scope`；`corrected` 还需更正文本或引用。
- `POST /api/tasks/{id}/workspace/followups`：版本、主张、问题及显式预算。默认冻结材料。
- `GET/POST /api/topics`、`GET /api/topics/{id}`、`POST /api/topics/{id}/items`，专题项绑定 `task_id` 和 `revision`。
- `GET /api/tasks/{id}/report.md?revision=1` 导出指定冻结版本；省略版本取当前版本，旧报告仍可导出。

SQLite 在服务启动时创建缺少的表。PostgreSQL 通过既有 Alembic 机制升级到 `0002`；该版本增加5张工作台/专题/补证表，不包含公网身份认证。请先使用下方隔离迁移检查验证；真实 PostgreSQL/Supabase 联调尚未执行。

## 当前模型和上下文

2026-12-02 本地非秘密配置为 `deepseek-flash`。官方模型页标注约1M token上下文；项目仍采用更保守的48,000字节序列化输入上限、12,000字节工作状态、8,000字节单工具结果、64,000 token窗口预算、5,000 token输出和4,096 token协议预留。字节不是token；48KB包含指令、schema、工作状态、工具交换和原文，而非纯正文容量。本轮未修改 `.env` 或扩大预算。[DeepSeek模型页](https://api-docs.deepseek.com/quick_start/pricing/)

报告阶段根据持久化证据重新构造输入，不沿用旧工具调用历史；目录和收尾引用按论文均衡采样，避免第一篇长论文挤掉其他来源。仍需分页读取方法、结果与附录，不能把采样当全文阅读。

## 真实材料和双人评测

计划 `evals/research-reading-plan.json` 固定10篇公开论文、5组15题。准备过程保存精确版本PDF、页文本/哈希、解析器版本、suite和未审核gold模板；权利与附件核查仍为unknown/unverified。公开可下载不等于允许用于训练或再分发。

以下命令不调用模型，输出目录必须在源码仓库外且尚不存在：

```bash
.venv/bin/python -m openthesis evaluation-materials validate --plan evals/research-reading-plan.json
.venv/bin/python -m openthesis evaluation-materials prepare \
  --plan evals/research-reading-plan.json --output /private/tmp/openthesis-reading-pilot-new
.venv/bin/python -m openthesis benchmark validate \
  --suite /private/tmp/openthesis-reading-pilot-new/suite.json
```

本轮已准备的目录是 `/private/tmp/openthesis-real-reading-2026-12-02-live`，属于临时文件；可按命令重新生成，或由操作者归档到自己的长期评测目录。材料清单保存在仓库验收记录中。gold和人审文件独立于生产检索，不自动作为知识库或训练数据。

正式配对评测使用既有 `benchmark run`。**该命令调用模型并可能计费**；先确认共享材料视图和上下文预算。全部全文直接输入可能超过当前48KB，应明确冻结相同的代表页视图，或单独评估更大预算。不得只缩减direct材料、丢弃失败输出或把本轮结构化烟测当成配对质量成绩。

得到 `run.json` 后，生成逐主张双人评分模板：

```bash
.venv/bin/python -m openthesis evaluation-materials template \
  --run /private/tmp/run.json --output /private/tmp/atomic-reviews-new.json
# 两位独立研究者填写，分歧由第三人仲裁；不得由模型代填身份或结论。
.venv/bin/python -m openthesis evaluation-materials score \
  --run /private/tmp/run.json --reviews /private/tmp/atomic-reviews-new.json \
  --output /private/tmp/atomic-score-new.json
```

评分绑定run、suite、输出和原子主张指纹，要求两个不同的声明身份、审核时间与范围，保留分歧和未审核分母。它是本地人工记录系统，不认证真人身份。正式质量试点和训练权利批准尚未完成。

## 本地工程验证

```bash
.venv/bin/pytest -q
.venv/bin/ruff check src tests scripts/check_workspace_*.py alembic
.venv/bin/ruff format --check src tests scripts/check_workspace_*.py alembic
node --check src/openthesis/web/app.js
.venv/bin/python scripts/check_workspace_migration.py
.venv/bin/python scripts/check_workspace_browser.py
.venv/bin/python scripts/check_workspace_browser.py --width 390
```

浏览器脚本需要本机Chrome和当前开发环境的websockets，使用临时浏览器资料和模拟API，不访问真实账号。迁移脚本在临时工作目录中使用正确的 `OPENTHESIS_DATABASE_URL`，验证SQLite升级/降级/再升级并离线编译PostgreSQL DDL。

显式真实模型烟测入口为 `scripts/check_workspace_live.py --suite ... --output ...`，最多两篇、6轮模型请求、8次工具调用、180秒，写独立临时数据库。运行将调用已配置模型；输出只作为执行证据，不产生人工质量分数。

数据审核与训练衔接见[微调准备说明](fine-tuning-preparation.md)。基座、硬件、允许训练的数据和独立评测门槛确定后，才进入权重训练。
