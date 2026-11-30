from typing import Literal

from pydantic import BaseModel, Field


class Work(BaseModel):
    id: str
    title: str
    abstract: str = ""
    doi: str | None = None
    url: str
    authors: list[str] = Field(default_factory=list)
    published: str = ""
    arxiv_id: str | None = None
    pdf_url: str | None = None


class SearchWorks(BaseModel):
    provider: Literal["openalex"] = "openalex"
    works: list[Work]
    page: int
    has_more: bool
    notice: str = "Metadata is discovery only; read full text before making research claims."


class ParsedPage(BaseModel):
    page: int = Field(ge=1)
    text: str = Field(max_length=60000)


class ParsedTable(BaseModel):
    page: int = Field(ge=1)
    markdown: str = Field(max_length=60000)


class ParsedPDF(BaseModel):
    provider: Literal["docling"] = "docling"
    source_url: str
    pdf_sha256: str
    page_start: int
    page_end: int
    total_pdf_pages: int
    pages: list[ParsedPage]
    tables: list[ParsedTable] = Field(default_factory=list)
    ocr_enabled: bool
    notice: str = "Machine-extracted layout/tables; verify numerical results against the PDF."


class WebHit(BaseModel):
    title: str
    url: str
    description: str = ""


class SearchWeb(BaseModel):
    provider: Literal["firecrawl"] = "firecrawl"
    results: list[WebHit]
    notice: str = "Discovery snippets are not saved research evidence."


class WebPage(BaseModel):
    provider: Literal["firecrawl"] = "firecrawl"
    source_url: str
    title: str
    markdown: str = Field(max_length=60000)
    content_sha256: str
    truncated: bool = False
