# 验收入口增量审查与修复

审查模型：`gpt-6.2-astra`，独立只读增量审查。范围为新增 CLI、配置诊断、公开源检查、引用评测及其测试和记录；不重复宣称对全部修复进行了第二次完整复审。

## 审查结果

未发现 Critical；发现 2 项 Important 和 3 项 Minor，均已处理。

| 发现 | 修复与证据 |
| --- | --- |
| 默认启动/serve 配置异常可能在 traceback 中回显凭据 | Settings 启用 `hide_input_in_errors`；CLI 在 Uvicorn 启动前完成安全校验；数据库启动异常仅记录类型并抛安全消息。虚构 OpenAI/Dify 凭据在原实现确实出现在回归错误中，修复后默认入口和 serve 子命令均安全退出 2 |
| doctor 对无效数据库/Dify 地址误报有效，空白模型未列入缺失字段 | 启动与诊断共用无网络的异步数据库驱动、URL、Dify 地址校验；空白模型归一化；只报告安全字段名；API、worker 引擎与诊断保持模型就绪判断一致 |
| 样例内重复 evidence ID 使结果依赖顺序 | `EvaluationCase` 拒绝重复证据 ID；输入错误退出 2 |
| 输入文件只有读取前的 stat 大小检查 | 非阻塞打开后核对普通文件，单次读取最多 5 MB 加一个字节；超限拒绝；FIFO 用子进程回归验证不会挂起 |
| 评测记录与最新说明文本不一致 | 用当前命令重新生成记录，核对 7 个控制样例与预期一致 |

主要回归包括：`test_invalid_serve_configuration_never_prints_credentials`（默认入口及 serve）、`test_invalid_dify_configuration_never_echoes_other_secrets`、`test_configuration_rejects_non_async_or_invalid_database_urls`、`test_doctor_only_reports_safe_invalid_field_names`、`test_database_startup_failure_does_not_echo_connection_details`、`test_case_rejects_duplicate_evidence_ids`、`test_evaluate_rejects_fifo_without_blocking`。配置脱敏、误报与重复 ID 已先观察失败再修复通过。

## 实际验证

- 全套 pytest：56 passed。
- ruff lint/format、JavaScript 语法检查通过。
- `doctor` 不连接外部服务，不输出密钥、数据库用户名/密码或连接字符串；存在配置也不代表账户或连接已经验证。
- [公开源记录](../validation/2026-11-29-arxiv-check.json)：实际检索 ReAct `2210.03629v3`，下载 633805 字节，SHA-256 已记录，提取 33 页、110084 字符；没有调用模型或知识库。
- [引用控制样例结果](../validation/2026-11-29-provenance-controls.json)：7 个引用守卫预期一致；2 个已知“有效引用但参考结论不支持”样例明确列出。语料全部为合成参考，不是人工专家评审，也没有调用模型裁判，不构成学术准确率。

审查者确认原子输出、输入输出同路径保护、CLI 默认启动兼容和标签来源说明。修复后由主 Agent 回归验证；真实模型、Dify 与 Supabase 尚未连接。
