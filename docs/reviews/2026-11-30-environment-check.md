# 环境配置与连接验收

检查日期：2026-11-30，Asia/Shanghai。使用当前 `.env`，未覆写后端或模型配置。报告不含密钥、认证头、上游错误正文、完整模型回复或知识正文。未修改 `.env`、Cloud 文档或业务记录。数据库写入仅使用连接内临时表，随后回滚并关闭连接。

## 结论

配置校验与外部服务连接通过，但当前运行的网页服务还没有使用这套配置：

- 磁盘配置的模式是 `live`，但 `http://127.0.0.1:8000/health` 返回 `demo`，且运行配置与磁盘不一致。
- Dify 地址、密钥与方法库 ID 齐全，实际 API 与来源映射通过；但有效 `guidance_backend=local`，所以当前 Agent 不会使用云端方法库。
- `.env` 中 `OPENTHESIS_MODE` 和 `OPENTHESIS_KNOWLEDGE_BACKEND` 各出现两次。当前解析的最终值是 `live` / `local`；重复项应合并，防止后续编辑歧义。

## 实测结果

| 检查 | 结果与范围 |
| --- | --- |
| 配置 | `doctor --require-live` 通过，模型密钥、服务地址与 Dify 方法库配置齐全 |
| SQLite | 所需 5 张业务表齐全，临时表插入/读取通过，已回滚，业务行未修改 |
| 模型 | Responses API 和最小 JSON Schema 输出通过；`reasoning=none` 与当前配置一致；返回用量 73 tokens，约 0.66 秒 |
| Dify | 密钥/知识库访问通过；共 2 个文档，只有 1 个启用，为 TXT 且索引完成；18 段均映射到本地 18 个方法单元 |
| Dify 检索 | 固定公开方法问题返回 3 个命中，3 个均映射成功，0 个拒绝；检索约 1.62 秒，在当前 5 秒指导检索预算内 |
| arXiv | 公开 ReAct 题录查询返回 1 个候选 |
| 研究 MCP | stdio 初始化与四工具契约通过 |
| OpenAlex | 经实际 MCP 查询返回 1 个候选 |
| Firecrawl | 经实际 MCP 与 CLI 模式查询返回 1 个结果 |
| Docling | 经实际 MCP 解析公开 ReAct PDF 第 1 页，通过；OCR 关闭，未在本轮验证表格/公式/扫描件 |
| 回归 | 166 项 pytest 通过，18.10 秒；新增检查脚本 Ruff lint/format 通过 |

原始脱敏结果见[联网检查](../validation/2026-11-30-environment-live.json)与[本地检查](../validation/2026-11-30-environment-local.json)。本地沙箱首次未连上 8000；获得联网执行权限后的检查确认服务存在但返回 demo，应以联网记录为准。原始 `configuration.external_connections_verified=false` 来自只读 doctor 的静态报告；实际连接结果单独记录在 `checks`，不能据该静态字段否定后续实测。

这不是完整科研任务或回答质量评测。最小结构化输出通过不意味着长报告、引文支持、预算收尾或学术语义已经验收；上一轮真实研究任务失败的限制仍适用。

## 启用当前已验证的方法库

在已有 `.env` 更新或补齐以下配置；密钥继续使用现有值，不新增重复行：

```dotenv
OPENTHESIS_MODE=live
OPENTHESIS_GUIDANCE_ENABLED=true
OPENTHESIS_GUIDANCE_BACKEND=dify
OPENTHESIS_GUIDANCE_DATASET_ID=64cc76eb-0757-4157-bbf5-ddf6d06dd94d
OPENTHESIS_KNOWLEDGE_BACKEND=local
OPENTHESIS_DIFY_DATASET_ID=
```

合并重复的模式/论文后端配置。停止当前启动 OpenThesis 的终端进程，再在项目目录启动：

```bash
cd /Volumes/Work/github/OpenThesis
uv run --locked openthesis
```

重新检查 `/health`，应看到 `mode=live`、`guidance_backend=dify` 和 `cloud_knowledge_available=true`。新研究任务仍需在阅读设置中显式允许远程知识库；检索权限默认不外发。

## 可复制的复测命令

仅检查配置、数据库和本地服务，不调用收费提供方：

```bash
cd /Volumes/Work/github/OpenThesis
uv run --locked openthesis doctor --require-live
uv run --locked python scripts/check_environment.py --output data/environment-local.json
```

包括真实模型、Dify、公开源及研究工具，会消耗相应 API 额度：

```bash
uv run --locked python scripts/check_environment.py --network --tools --output data/environment-live.json
```

脚本 exit 0 表示请求和子检查未出现 `failed`，不表示所有配置均已启用。还应检查 `local_server.configuration_matches_disk`、`dify.active_in_current_configuration` 和 `duplicate_known_env_keys`。
