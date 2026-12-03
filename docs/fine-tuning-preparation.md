# 微调准备工程使用说明

本工具完成候选、审核、用途权利、数据划分、导出和冻结评测。它不启动权重训练，也不自动把模型输出变成人工真值。

## 工业级微调如何与当前项目衔接

通常让业务项目管理数据与评测契约，在独立训练环境执行训练，再将模型产物交给推理服务。训练代码可以放在同一个仓库；训练进程、依赖和算力应与应用服务隔离。独立环境可以是自己的 GPU 机器，不一定是外部云平台。

| 层 | 当前/后续位置 | 产物 |
| --- | --- | --- |
| 研究与数据准备 | 当前 `src/openthesis/`、本地 `data/training/` | 实际输入捕获、候选、审核与证据记录 |
| 冻结评测 | `benchmark` 命令、独立材料和评分文件 | 来源/提示/输出指纹、全部执行结果、人工评分计数 |
| 训练实现 | 基座和硬件选定后，在仓库增加独立训练入口和依赖环境 | 数据转换、训练配置、LoRA/checkpoint、实验 manifest |
| 训练执行 | 独立进程/容器中的 GPU 环境 | 可复现训练结果、显存/时间/费用记录 |
| 推理与接入 | 可支持当前协议的独立模型服务或托管端点 | 基座 + adapter 服务；本项目通过报告模型配置调用 |

用户当前尚未选定训练基座/硬件，因此没有添加未经验证的训练依赖或假定模型 ID。后续建议评估 SFT + LoRA；训练框架可使用 [TRL](https://huggingface.co/docs/trl/sft_trainer) 与 [PEFT](https://huggingface.co/docs/peft/quicktour)。API key 不提供本地权重。平台可用性核对见[官方研究](research/2026-12-01-fine-tuning-official-guidance.md)。

## 1. 本地输入捕获

默认关闭。需要收集未来真实任务时，按 `.env.example` 配置并在适当时间重启自己运行的服务：

```dotenv
OPENTHESIS_TRAINING_CAPTURE_ENABLED=true
OPENTHESIS_TRAINING_CAPTURE_DIR=./data/training/captures
```

开启意味着本地保存实际可见模型输入和冻结证据文本，可能包含论文、问题和显式偏好。不会上传到训练平台。只在 live 任务报告成功保存为 completed/partial 后发布捕获文件；失败、取消、演示任务不生成候选。捕获写盘失败只记录错误类型，不把已经完成的任务改为失败。

捕获含任务请求、校验后的 Report/ReportDraft、实际过滤后的最后一次模型输入、输出 schema、工具契约、来源页文本/哈希/PDF 快照哈希和解析器版本。provider reasoning 记录不保存。旧任务没有实际输入捕获时，不能用事件日志伪造完整轨迹；历史页缺解析器版本时标 unknown，必须核实后才能通过导出门禁。

单文件上限 20 MB，文件位于已忽略的 `data/` 下。不要将真实捕获或金标准提交到公开仓库。

## 2. 先跑无需模型的演示

在仓库根目录、现有 `.venv` 中：

```bash
.venv/bin/python -m openthesis training demo --output data/training/example-candidate.json
.venv/bin/python -m openthesis training validate data/training/example-candidate.json
.venv/bin/python -m openthesis benchmark validate --suite evals/benchmark-example.json
```

第二条预期退出 **1**：合成候选尚未人工审核、训练用途权利未知。它演示门禁，不代表系统已得到真实训练数据。命令创建新文件/目录，已有输出不会覆盖；重复演示时换一个新路径。

## 3. 收集、纠正和审核

收集已成功保存任务的捕获文件：

```bash
.venv/bin/python -m openthesis training collect \
  --capture data/training/captures/实际捕获文件.json \
  --output data/training/candidate-v1.json
```

检查候选全部输入、原文与目标，按 rubric 审核原子事实、证据语义支持、数值/条件、局限和信息不足处理。修改模型目标时，将更正后的 **ReportDraft** 写入独立 JSON，再执行：

```bash
.venv/bin/python -m openthesis training revise data/training/candidate-v1.json \
  --target data/training/corrected-draft.json \
  --output data/training/candidate-v2.json
```

修订保存原版本与修订序号；修改输入、来源、目标、权利、split 或历史会使内容哈希不再匹配旧审核，需要重新审核。原始捕获不能改写成另一任务。需要修正来源/版本等元数据时，先产生修订版本，保留原始历史，再编辑新版本并核验。

审核命令必须由实际审核者完成。先设置真实身份与已核实的用途依据，不要照抄虚构审批：

```bash
: "${REVIEWER:?先填写实际审核人}"
: "${RIGHTS_BASIS:?先填写覆盖论文、用户输入与目标输出的训练用途依据}"
.venv/bin/python -m openthesis training review data/training/candidate-v2.json \
  --reviewer "$REVIEWER" --decision approved --rubric academic-report-v1 \
  --allow-training --rights-basis "$RIGHTS_BASIS" \
  --output data/training/candidate-approved.json
```

`--allow-training` 和再分发权利分开；训练权利不等于允许公开发布全文或数据包。unknown/restricted 不得以“论文公开可读”为由直接放行。`review` 是本地人工声明记录，不能证明操作者真实完成了语义审核；机械校验也不能替代人工判断。

当前 ReportDraft 至少需要一条有引用主张。完全无证据的纯拒答尚无独立报告协议，不要制造无依据主张或空 claims 训练目标；现阶段用有支持结论并明确其它缺口的任务准备数据。

## 4. 按论文族划分与导出

在候选中明确 `split=train/dev/test`，默认 train。先按论文族分组再生成问答，arXiv 版本、DOI、同 PDF 快照和别名不得跨 split；OpenReview、ACL Anthology、PMLR 沿用应用已有的链接身份规范化。两篇比较任务会连接多个族，未引用但已作为请求输入的论文也参与检查。系统只检查提供给本次 validate/export 的材料，不能发现未提供的外部数据或未知别名，冻结来源清单仍需人工核实。

```bash
.venv/bin/python -m openthesis training validate \
  data/training/candidate-approved.json
.venv/bin/python -m openthesis training export \
  data/training/candidate-approved.json \
  --output data/training/releases/experiment-v1
```

发布新目录内的 `train.jsonl`、`dev.jsonl`、`test.jsonl` 和 `manifest.json`。只有 train 写监督训练 messages；dev/test 目标独立保存，不能导入 RAG、混入训练或传给测试模型。manifest 保留数据版本、来源族、审核、用途、解析版本和文件哈希。整批任一候选不合格时拒绝发布，不静默丢掉坏样本。

导出是中立报告文本格式，明确不同于原始 Responses 工具协议。实际输入捕获用于审计；训练消息根据冻结证据组织。选定基座后必须按其 tokenizer/chat template 转换、核对标签 mask 和截断，并让目标推理输入与训练格式对齐；当前文件不能直接证明已适合任意基座训练。

撤回产生新候选文件：

```bash
.venv/bin/python -m openthesis training withdraw data/training/candidate-approved.json \
  --reviewer "$REVIEWER" --reason '记录真实撤回原因' \
  --output data/training/candidate-withdrawn.json
```

被撤回版本不再可导出。文件式版本管理**不会自动召回历史 approved 副本、已发布数据或已训练权重**；数据负责人须停止使用旧版、重建受影响发布并落实下游删除/重训要求。每次训练使用最新审核/撤回记录和冻结 manifest，不从旧副本规避撤回。

退出码：0=成功且有合格数据；1=门禁失败；2=输入/配置/路径错误；3=无合格训练样本。输出要求新路径；失败保留既有文件。训练文件不接受路径中含符号链接的输入/输出，可用 `/private/tmp` 而不是 macOS 的 `/tmp` 别名。

## 5. 冻结资料评测

`evals/benchmark-example.json` 是合成契约示例，不能用来声称学术质量。真实评测需替换为已冻结的论文页、版本、PDF/文本哈希和问题；标准答案单独保存，不能出现在 suite 中。

只校验材料，不调用模型：

```bash
.venv/bin/python -m openthesis benchmark validate --suite evals/benchmark-example.json
```

显式 `run` 会调用 `.env`/环境配置的模型并产生对应费用。替换为真实材料后执行；本轮验收只使用脚本模型，没有运行下面的付费命令：

```bash
.venv/bin/python -m openthesis benchmark run \
  --suite data/evaluation/frozen-suite.json \
  --strategy both --max-turns 6 --max-tool-calls 8 \
  --timeout-seconds 120 --total-timeout-seconds 1800 \
  --max-observed-total-tokens 100000 \
  --output data/evaluation/run-v1.json
```

两条策略使用相同问题/原件、模型、报告规则和输出 schema：agent 用隔离临时数据库和有界原文工具；direct 直接提供完整冻结页，最多一次机械修复。direct 超上下文时显式失败，不隐藏截断。Agent 不启动 MCP、不提供外部发现/下载/云方法工具，不读生产记忆。推理模型仍接收问题与允许的原文，冻结来源不等于本地模型或零外发。

模型轮数、工具数和时限沿用硬预算；累计 token 为提供方返回后的观测，超限后记失败并停止后续执行，**不是供应商侧 token/金额硬上限**。运行记录保留全部失败、跳过、用量不完整项及材料/提示/模型配置指纹。

## 6. 独立人工评分

```bash
.venv/bin/python -m openthesis benchmark blind \
  --run data/evaluation/run-v1.json --outputs \
  --output data/evaluation/blind-outputs.json
.venv/bin/python -m openthesis benchmark blind \
  --run data/evaluation/run-v1.json \
  --output data/evaluation/review-template.json
```

模板的身份、时间和标签留空，不能直接当成已审核评分。审核者结合相同原件与独立 gold 完成判断，填写后保存为 reviews.json；组织双人审核和仲裁时保留各自原始记录，再交仲裁后的最终输出记录。本工具本身不证明双人独立审核已经发生。

```bash
.venv/bin/python -m openthesis benchmark score \
  --run data/evaluation/run-v1.json \
  --reviews data/evaluation/reviews.json \
  --output data/evaluation/score-v1.json
```

`--gold` 可另传绑定 suite 的参考文件，只校验绑定，不自动推断语义标签。评分为整份输出的人工分类计数，报告分母、未评分和不确定项；不是原子主张严格准确率。输出改变、评分重复或绑定失效时拒绝评分；运行文件须覆盖冻结计划的全部问题 × 策略 × 重复次数，删除失败/跳过行或重复执行键会被拒绝，失败任务始终留在执行分母中。论文组和比较连通组单列，不把重复输出当独立论文样本，不凭空生成置信区间或宣布微调增益。

## 7. 报告阶段模型路由

未来通过同基座 base/adapter 对照后，可配置独立报告模型：

```dotenv
OPENTHESIS_REPORT_MODEL=实际已验证的模型标识
OPENTHESIS_REPORT_MODEL_BASE_URL=https://实际报告模型的Responses端点
OPENTHESIS_REPORT_MODEL_API_KEY=该端点自己的密钥
OPENTHESIS_REPORT_MODEL_REASONING_EFFORT=
```

空 REPORT_MODEL 沿用原研究模型。另一个端点要求显式自己的 key，避免隐式转发研究模型密钥。研究阶段模型不变；收尾/一次引用修复使用报告模型，禁工具，并继承任务预算与同一原文守卫。仅支持 Chat Completions 的服务不能直接接入当前 Responses 路径，需要先验证模型适配。

路由能力不等于训练产物已验证。先对比同一可训练基座 + RAG 与 adapter + 相同 RAG，再另与当前远程模型比较；报告格式、上下文和输入模板必须对齐后才切流量。

## 8. 本地验证

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
node --check src/openthesis/web/app.js
git diff --check
```

测试中的审核声明和模型输出均为合成夹具，用于验证代码门禁与协议；真实人工审核、真实论文质量、GPU 训练和收益尚未完成。
