"""Bounded environment checks. --network calls paid providers using local credentials.

Only counts, booleans and typed failures are persisted; no keys or upstream messages.
"""

import argparse
import asyncio
import json
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from openai import AsyncOpenAI
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from openthesis.__main__ import emit_report
from openthesis.config import Settings
from openthesis.guidance import GuidanceService
from openthesis.knowledge import DifyClient
from openthesis.mcp.client import research_client
from openthesis.research.sources import ArxivClient
from openthesis.validation import configuration_report


def safe_error(error: Exception) -> dict[str, Any]:
    result: dict[str, Any] = {"status": "failed", "error_type": type(error).__name__}
    cause: BaseException | None = error
    for _ in range(6):
        if cause is None:
            break
        status = getattr(cause, "status_code", None)
        if status is None and isinstance(cause, httpx.HTTPStatusError):
            status = cause.response.status_code
        if isinstance(status, int) and 100 <= status <= 599:
            result["http_status"] = status
            break
        cause = cause.__cause__
    return result


async def timed(probe: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    started = time.monotonic()
    try:
        async with asyncio.timeout(90):
            result = await probe()
    except Exception as error:
        result = safe_error(error)
    return {**result, "elapsed_seconds": round(time.monotonic() - started, 2)}


async def database(settings: Settings) -> dict[str, Any]:
    engine = create_async_engine(settings.db_url, connect_args={})
    try:
        async with engine.connect() as connection:
            tables = await connection.run_sync(lambda conn: inspect(conn).get_table_names())
            required = {
                "research_tasks",
                "research_events",
                "research_papers",
                "research_evidence",
                "user_memories",
            }
            await connection.execute(text("CREATE TEMP TABLE openthesis_env_probe (value INTEGER)"))
            await connection.execute(text("INSERT INTO openthesis_env_probe VALUES (1)"))
            writable = await connection.scalar(text("SELECT value FROM openthesis_env_probe")) == 1
            await connection.rollback()
            missing = sorted(required - set(tables))
            return {
                "status": "passed" if writable and not missing else "failed",
                "temporary_table_read_write": writable,
                "missing_business_tables": missing,
                "business_rows_modified": False,
            }
    finally:
        await engine.dispose()


async def local_server(settings: Settings) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=2, follow_redirects=False) as client:
        try:
            response = await client.get("http://127.0.0.1:8000/health")
        except httpx.ConnectError:
            return {"status": "not_running"}
        response.raise_for_status()
        payload = response.json()
        keys = {
            "mode": settings.mode,
            "guidance_backend": settings.guidance_backend,
            "knowledge_backend": settings.knowledge_backend,
            "guidance_enabled": settings.guidance_enabled,
        }
        return {
            "status": "passed" if payload.get("status") == "ok" else "failed",
            "configuration_matches_disk": all(
                payload.get(key) == value for key, value in keys.items()
            ),
            "cloud_knowledge_available": payload.get("cloud_knowledge_available") is True,
            "running_mode": payload.get("mode")
            if payload.get("mode") in {"live", "demo"}
            else "unknown",
        }


async def model(settings: Settings) -> dict[str, Any]:
    if not settings.openai_api_key:
        return {"status": "not_configured"}
    async with AsyncOpenAI(
        api_key=settings.openai_api_key.get_secret_value(),
        base_url=settings.model_base_url,
        timeout=40,
        max_retries=0,
    ) as client:
        response = await client.responses.create(
            model=settings.model,
            input='Return the JSON object {"status":"ok"}.',
            max_output_tokens=128,
            reasoning={"effort": "none"},
            store=False,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "environment_check",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"status": {"type": "string", "enum": ["ok"]}},
                        "required": ["status"],
                        "additionalProperties": False,
                    },
                }
            },
        )
        valid = False
        try:
            valid = json.loads(response.output_text) == {"status": "ok"}
        except ValueError:
            pass
        return {
            "status": "passed" if valid and response.status == "completed" else "failed",
            "responses_api_reachable": True,
            "minimal_structured_output_valid": valid,
            "probe_reasoning_effort": "none",
            "configured_reasoning_effort": settings.model_reasoning_effort,
            "total_tokens": response.usage.total_tokens if response.usage else None,
            "academic_answer_quality_measured": False,
        }


async def dify(settings: Settings) -> dict[str, Any]:
    if not all((settings.dify_base_url, settings.guidance_dataset_id, settings.dify_api_key)):
        return {"status": "not_configured"}
    async with httpx.AsyncClient() as http:
        client = DifyClient(
            http,
            settings.dify_base_url,
            settings.guidance_dataset_id,
            settings.dify_api_key.get_secret_value(),
        )
        payload = await client._request("GET", "/documents", params={"page": 1, "limit": 100})
        documents = payload.get("data", [])
        active = [row for row in documents if row.get("enabled") and not row.get("archived")]
        shapes = []
        service = GuidanceService()
        for row in active[:5]:
            segments = await client._request(
                "GET", f"/documents/{row['id']}/segments", params={"page": 1, "limit": 100}
            )
            items = segments.get("data", [])
            mapped_ids = set()
            for segment in items:
                if segment.get("enabled", True):
                    units, _ = service.map_hits([{"segment": segment}])
                    mapped_ids.update(unit.id for unit in units)
            shapes.append(
                {
                    "file_extension": Path(row.get("name", "")).suffix.lower()
                    if Path(row.get("name", "")).suffix.lower() in {".txt", ".md"}
                    else "other",
                    "index_completed": row.get("indexing_status") == "completed",
                    "segment_count_on_first_page": len(items),
                    "segments_have_more": bool(segments.get("has_more")),
                    "unique_mapped_unit_count": len(mapped_ids),
                }
            )
        started = time.monotonic()
        hits = await client.retrieve("如何识别论文核心贡献")
        retrieval_seconds = round(time.monotonic() - started, 2)
        units, rejected = service.map_hits(hits)
        return {
            "status": "passed" if units else "failed",
            "credentials_and_dataset_access": True,
            "active_in_current_configuration": settings.guidance_enabled
            and settings.guidance_backend == "dify",
            "listed_documents": len(documents),
            "active_documents": len(active),
            "documents_have_more": bool(payload.get("has_more")),
            "active_document_shapes": shapes,
            "retrieval_hit_count": len(hits),
            "verified_mapping_count": len(units),
            "mapping_rejected_count": rejected,
            "retrieval_seconds": retrieval_seconds,
            "within_production_five_second_budget": retrieval_seconds <= 5,
            "fixed_public_method_query_only": True,
        }


async def arxiv(settings: Settings) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": settings.contact}) as http:
        papers = await ArxivClient(http).search("id:2210.03629", 1)
        return {"status": "passed" if papers else "failed", "result_count": len(papers)}


async def tools_probe(settings: Settings) -> dict[str, Any]:
    if not settings.research_mcp_enabled:
        return {"status": "disabled"}
    async with research_client(settings) as client:
        if client is None:
            return {"status": "failed"}

        async def openalex() -> dict[str, Any]:
            result = await client.search("ReAct Synergizing Reasoning and Acting", limit=1)
            return {
                "status": "passed" if result.works else "failed",
                "result_count": len(result.works),
            }

        async def firecrawl() -> dict[str, Any]:
            result = await client.search_web("site:docs.dify.ai knowledge", limit=1)
            return {
                "status": "passed" if result.results else "failed",
                "result_count": len(result.results),
            }

        async def docling() -> dict[str, Any]:
            result = await client.parse("2210.03629v3", page_end=1)
            return {
                "status": "passed" if any(page.text.strip() for page in result.pages) else "failed",
                "parsed_pages": len(result.pages),
                "tables": len(result.tables),
                "ocr_enabled": result.ocr_enabled,
            }

        values = await asyncio.gather(timed(openalex), timed(firecrawl), timed(docling))
        return {
            "status": "passed",
            "stdio_initialization_and_tool_contract": True,
            **dict(zip(["openalex", "firecrawl", "docling"], values, strict=True)),
        }


async def run(network: bool, tools: bool) -> dict[str, Any]:
    settings = Settings()
    result: dict[str, Any] = {
        "scope": "environment_connectivity_not_research_quality",
        "checked_at": datetime.now(UTC).isoformat(),
        "configuration": configuration_report(settings),
        "network_checks_requested": network,
        "secrets_or_provider_bodies_saved": False,
        "env_modified": False,
    }
    env_text = await asyncio.to_thread(Path(".env").read_text)
    keys = re.findall(r"^\s*(?:export\s+)?(OPENTHESIS_[A-Z_]+)\s*=", env_text, re.M)
    known = {"OPENTHESIS_" + key.upper() for key in type(settings).model_fields}
    result["duplicate_known_env_keys"] = sorted(
        key for key, count in Counter(keys).items() if count > 1 and key in known
    )
    probes: dict[str, Callable[[], Awaitable[dict[str, Any]]]] = {
        "database": lambda: database(settings),
        "local_server": lambda: local_server(settings),
    }
    if network:
        probes.update(
            model=lambda: model(settings),
            dify=lambda: dify(settings),
            arxiv=lambda: arxiv(settings),
        )
        if tools:
            probes["research_tools"] = lambda: tools_probe(settings)
    values = await asyncio.gather(*(timed(probe) for probe in probes.values()))
    result["checks"] = dict(zip(probes, values, strict=True))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--network",
        action="store_true",
        help="Call configured external providers (may consume credits)",
    )
    parser.add_argument(
        "--tools", action="store_true", help="Also test MCP providers; requires --network"
    )
    parser.add_argument("--output", type=Path, default=Path("data/environment-check.json"))
    args = parser.parse_args()
    if args.tools and not args.network:
        parser.error("--tools requires --network")
    try:
        result = asyncio.run(run(args.network, args.tools))
    except Exception as error:
        result = {
            "scope": "environment_connectivity_not_research_quality",
            "configuration": safe_error(error),
        }
    emit_report(result, args.output)
    checks = list(result.get("checks", {}).values())
    nested = result.get("checks", {}).get("research_tools", {})
    checks.extend(nested[key] for key in ("openalex", "firecrawl", "docling") if key in nested)
    failed = result.get("configuration", {}).get("status") == "failed" or any(
        check.get("status") == "failed" for check in checks
    )
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
