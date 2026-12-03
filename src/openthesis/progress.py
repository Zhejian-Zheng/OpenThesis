"""Public operation summaries. Provider reasoning and raw error bodies stay private."""

import json


def public_update(kind: str, message: str) -> str | None:
    updates = {
        "planning": "我先梳理你的问题和已有材料，再核对需要补充的证据。",
        "research_plan": "我正在把问题分成可核查的子问题，保留你明确指定的范围。",
        "research_progress": "我正在更新已提供的证据和仍未解决的问题。",
        "search": "我正在检索相关论文，先核对来源再选择阅读材料。",
        "discovery": "我正在查找相关论文，并核对是否有可读取的原文。",
        "reading": "我正在读取所选论文的原文，重点核对方法、实验条件和局限。",
        "evidence": "我正在读取这条判断对应的原文片段，核对其适用范围。",
        "directory": "我正在查看已保存的证据目录，确定下一段应读取的内容。",
        "retrieval": "我正在已有原文中查找与你的问题相关的证据。",
        "guidance": "我正在查阅方法参考；这些参考不会作为论文事实的证据。",
        "web_search": "我正在检索补充网页，论文结果仍以可核查原文为准。",
        "web_reading": "我正在读取补充网页，并将它与论文原文证据区分。",
        "input_ready": "输入论文已登记；接下来按问题读取原文片段。",
    }
    if kind in updates:
        return updates[kind]
    if kind not in {"report_phase", "report_validation", "semantic_review"}:
        return None
    try:
        payload = json.loads(message)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if kind == "report_phase":
        return {
            "research": "我正在核对证据，并整理可以回答与仍需补查的部分。",
            "final": "我正在整理本轮回答，逐条绑定来源并说明证据缺口。",
            "repair": "引用或结构检查发现问题，我正在预算内修正本轮草稿。",
        }.get(payload.get("phase"))
    if kind == "report_validation":
        if payload.get("valid") is True:
            return "本轮引用位置检查已通过；结论的语义支持仍需核查。"
        if payload.get("valid") is False:
            return "草稿尚未通过引用或结构检查，我正在处理发现的问题。"
    if kind == "semantic_review" and payload.get("status") in {"assessed", "partial"}:
        return "模型语义提示已生成，仍需结合原文人工核查。"
    return None
