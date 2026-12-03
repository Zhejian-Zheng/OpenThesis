# 微调路径官方资料核对

核对日期：2026-12-01（Asia/Shanghai）。本文件只记录公开官方资料及实施建议；未验证账户资格、GPU 资源或训练效果，未上传数据或创建训练任务。

## 当前平台可用性

OpenAI 已收缩自助微调：2026-05-07 起从未训练过的组织不能新建任务；2026-07-02 起近 60 天未使用微调模型推理的组织不能新建训练任务；2026-12-15 起所有组织均不能创建新的自助微调任务。已有微调模型的推理寿命跟随底座。SFT 页注明 GPT-4.1/mini 及其微调版本于 2027-01-14 关闭，nano 已于 2026-10-23 关闭。因此不建议本项目现在把 OpenAI 自助托管微调作为新增长期路线。[官方退出时间表](https://developers.openai.com/api/docs/deprecations)、[SFT 指南](https://developers.openai.com/api/docs/guides/supervised-fine-tuning)

DeepSeek 官方入口说明其 API 兼容 OpenAI/Anthropic 调用格式，并展示 Chat Completions 推理。**本次未确认可直接用于当前 `deepseek-flash` 的公开托管微调 API、训练资格与训练后模型部署契约**；这不是断言服务绝不存在。推理接口兼容性不能作为可创建训练任务的证据，须向实际供应商核实。[官方 API 入口](https://api-docs.deepseek.com/)

## 方法与数据要求

| 方法 | 官方资料确认的输入或前提 | 对本项目的建议 |
| --- | --- | --- |
| SFT | 经审核的输入与理想输出；旧 OpenAI 指南要求 JSONL、Chat Completions 样式，最低 10 条，建议先 50 条并评估，50 条无收益应重新检查任务/提示词 | 样本数仅是该服务历史要求和经验，不是本项目就绪证明或开放权重模型的通用最低量 |
| DPO | 同一输入下的 preferred/non-preferred 输出；旧 OpenAI DPO 指南只训练单轮输出 | 有稳定且经审核的偏好对后再考虑 |
| RFT / RL | 官方 RFT 用例要求任务清晰且答案可验证；旧 RFT guide 当前跳转到 API reference，历史 `ft-o4-mini` 已关闭 | 本次不确认可用 RFT 底座；不能把引用子串匹配直接当作科研语义正确的奖励 |

来源：[SFT](https://developers.openai.com/api/docs/guides/supervised-fine-tuning)、[DPO](https://developers.openai.com/api/docs/guides/direct-preference-optimization)、[RFT 用例](https://developers.openai.com/api/docs/guides/rft-use-cases)、[底座退出表](https://developers.openai.com/api/docs/deprecations)。SFT 指南明确要求先有可靠评测，再投入微调；API 最低样本量不替代独立测试集。

## 开放权重 SFT + LoRA 路线

Hugging Face 官方 TRL `SFTTrainer` 支持 `messages` 对话数据或 `prompt`/`completion` 数据，并可传入 PEFT `LoraConfig` 训练适配器。PEFT 只保存额外训练权重；部署仍需配套的底座及配置。[TRL SFT](https://huggingface.co/docs/trl/sft_trainer)、[PEFT Quicktour](https://huggingface.co/docs/peft/quicktour)

建议实施顺序：

1. 选择允许拟定用途、能在预算内运行的开放权重 checkpoint；冻结精确 revision、tokenizer、chat template 与训练依赖。先测该底座的零微调基线，避免把换底座的影响归因于微调。
2. 把“问题 + 实际可见证据 + 审核后目标输出”转换为该模型的对话数据；按论文族隔离训练/验证/最终测试。权利、隐私和证据哈希等审核字段保留在独立 manifest，进入训练消息的字段需与实际推理输入一致。
3. 用 TRL + PEFT 做小规模 SFT，先确认模板、标签和截断。若使用 `assistant_only_loss=True`，官方要求模板支持 `{% generation %}`/`{% endgeneration %}` 标记；不能对任意模板直接启用。[TRL 标签与模板说明](https://huggingface.co/docs/trl/sft_trainer)
4. 保存适配器与完整实验 manifest，先做独立离线评测，再做整个 Agent 的预算内回归；通过后才接入候选推理端点。训练命令和超参数要在底座、显存与上下文长度确定后生成，当前不提供未经验证的“一键训练”命令。

上述顺序和论文族切分属于项目工程建议，不是官方效果保证。

## 两种交付路径及数据边界

- 自管训练与推理：控制底座、LoRA、运行环境和回滚；需自行验证当前 Agent 使用的 Responses、工具调用、结构化输出与流式契约。部署可返回文本，不代表已满足这些协议。
- 托管训练与推理：先核实供应商当前可训练的精确底座、数据契约、区域、留存/删除政策与模型使用寿命；确认后再生成对应 API 调用。不能把当前推理 `base_url` 自动当训练地址。

建议只使用确认允许训练/外发的论文、用户数据和教师输出；去除密钥与个人信息；最终测试及其标准答案独立保管，不进入训练或训练用知识库。OpenAI 的数据表也区分推理和微调端点：`/v1/fine_tuning/jobs` 应用状态保留至删除，且不具备 Zero Data Retention 资格；API 默认不用于通用训练不等于数据不会被存储。[官方数据控制](https://developers.openai.com/api/docs/guides/your-data)

## 可复查方式

重新打开以上官方链接，核对可用性和精确日期；实施时记录供应商答复、底座 revision、依赖锁文件、数据 manifest、切分规则和同底座对照评测。平台权限和价格可能变化，须在实际提交训练任务前再次核实。
