"""Markdown export of one frozen workspace revision, independent of mutable task state."""

from typing import Any


def workspace_markdown(topic: str, envelope: dict[str, Any]) -> str:
    payload = envelope["payload"]
    report = payload["report"]
    lines = [
        f"# {topic}",
        "",
        f"工作台版本：{envelope['revision']}",
        f"产物 SHA-256：{envelope['payload_hash']}",
        "原文引用经过机械校验；模型语义提示与人工核查分别记录。",
        f"人工核查状态：{payload['state']['human_review']}",
        f"模型语义提示状态：{payload.get('semantic_review', {}).get('status', 'not_requested')}",
        "",
    ]
    if report.get("decision") == "insufficient_evidence":
        lines.extend(["## 证据不足", "", report["abstention_reason"], ""])
    else:
        lines.extend([report["summary"], ""])
    for group, heading in (("readcards", "论文阅读卡"), ("experiments", "实验条件")):
        lines.extend([f"## {heading}", ""])
        for item in payload[group]:
            lines.extend([f"### {item.get('title', item['id'])}", ""])
            if item["review_required"]:
                lines.append("依据已更新，需复核。")
            fields = (
                {
                    key: item[key]
                    for key in ("contribution", "problem", "method", "results", "limitations")
                }
                if group == "readcards"
                else item["fields"]
            )
            for name, field in fields.items():
                lines.append(
                    f"- {name}：{field['status']}；{field['reason']}；依据："
                    + ", ".join(field["claim_ids"])
                )
            lines.append("")
    lines.extend(["## 条件比较", ""])
    for comparison in payload["comparisons"]:
        lines.extend(
            [
                f"### {comparison['question']}",
                f"判断：{comparison['judgement']}；{comparison['reason']}",
                "模型提出的条件判断，尚需人工核验。",
            ]
        )
        if comparison["review_required"]:
            lines.append("依据已更新，需复核。")
        lines.extend(
            f"- {check['field']}：{check['status']}；{check['reason']}；"
            f"依据：{', '.join(check['claim_ids'])}"
            for check in comparison["condition_checks"]
        )
        lines.append("")
    lines.extend(["## 原子主张与核查", ""])
    for claim in payload["claims"]:
        lines.extend(
            [
                f"### {claim['id']} · {claim['statement']}",
                f"类型：{claim['kind']}；人工记录：{claim['review_status']}",
                f"限制：{claim['limitations']}",
            ]
        )
        for index, quote in enumerate(claim["supporting_quotes"]):
            if claim["citations"]:
                citation = claim["citations"][index]
                lines.append(
                    f"- {citation['evidence_id']}；Unicode 字符 "
                    f"[{citation['start']}, {citation['end']})"
                )
            else:
                lines.append(f"- {claim['evidence_ids'][index]}；旧版引用未保存显式字符位置")
            lines.append("> " + " ".join(quote.split()))
        for review in payload["reviews"]:
            if review["claim_id"] == claim["id"]:
                lines.append(
                    f"- 人工核查：{review['reviewer']}；{review['decision']}；"
                    f"范围：{review['checked_scope']}；理由：{review['reason']}；"
                    f"时间：{review['reviewed_at']}；旧审核失效：{review['stale']}"
                )
        lines.append("")
    lines.extend(["## 局限与未解决问题", ""])
    lines.extend(f"- {item}" for item in report["limitations"] + report["open_questions"])
    lines.extend(["", "## 冻结原文来源", ""])
    for page in payload["evidence"]:
        lines.append(
            f"- {page['id']}：[{page['title']}]({page['source_url']})；PDF 页序号 {page['page']}；"
            f"文本 SHA-256：{page['content_hash']}；PDF SHA-256：{page.get('snapshot_sha256', '')}"
        )
    return "\n".join(lines) + "\n"
