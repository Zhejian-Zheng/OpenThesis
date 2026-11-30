# 研究表单“输入格式无效”修复

日期：2026-11-30，Asia/Shanghai。

## 原因与复现

用户截图中的问题文本可被当前 `ResearchRequest` 正常解析。运行在 8000 端口的旧后台却缺少 `allow_cloud_knowledge` 字段，且仍使用 demo；静态资源从磁盘加载，网页已经提交该字段。旧模型启用了 `extra=forbid`，因此返回 422 `extra_forbidden`。前端将所有校验数组统一显示为“输入格式无效”，掩盖了版本不一致。

通过 GET `/health`、GET `/openapi.json` 与必然不创建任务的空主题 POST 复现。原始错误包含 `body.allow_cloud_knowledge`，同时磁盘契约接受截图中的有效完整表单。没有为了兼容旧版删除授权字段，也没有自动降级或重试提交。

## 修复

- 确认旧服务与当前仓库、当前用户一致，且没有 queued/running 任务后，发送 SIGTERM 并等待正常退出，再启动当前 `.venv/bin/openthesis serve`。
- 前端区分旧后台不支持新字段与真正的输入错误。已知新字段被拒绝时明确提示重启/刷新；问题为空、篇数、论文链接和 PDF 标识错误显示对应字段提示。使用固定文字，不回显校验对象的 `input`、`msg` 或其他任意内容。
- 新增真实 fetch 适配器的 Node VM 回归，覆盖版本提示、字段提示和授权字段不被丢弃；新增隔离 Demo API 的完整浏览器表单契约测试。
- 刷新用户现有浏览器页，恢复原输入；未触发真实研究提交。

## 验证

- 修复前新增前端测试观察到 4 failed / 1 passed，失败均因原来只显示“输入格式无效”；修复后目标 17 项通过。
- 全量 **172 passed，17.98s**；Ruff lint、56 文件格式、JS 语法和 Git whitespace 检查通过。
- 重启后的真实服务返回 `mode=live`，请求字段与磁盘完全一致。空主题探针只拒绝 `topic`，不再拒绝授权字段。
- 原有任务数量保持 1，活跃任务为 0，未调用模型。有效截图问题在隔离 Demo API 中返回 202；没有冒称运行完真实论文研究。
- 真实浏览器已刷新并保留问题：错误提示不可见，开始研究按钮可用。

脱敏记录：[修复前](../validation/2026-11-30-input-validation-before.json)、[修复后](../validation/2026-11-30-input-validation-after.json)。

当前 `.env` 的方法检索后端仍为 `local`，本轮未修改环境配置。Dify 是否启用与这次 422 的版本问题是两个独立配置状态。

## 本地复测

```bash
cd /Volumes/Work/github/OpenThesis
uv run --locked pytest -q tests/test_web_errors.py tests/test_api.py
node --check src/openthesis/web/app.js
curl -s http://127.0.0.1:8000/health
```
