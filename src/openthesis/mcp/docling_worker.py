"""One-shot converter subprocess. stdout is never used for the MCP protocol."""

import json
import logging
import sys
from hashlib import sha256
from pathlib import Path
from typing import Any


def convert_pdf(path: Path, options: dict[str, Any]) -> dict[str, Any]:
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        AcceleratorDevice,
        AcceleratorOptions,
        PdfPipelineOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from pypdf import PdfReader

    reader = PdfReader(path)
    total = len(reader.pages)
    if reader.is_encrypted or total > options["max_pages"]:
        raise ValueError("PDF page limit or encryption")
    start, end = options["page_start"], min(options["page_end"], total)
    if start > end:
        raise ValueError("Page range exceeds PDF")
    pipeline = PdfPipelineOptions(
        do_ocr=options["ocr"],
        do_table_structure=True,
        artifacts_path=options["artifacts_path"],
        enable_remote_services=False,
        accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=2),
    )
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline)}
    )
    result = converter.convert(path, page_range=(start, end), raises_on_error=True)
    document = result.document
    try:
        pages = [
            {"page": page, "text": document.export_to_markdown(page_no=page).strip()}
            for page in range(start, end + 1)
        ]
        pages = [p for p in pages if p["text"]]
        tables = [
            {"page": table.prov[0].page_no, "markdown": table.export_to_markdown(doc=document)}
            for table in document.tables
            if table.prov and len({p.page_no for p in table.prov}) == 1
        ]
        if (
            not pages
            or any(len(p["text"]) > 60000 for p in pages)
            or sum(len(p["text"]) for p in pages) > 600000
        ):
            raise ValueError("Missing or excessive extracted text")
        return {
            "source_url": options["source_url"],
            "pdf_sha256": sha256(path.read_bytes()).hexdigest(),
            "page_start": start,
            "page_end": end,
            "total_pdf_pages": total,
            "pages": pages,
            "tables": tables,
            "ocr_enabled": options["ocr"],
        }
    finally:
        result.input.release()


def main() -> None:
    logging.basicConfig(level=logging.ERROR)
    source, destination, serialized = sys.argv[1:]
    try:
        result = {"ok": True, "result": convert_pdf(Path(source), json.loads(serialized))}
    except Exception as exc:
        # A model download may include private URLs; never serialize exception text.
        result = {"ok": False, "error_type": type(exc).__name__}
    Path(destination).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
