import httpx
import pytest

from openthesis.domain import Evidence, Paper, ResearchError, ResearchRequest
from openthesis.knowledge import DifyClient, KnowledgeService, map_hits, search_local
from openthesis.storage import Repository


async def test_dify_upload_uses_batch_for_indexing_and_never_retries_create():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.method == "POST":
            return httpx.Response(200, json={"document": {"id": "doc1"}, "batch": "batch1"})
        return httpx.Response(200, json={"data": [{"id": "doc1", "indexing_status": "completed"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = DifyClient(http, "https://dify.test/v1", "dataset", "secret")
        document, batch = await client.create_document("paper", "original text")
        assert await client.index_status(document, batch) == "completed"
    assert paths == [
        "/v1/datasets/dataset/document/create-by-text",
        "/v1/datasets/dataset/documents/batch1/indexing-status",
    ]


async def test_remote_hit_does_not_hide_other_pages_of_same_indexed_paper():
    first = Evidence(
        id="intro",
        paper_id="p1",
        title="Paper",
        source_url="demo://fusion",
        page=1,
        text="This paper introduces memory retrieval for research.",
    ).with_hash()
    second = first.model_copy(
        update={
            "id": "experiment",
            "page": 2,
            "text": "Memory retrieval is evaluated against the baseline using accuracy.",
        }
    ).with_hash()

    class SavedSources:
        async def evidence(self, task_id):
            return [first, second]

        async def papers(self, task_id):
            return [{"id": "p1", "dify_document_id": "doc1", "indexing_status": "completed"}]

    def handler(request):
        return httpx.Response(
            200, json={"records": [{"segment": {"document_id": "doc1", "content": first.text}}]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        service = KnowledgeService(DifyClient(http, "https://dify.test/v1", "papers", "secret"))
        result = await service.retrieve(SavedSources(), "task", "memory baseline accuracy")
    assert {item.id for item in result} == {"intro", "experiment"}


async def test_dify_timeout_is_an_explicit_uncertain_import():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("timeout")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = DifyClient(http, "https://dify.test/v1", "dataset", "secret")
        with pytest.raises(ResearchError, match="不确定"):
            await client.create_document("paper", "text")
    assert len(calls) == 1


def test_dify_hits_must_map_to_saved_source_not_provider_page_guesses():
    evidence = Evidence(
        id="e1",
        paper_id="p1",
        title="Paper",
        source_url="https://arxiv.org/abs/2401.00001",
        page=7,
        text="The model achieved 42.5 on Dataset A.",
    )
    hits = [
        {"segment": {"document_id": "our-doc", "content": "achieved 42.5 on Dataset A."}},
        {"segment": {"document_id": "foreign-doc", "content": evidence.text}},
        {"segment": {"document_id": "our-doc", "content": "invented experiment"}},
    ]
    assert map_hits(hits, {"our-doc": "p1"}, [evidence]) == [evidence]
    assert search_local("Dataset", [evidence])[0].page == 7
    assert search_local("unrelated", [evidence]) == []


async def test_empty_dify_results_still_search_unindexed_originals_and_resume_paused(tmp_path):
    repo = Repository(f"sqlite+aiosqlite:///{tmp_path}/kb.db")
    await repo.initialize()
    task = await repo.create_task(ResearchRequest(topic="dataset"), "live")
    await repo.claim("kb", 60)
    await repo.save_paper(
        task["id"],
        "kb",
        Paper(
            id="p1",
            title="Paper",
            abstract="test",
            url="https://arxiv.org/abs/2401.00001",
            pdf_url="https://arxiv.org/pdf/2401.00001",
        ),
    )
    evidence = Evidence(
        id="e1",
        paper_id="p1",
        title="Paper",
        source_url="https://arxiv.org/abs/2401.00001",
        page=1,
        text="A model is evaluated on Dataset A.",
    )
    await repo.save_evidence(task["id"], "kb", [evidence])
    await repo.index_state(task["id"], "kb", "p1", "paused", "doc1", "batch1")
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.method == "GET":
            return httpx.Response(
                200, json={"data": [{"id": "doc1", "indexing_status": "completed"}]}
            )
        return httpx.Response(200, json={"records": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        service = KnowledgeService(DifyClient(http, "https://dify.test/v1", "dataset", "secret"))
        assert [e.id for e in await service.retrieve(repo, task["id"], "Dataset")] == ["e1"]
        await service.ingest(repo, task["id"], "kb", "p1")
    assert paths[-1].endswith("/batch1/indexing-status")
    assert not any("create-by-text" in path for path in paths)
    await repo.close()


def test_repeated_source_text_does_not_invent_one_page_location():
    first = Evidence(
        id="e1",
        paper_id="p1",
        title="Test",
        source_url="demo://test",
        page=1,
        text="The same statement appears on multiple pages.",
    )
    second = first.model_copy(update={"id": "e2", "page": 2})
    hits = [{"segment": {"document_id": "doc1", "content": first.text}}]
    assert map_hits(hits, {"doc1": "p1"}, [first, second]) == []
