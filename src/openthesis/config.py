from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class ResearchToolSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OPENTHESIS_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    artifact_dir: Path = Path("data/papers")
    max_pdf_bytes: int = Field(default=15_000_000, ge=1000, le=50_000_000)
    max_pdf_pages: int = Field(default=150, ge=1, le=150)
    contact: str = "OpenThesis/0.1 (local research workbench)"
    mcp_timeout_seconds: float = Field(default=240, ge=5, le=600)
    openalex_api_key: SecretStr | None = None
    firecrawl_api_key: SecretStr | None = None
    firecrawl_transport: Literal["cli", "api"] = "cli"
    docling_ocr: bool = False
    docling_memory_mb: int = Field(default=3072, ge=512, le=8192)
    docling_artifacts_path: Path | None = None

    @field_validator("openalex_api_key", "firecrawl_api_key", mode="before")
    @classmethod
    def empty_tool_secret(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value


class Settings(ResearchToolSettings):
    mode: Literal["live", "demo"] = "live"
    database_url: SecretStr = SecretStr("sqlite+aiosqlite:///./data/openthesis.db")
    model: str = "gpt-4.1-mini"
    model_base_url: str | None = None
    model_reasoning_effort: Literal["none", "low", "medium", "high", "max"] | None = None
    openai_api_key: SecretStr | None = None
    report_model: str = ""
    report_model_base_url: str | None = None
    report_model_api_key: SecretStr | None = None
    report_model_reasoning_effort: Literal["none", "low", "medium", "high", "max"] | None = None
    training_capture_enabled: bool = False
    training_capture_dir: Path = Path("data/training/captures")
    knowledge_backend: Literal["local", "dify"] = "local"
    guidance_backend: Literal["local", "dify"] = "local"
    guidance_enabled: bool = True
    guidance_dataset_id: str = ""
    dify_base_url: str = ""
    dify_dataset_id: str = ""
    dify_api_key: SecretStr | None = None
    dify_index_timeout: float = Field(default=90, ge=1, le=600)
    worker_poll_seconds: float = Field(default=1, gt=0)
    lease_seconds: float = Field(default=60, ge=3)
    max_pdf_memory_mb: int = Field(default=512, ge=128, le=2048)
    research_mcp_enabled: bool = False
    conversations_enabled: bool = True
    context_conversation_bytes: int = Field(default=6000, ge=1000, le=20000)
    context_report_bytes: int = Field(default=6000, ge=1000, le=20000)
    context_report_window_bytes: int = Field(default=1200, ge=400, le=8000)
    context_max_input_bytes: int = Field(default=48000, ge=16000, le=256000)
    context_workspace_bytes: int = Field(default=12000, ge=4000, le=24000)
    context_tool_output_bytes: int = Field(default=8000, ge=2000, le=16000)
    context_window_budget_tokens: int = Field(default=64000, ge=24000, le=300000)
    context_output_tokens: int = Field(default=5000, ge=1000, le=10000)
    context_overhead_tokens: int = Field(default=4096, ge=2048, le=16000)

    @model_validator(mode="after")
    def context_configuration(self) -> "Settings":
        if (
            self.context_max_input_bytes + self.context_output_tokens + self.context_overhead_tokens
            > self.context_window_budget_tokens
        ):
            raise ValueError("Conservative input/output reserves exceed the context window budget")
        if (
            self.context_workspace_bytes + self.context_tool_output_bytes + 8000
            > self.context_max_input_bytes
        ):
            raise ValueError(
                "Context must leave room for instructions, schemas and a tool exchange"
            )
        return self

    @field_validator("openai_api_key", "dify_api_key", "report_model_api_key", mode="before")
    @classmethod
    def empty_secret(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("model_reasoning_effort", "report_model_reasoning_effort", mode="before")
    @classmethod
    def empty_reasoning_effort(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("database_url")
    @classmethod
    def database_configuration(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        normalized = (
            raw.replace("postgresql://", "postgresql+asyncpg://", 1)
            if raw.startswith("postgresql://")
            else raw
        )
        try:
            parsed = make_url(normalized)
            if parsed.drivername not in {"sqlite+aiosqlite", "postgresql+asyncpg"}:
                raise ValueError
            if parsed.drivername == "sqlite+aiosqlite" and any(
                item is not None
                for item in (parsed.host, parsed.username, parsed.password, parsed.port)
            ):
                raise ValueError
        except (ValueError, ArgumentError):
            raise ValueError(
                "Database URL must use sqlite+aiosqlite or postgresql+asyncpg"
            ) from None
        return value

    @field_validator("model", "report_model", "dify_dataset_id", "guidance_dataset_id")
    @classmethod
    def model_name(cls, value: str) -> str:
        return value.strip()

    @field_validator("dify_base_url")
    @classmethod
    def dify_address(cls, value: str) -> str:
        value = value.strip()
        if value:
            try:
                parts = urlsplit(value)
                if (
                    parts.scheme not in {"http", "https"}
                    or not parts.hostname
                    or parts.query
                    or parts.fragment
                    or parts.username
                    or parts.password
                ):
                    raise ValueError
                _ = parts.port
            except ValueError:
                raise ValueError(
                    "Dify base URL must be an HTTP(S) Service API address without credentials"
                ) from None
        return value

    @model_validator(mode="after")
    def knowledge_configuration(self) -> "Settings":
        if self.knowledge_backend == "dify" and not all(
            (self.dify_base_url, self.dify_dataset_id, self.dify_api_key)
        ):
            raise ValueError("Dify requires base URL, dataset ID and API key")
        if (
            self.guidance_enabled
            and self.guidance_backend == "dify"
            and not all((self.dify_base_url, self.guidance_dataset_id, self.dify_api_key))
        ):
            raise ValueError("Dify guidance requires base URL, guidance dataset ID and API key")
        if (
            self.guidance_enabled
            and self.guidance_backend == "dify"
            and self.knowledge_backend == "dify"
            and self.guidance_dataset_id == self.dify_dataset_id
        ):
            raise ValueError("Dify guidance and paper evidence require separate datasets")
        return self

    @model_validator(mode="after")
    def report_model_configuration(self) -> "Settings":
        if not self.report_model and any(
            (
                self.report_model_base_url,
                self.report_model_api_key,
                self.report_model_reasoning_effort,
            )
        ):
            raise ValueError("Report model overrides require a report model name")
        if self.report_model_base_url and not self.report_model_api_key:
            raise ValueError("A separate report endpoint requires its own explicit API key")
        return self

    @field_validator("model_base_url", "report_model_base_url", mode="before")
    @classmethod
    def model_address(cls, value: Any) -> str | None:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("Model base URL must be an HTTP(S) address without credentials")
        value = value.strip()
        if not value:
            return None
        try:
            parts = urlsplit(value)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.query
                or parts.fragment
                or parts.username
                or parts.password
            ):
                raise ValueError
            _ = parts.port
        except ValueError:
            raise ValueError(
                "Model base URL must be an HTTP(S) address without credentials"
            ) from None
        return value

    @property
    def db_url(self) -> str:
        url = self.database_url.get_secret_value()
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url
