"""Domain and API Pydantic schemas for Reality Check Engine."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

RunStatus = Literal[
    "queued",
    "decomposing",
    "planning",
    "searching",
    "fetching",
    "tracing",
    "verifying",
    "comparing",
    "completed",
    "completed_with_gaps",
    "failed",
    "cancelled",
]

DatePrecision = Literal["datetime", "day", "month", "year", "unknown"]
SourceType = Literal["primary_evidence", "reporting", "commentary", "syndication", "unknown"]
RelationshipBasis = Literal["citation", "hyperlink", "wording_match", "qualified_inference", "unknown"]
VerificationStatus = Literal["pass", "fail", "unknown"]
RelationshipLabel = Literal["repeated", "rounded", "changed", "misquoted", "unresolved"]
OutcomeStatus = Literal[
    "earliest_source_found",
    "no_original_source_found",
    "partial_with_gaps",
    "failed",
]


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


class ResearchRunRequest(BaseModel):
    """Input payload to start a single-claim investigation."""

    original_claim: str = Field(..., min_length=1, max_length=2000)
    research_mode: Literal["fast", "deep"] = "fast"
    context: str | None = Field(default=None, max_length=1000)
    region: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=32)
    date_range: str | None = Field(default=None, max_length=128)

    @field_validator("original_claim")
    @classmethod
    def ensure_non_blank_claim(cls, value: str) -> str:
        """Reject whitespace-only input without mutating the submitted string."""
        if not value.strip():
            raise ValueError("Claim cannot be blank.")
        return value


class AtomicStatement(BaseModel):
    """A single independently checkable statement derived from the claim."""

    statement_id: str
    text: str
    statement_type: Literal["factual_claim", "opinion_or_comparison", "attribution", "unclear"] = "factual_claim"
    checkability_notes: str = ""


class ClaimBreakdown(BaseModel):
    """Stage 1 output: preserved claim, statements, ambiguity, and query variants."""

    original_claim: str
    statements: list[AtomicStatement] = Field(default_factory=list)
    ambiguity_notes: list[str] = Field(default_factory=list)
    search_variants: list[str] = Field(default_factory=list)
    normalization_notes: list[str] = Field(default_factory=list)


class PlannedQuery(BaseModel):
    """A bounded search query prepared by the Research Planner."""

    query_id: str
    statement_id: str
    query: str
    purpose: str
    target_source_type: SourceType = "unknown"
    domain_type: Literal["web", "news", "research_paper"] = "web"
    layer: str = "exact_or_variant"


class ResearchPlan(BaseModel):
    """Stage 2 query plan with explicit bounds and stop conditions."""

    queries: list[PlannedQuery] = Field(default_factory=list)
    max_fetches: int = 14
    max_citation_depth: int = 3
    stop_conditions: list[str] = Field(default_factory=list)


class SearchActivity(BaseModel):
    """Observed TinyFish tool activity safe for UI display."""

    activity_id: str
    tool_name: Literal["search", "fetch_content", "run_deep_research_async", "get_deep_research"]
    query_or_urls: str
    purpose: str = ""
    started_at: str
    ended_at: str | None = None
    duration_ms: int | None = None
    status: Literal["running", "succeeded", "empty", "failed"] = "running"
    result_count: int = 0
    summary: str = ""
    error_summary: str | None = None


class SourceRecord(BaseModel):
    """One deduplicated source discovered and evaluated in a run."""

    source_id: str
    title: str | None = None
    author: str | None = None
    publisher: str | None = None
    published_at: str | None = None
    updated_at: str | None = None
    date_precision: DatePrecision = "unknown"
    date_basis: str = "unknown"
    url: str
    canonical_url: str | None = None
    exact_quote: str | None = None
    supporting_context: str | None = None
    claim_statement_id: str | None = None
    source_type: SourceType = "unknown"
    cites_source_id: str | None = None
    cited_url: str | None = None
    relationship_basis: RelationshipBasis = "unknown"
    verification_status: VerificationStatus = "unknown"
    relationship_label: RelationshipLabel = "unresolved"
    reasoning_note: str = ""
    fetched_at: str | None = None
    fetch_status: Literal["fetched", "search_only", "failed"] = "search_only"
    fetch_error: str | None = None
    raw_text_hash: str | None = None
    raw_text_length: int = 0
    outbound_links: list[str] = Field(default_factory=list)


class SourceEdge(BaseModel):
    """Directed relationship edge from a later source to an earlier/referenced source."""

    edge_id: str
    from_source_id: str
    to_source_id: str | None = None
    external_url: str | None = None
    edge_type: Literal[
        "cites",
        "hyperlinks",
        "syndicates",
        "paraphrases",
        "wording_match",
        "unresolved",
    ] = "unresolved"
    evidence: str = ""
    confidence: Literal["high", "medium", "low"] = "low"
    verification_status: VerificationStatus = "unknown"


class VerificationCheck(BaseModel):
    """Result of one deterministic verification rule."""

    check_id: str
    target_type: Literal["source", "edge", "timeline"]
    target_id: str
    check_name: str
    status: VerificationStatus
    explanation: str


class VerdictItem(BaseModel):
    """Evidence-linked wording comparison for a source or source edge."""

    source_id: str
    compared_to_source_id: str | None = None
    label: RelationshipLabel
    rationale: str
    evidence_quotes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class EarliestSourceFinding(BaseModel):
    """Qualified earliest-source conclusion for the run."""

    found: bool = False
    source_id: str | None = None
    headline: str
    basis: str
    caveats: list[str] = Field(default_factory=list)


class RunEvent(BaseModel):
    """Real-time sanitized progress event streamed to the frontend via SSE."""

    run_id: str
    seq: int
    timestamp: str = Field(default_factory=utc_now_iso)
    stage: RunStatus
    event_type: str
    summary: str
    status: Literal["info", "success", "warning", "error"] = "info"
    details: dict[str, Any] = Field(default_factory=dict)


class ResearchResult(BaseModel):
    """Complete run state and structured output returned by the API."""

    run_id: str
    status: RunStatus
    original_claim: str
    research_mode: Literal["fast", "deep"] = "fast"
    context: str | None = None
    region: str | None = None
    language: str | None = None
    date_range: str | None = None
    created_at: str
    updated_at: str
    completed_at: str | None = None
    outcome_status: OutcomeStatus = "partial_with_gaps"
    summary: str = ""
    limitations: list[str] = Field(default_factory=list)
    claim_breakdown: ClaimBreakdown | None = None
    research_plan: ResearchPlan | None = None
    earliest_source: EarliestSourceFinding | None = None
    timeline_sources: list[SourceRecord] = Field(default_factory=list)
    undated_sources: list[SourceRecord] = Field(default_factory=list)
    excluded_sources: list[SourceRecord] = Field(default_factory=list)
    source_edges: list[SourceEdge] = Field(default_factory=list)
    verification_checks: list[VerificationCheck] = Field(default_factory=list)
    verdicts: list[VerdictItem] = Field(default_factory=list)
    activities: list[SearchActivity] = Field(default_factory=list)
    events: list[RunEvent] = Field(default_factory=list)
    error_message: str | None = None


class CreateRunResponse(BaseModel):
    """Response from POST /api/research-runs."""

    run_id: str
    status: RunStatus
    original_claim: str
    created_at: str
