"""Offline provider fixtures behind a real stdio MCP server, never used by product code."""

import os
from hashlib import sha256

import httpx

from openthesis.config import Settings
from openthesis.mcp.contracts import ParsedPage, ParsedPDF
from openthesis.mcp.server import ResearchTools, create_server
from openthesis.research.sources import pdf_cache_name
from tests.test_sources import write_pdf

TEXT = "Synthetic paper evidence. The method uses persistent checkpoints."


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.host == "api.openalex.org":
        return httpx.Response(
            200,
            json={
                "meta": {"count": 1},
                "results": [
                    {
                        "id": "https://openalex.org/W123",
                        "display_name": "Synthetic paper",
                        "locations": [{"landing_page_url": "https://arxiv.org/abs/2401.00001v1"}],
                        "abstract_inverted_index": {"Synthetic": [0], "paper": [1]},
                    }
                ],
            },
        )
    if request.url.path.endswith("search"):
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "web": [{"title": "Synthetic project", "url": "https://research.example.org/"}]
                },
            },
        )
    return httpx.Response(
        200,
        json={
            "success": True,
            "data": {
                "markdown": "Synthetic project documentation.",
                "metadata": {"title": "Synthetic project"},
            },
        },
    )


class FixtureTools(ResearchTools):
    async def parse(self, arxiv_id, page_start, page_end, task_id):
        url = f"https://arxiv.org/pdf/{arxiv_id}"
        path = (
            self.settings.artifact_dir / (str(task_id) if task_id else "_mcp") / pdf_cache_name(url)
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        write_pdf(path)
        return ParsedPDF(
            source_url=url,
            pdf_sha256="0" * 64
            if os.getenv("OPENTHESIS_FIXTURE_CORRUPT_HASH")
            else sha256(path.read_bytes()).hexdigest(),
            page_start=1,
            page_end=1,
            total_pdf_pages=1,
            pages=[ParsedPage(page=1, text=TEXT)],
            ocr_enabled=False,
        )


if __name__ == "__main__":
    settings = Settings(_env_file=None, firecrawl_transport="api", firecrawl_api_key="fixture-only")
    services = FixtureTools(settings, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    create_server(settings, services).run()
