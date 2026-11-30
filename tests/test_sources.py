import httpx
import pytest

from openthesis.domain import ResearchError
from openthesis.research.sources import ArxivClient, parse_pdf, validate_pdf_url


def test_pdf_url_rejects_other_hosts_ports_and_non_pdf_paths():
    for url in [
        "https://localhost/pdf/x",
        "https://arxiv.org.evil.test/pdf/x",
        "https://arxiv.org:443/pdf/x",
        "https://arxiv.org/abs/x",
        "https://user@arxiv.org/pdf/x",
        "file:///etc/passwd",
    ]:
        with pytest.raises(ResearchError):
            validate_pdf_url(url)
    assert (
        validate_pdf_url("http://arxiv.org/pdf/1706.03762v7")
        == "https://arxiv.org/pdf/1706.03762v7"
    )


async def test_atom_preserves_pdf_link_and_version():
    xml = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
    <id>http://arxiv.org/abs/1706.03762v7</id><title>Attention Is All You Need</title>
    <summary>Transformer architecture.</summary><author><name>A. Author</name></author>
    <published>2017-06-12</published>
    <link title="pdf" rel="related" href="http://arxiv.org/pdf/1706.03762v7"/>
    </entry></feed>"""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=xml))
    ) as http:
        papers = await ArxivClient(http, interval=0).search("transformer", 2)
    assert papers[0].id == "1706.03762v7"
    assert papers[0].pdf_url.endswith("1706.03762v7")


async def test_download_rejects_redirect_to_internal_network(tmp_path):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(302, headers={"location": "http://127.0.0.1/pdf/x"})
        )
    ) as http:
        with pytest.raises(ResearchError):
            await ArxivClient(http, interval=0).download(
                "https://arxiv.org/pdf/1706.03762v7", tmp_path / "paper.pdf", 1000
            )


async def test_download_enforces_actual_bytes_even_without_content_length(tmp_path):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"%PDF-" + b"x" * 2000))
    ) as http:
        with pytest.raises(ResearchError):
            await ArxivClient(http, interval=0).download(
                "https://arxiv.org/pdf/1706.03762v7", tmp_path / "paper.pdf", 1000
            )
    assert not (tmp_path / "paper.pdf").exists()


async def test_download_never_overwrites_a_published_snapshot(tmp_path):
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"%PDF-existing-snapshot")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=b"%PDF-different-snapshot")
        )
    ) as http:
        with pytest.raises(ResearchError, match="冲突"):
            await ArxivClient(http, interval=0).download(
                "https://arxiv.org/pdf/2401.00001v1", path, 1000
            )
    assert path.read_bytes() == b"%PDF-existing-snapshot"
    assert not list(tmp_path.glob("*.part"))


def write_pdf(path):
    stream = b"BT /F1 12 Tf 20 100 Td (Synthetic paper evidence.) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    path.write_bytes(data)


async def test_pdf_parser_runs_in_bounded_child_and_preserves_page(tmp_path):
    path = tmp_path / "fixture.pdf"
    write_pdf(path)
    pages = await parse_pdf(path, max_pages=2)
    assert pages == [(1, "Synthetic paper evidence.")]
    with pytest.raises(ResearchError, match="超时"):
        await parse_pdf(path, max_pages=2, wall_seconds=0)


async def test_pdf_parser_stops_child_when_rss_exceeds_budget(tmp_path):
    path = tmp_path / "memory.pdf"
    write_pdf(path)
    with pytest.raises(ResearchError, match="内存"):
        await parse_pdf(path, max_pages=2, max_rss_bytes=1)
