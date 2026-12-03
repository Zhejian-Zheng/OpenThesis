"""Validated commands for the persistent local research conversation."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from openthesis.domain import ResearchRequest

Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ArtifactRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: UUID
    revision: int | None = Field(default=None, ge=1)
    claim_id: str | None = Field(default=None, min_length=1, max_length=100)
    payload_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    report_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def fixed_version(self) -> "ArtifactRef":
        if self.revision is None and (self.claim_id is not None or self.payload_hash is not None):
            raise ValueError("主张与版本哈希必须携带明确 revision")
        if self.revision is not None and self.report_hash is not None:
            raise ValueError("产物 revision 与旧报告 report_hash 不能混用")
        return self


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=200)
    topic_id: UUID | None = None
    task_id: UUID | None = None


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: Content
    idempotency_key: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    request: ResearchRequest | None = None
    artifact_ref: ArtifactRef | None = None
    source_policy: Literal["existing", "allow_new"] = "existing"

    @model_validator(mode="after")
    def bind_topic(self) -> "MessageInput":
        if self.request is not None and self.request.topic != self.content:
            raise ValueError("request.topic 必须与本轮 content 相同")
        return self
