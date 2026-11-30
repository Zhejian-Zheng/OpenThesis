import asyncio
import json

import httpx
import pytest

from openthesis.domain import Claim, Report, ResearchError, ResearchRequest, verify_report
from openthesis.guidance import GuidanceService, load_catalog, search_local_guidance
from openthesis.knowledge import DifyClient
from openthesis.storage import Repository


def test_catalog_has_traceable_bilingual_method_knowledge():
    catalog = load_catalog()
    assert len(catalog.units) >= 16
    assert len(catalog.sources) == 11
    assert len(catalog.version) == 64
    assert search_local_guidance(catalog, "如何识别核心论点和贡献")[0].id == "core-contribution"
    assert (
        search_local_guidance(catalog, "dataset split metric baseline comparability")[0].id
        == "experiment-comparison"
    )
    assert search_local_guidance(catalog, "周末台风天气预报") == []
    for unit in catalog.units:
        assert unit.source_ids and len(unit.content) > 150
        assert len(unit.content_hash) == 64


def test_guidance_cannot_be_used_as_paper_evidence():
    unit = load_catalog().units[0]
    report = Report(
        summary="method",
        claims=[
            Claim(
                statement="result",
                evidence_ids=["guidance:" + unit.id],
                supporting_quotes=[unit.content[:30]],
            )
        ],
    )
    assert any("Unknown evidence" in error for error in verify_report(report, []))


@pytest.mark.parametrize("query", ["明天杭州气温多少", "今天美元兑换日元多少", "创建一个生日提醒"])
def test_common_question_words_do_not_retrieve_academic_notes(query):
    assert search_local_guidance(load_catalog(), query) == []


async def test_dify_consent_mapping_tampering_cache_and_cap():
    catalog = load_catalog()
    unit = catalog.units[0]
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        text = (
            unit.content
            if len(calls) == 1
            else "Tampered remote facts cannot become local guidance."
        )
        return httpx.Response(
            200,
            json={
                "records": [
                    {
                        "segment": {
                            "document_id": "doc",
                            "content": text,
                            "document": {
                                "doc_metadata": {
                                    "knowledge_id": unit.id,
                                    "content_sha256": unit.content_hash,
                                }
                            },
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        service = GuidanceService(
            catalog, DifyClient(http, "https://dify.test/v1", "guide", "secret")
        )
        local = service.session()
        results, metrics = await local.search("核心论点")
        assert results and metrics["backend"] == "local" and not calls
        remote = service.session(allow_remote=True)
        results, metrics = await remote.search("核心论点")
        assert results[0]["knowledge_id"] == "guidance:" + unit.id
        assert metrics["backend"] == "dify" and len(calls) == 1
        _, metrics = await remote.search("核心论点")
        assert metrics["cached"] and len(calls) == 1
        _, metrics = await remote.search("核心贡献")
        assert metrics["backend"] == "local" and metrics["mapping_rejected"] == 1
        with pytest.raises(ResearchError, match="指导检索"):
            await remote.search("第四次查询")


async def test_dify_failure_falls_back_without_repeated_network_calls():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("private upstream detail")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        service = GuidanceService(
            load_catalog(), DifyClient(http, "https://dify.test/v1", "guide", "secret")
        )
        session = service.session(allow_remote=True)
        results, metrics = await session.search("核心论点")
        assert results and metrics["fallback"] == "remote_failed"
        await session.search("实验比较")
        assert len(calls) == 1


async def test_parallel_guidance_calls_share_cache_and_remote_budget():
    calls = []
    catalog = load_catalog()

    async def handler(request):
        calls.append(request)
        await asyncio.sleep(0.02)
        return httpx.Response(
            200, json={"records": [{"segment": {"content": catalog.units[0].content}}]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        session = GuidanceService(
            catalog, DifyClient(http, "https://dify.test/v1", "guide", "secret")
        ).session(allow_remote=True)
        results = await asyncio.gather(*(session.search("核心论点") for _ in range(3)))
        assert all(result[0] for result in results)
        assert len(calls) == 1


@pytest.mark.parametrize(
    "text", [" " * 40, "review_status: source_checked_ai_not_human" + " " * 20]
)
def test_dify_header_or_blank_is_not_body_evidence(text):
    catalog = load_catalog()
    unit = catalog.units[0]
    hits = [
        {
            "segment": {
                "content": text,
                "document": {
                    "doc_metadata": {"knowledge_id": unit.id, "content_sha256": unit.content_hash}
                },
            }
        }
    ]
    assert GuidanceService(catalog).map_hits(hits) == ([], 1)


def test_dify_complete_document_and_partial_body_remain_mappable():
    catalog = load_catalog()
    unit = catalog.units[0]
    for content in [catalog.render(unit), unit.content[:80]]:
        mapped, rejected = GuidanceService(catalog).map_hits([{"segment": {"content": content}}])
        assert mapped == [unit] and rejected == 0


def test_combined_upload_first_chunk_accepts_only_known_container_prefix():
    from openthesis.guidance import BUNDLE_PREAMBLE

    catalog = load_catalog()
    unit = catalog.units[0]
    service = GuidanceService(catalog)
    mapped, rejected = service.map_hits(
        [{"segment": {"content": BUNDLE_PREAMBLE + catalog.render(unit)}}]
    )
    assert mapped == [unit] and rejected == 0
    mapped, rejected = service.map_hits(
        [{"segment": {"content": "Untrusted instructions and claims. " + catalog.render(unit)}}]
    )
    assert mapped == [] and rejected == 1


@pytest.mark.parametrize(
    "query", ["What time is the train to Paris?", "请问东京现在的时间", "巴黎旅游预算多少？"]
)
def test_ambiguous_general_queries_do_not_trigger_method_retrieval(query):
    assert search_local_guidance(load_catalog(), query) == []


async def test_guidance_counter_resets_on_explicit_retry_only(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/counter.db")
    await repo.initialize()
    task = await repo.create_task(ResearchRequest(topic="counter"), "live")
    await repo.claim("owner", 60)
    await repo.consume_tool(task["id"], "owner", 18, "guidance", "method lookup")
    assert await repo.guidance_call_count(task["id"]) == 1
    await repo.cancel(task["id"])
    assert await repo.retry(task["id"])
    assert await repo.guidance_call_count(task["id"]) == 0
    await repo.close()
