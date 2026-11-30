import asyncio
import json

from openthesis.domain import Claim, Evidence, Paper, Report, ResearchRequest
from openthesis.research.engine import Outcome
from openthesis.storage import Repository
from openthesis.streaming import DraftWriter


class DemoEngine:
    """Synthetic fixture for local development; never silently substituted for a live run."""

    async def run(
        self, task_id: str, owner: str, request: ResearchRequest, repo: Repository
    ) -> Outcome:
        await repo.event(task_id, owner, "demo", "演示模式：使用合成材料，不调用模型或真实学术源")
        await asyncio.sleep(0.1)
        paper = Paper(
            id="demo-checkpoint",
            title="演示材料：研究任务检查点（非真实论文）",
            abstract="合成材料",
            url="demo://checkpoint",
            pdf_url="demo://checkpoint.pdf",
        )
        await repo.save_paper(task_id, owner, paper)
        evidence = Evidence(
            id="demo-page-1",
            paper_id=paper.id,
            title=paper.title,
            source_url=paper.url,
            page=1,
            text="本合成示例将已完成的研究步骤写入持久化存储；恢复时复用已有证据。",
        )
        await repo.save_evidence(task_id, owner, [evidence])
        report = Report(
            summary=f"关于「{request.topic}」的演示报告；仅用于验证任务与证据流程。",
            coverage="sufficient",
            claims=[
                Claim(
                    statement="演示材料描述了持久化检查点与证据复用。",
                    evidence_ids=[evidence.id],
                    supporting_quotes=[evidence.text],
                    kind="author_result",
                )
            ],
            limitations=[
                "全部材料为合成示例，不代表真实论文研究结论。",
                "引用校验只检查来源关系，未验证结论的语义正确性。",
            ],
            open_questions=["切换真实模式并配置模型后，使用真实论文验证研究质量。"],
        )
        draft = DraftWriter(repo, task_id, owner)
        serialized = json.dumps(report.model_dump(), ensure_ascii=False)
        for start in range(0, len(serialized), 40):
            await draft.feed(serialized[start : start + 40])
            await asyncio.sleep(0.04)
        await draft.flush()
        return Outcome(
            report,
            {
                "tool_calls": 0,
                "model_requests": 0,
                "total_tokens": 0,
                "citation_check": "provenance_only",
            },
        )
