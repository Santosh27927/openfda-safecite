from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.medication import clean_medication_name

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class LookupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    selected_medication: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]] = None
    selection_token: Optional[Annotated[str, StringConstraints(min_length=20, max_length=2000)]] = None
    include_raw: bool = False


class EvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    medication_name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    include_raw: bool = False

    @field_validator("medication_name")
    @classmethod
    def validate_medication_name(cls, value: str) -> str:
        return clean_medication_name(value)


class SourceStatus(BaseModel):
    status: Literal["success", "no_matches", "failed", "not_requested"]
    displayed_count: int = 0
    total_count: Optional[int] = None
    fetched_at: Optional[str] = None
    last_updated: Optional[str] = None
    error_code: Optional[str] = None
    cached: bool = False


class Sources(BaseModel):
    recalls: SourceStatus
    labels: SourceStatus


class Citation(BaseModel):
    marker: str
    source_type: Literal["recall", "label"]
    source_id: NonEmpty
    record_key: NonEmpty
    section: Optional[str] = None
    score: float = Field(ge=0, le=1)
    excerpt: NonEmpty


class EvidenceRecord(BaseModel):
    record_key: NonEmpty
    source_type: Literal["recall", "label"]
    source_id: NonEmpty
    endpoint: str
    fetched_at: str
    source_last_updated: Optional[str] = None
    display: dict[str, object]
    raw: dict[str, object] = Field(default_factory=dict)


class LookupResponse(BaseModel):
    state: Literal[
        "answered", "evidence_only", "needs_clarification", "unsupported_query", "no_matches",
        "insufficient_confidence", "partial", "failed",
    ]
    code: Optional[str] = None
    answer_markdown: Optional[str] = None
    safety_notice: Optional[str] = None
    message: Optional[str] = None
    clarification_message: Optional[str] = None
    resolved_medication: Optional[str] = None
    selection_token: Optional[str] = None
    candidates: list[str] = Field(default_factory=list)
    refusal_reason: Optional[str] = None
    top_score: Optional[float] = None
    threshold: Optional[float] = None
    citations: list[Citation] = Field(default_factory=list)
    sources: Sources
    records: list[EvidenceRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    requested_topics: list[str] = Field(default_factory=list)
    unanswered_topics: list[str] = Field(default_factory=list)
    retrieved_record_count: int = Field(default=0, ge=0)


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready"]
    environment: str
    fireworks_configured: bool
    fireworks_validated: Optional[bool] = None
    openfda_api_key_configured: bool
    rate_limit_backend: Literal["memory"]


class ImageExtractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image_base64: NonEmpty
    mime_type: Literal["image/jpeg", "image/png"]
    consent: bool


class ImageExtractionResponse(BaseModel):
    text: NonEmpty
    candidates: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RawRecordResponse(BaseModel):
    source_type: Literal["recall", "label"]
    source_id: NonEmpty
    raw: dict[str, object]
