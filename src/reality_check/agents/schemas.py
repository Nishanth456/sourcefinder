"""Structured ADK agent I/O schemas for intermediate workflow stages."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from reality_check.models.schemas import (
    AtomicStatement,
    DatePrecision,
    PlannedQuery,
    RelationshipBasis,
    RelationshipLabel,
    SourceType,
)


class DecomposerAgentOutput(BaseModel):
    """Schema returned by ClaimDecomposerAgent."""

    statements: list[AtomicStatement] = Field(default_factory=list)
    ambiguity_notes: list[str] = Field(default_factory=list)
    search_variants: list[str] = Field(default_factory=list)
    normalization_notes: list[str] = Field(default_factory=list)


class PlannerAgentOutput(BaseModel):
    """Schema returned by ResearchPlannerAgent."""

    queries: list[PlannedQuery] = Field(default_factory=list)
    stop_conditions: list[str] = Field(default_factory=list)


class DecomposeAndPlanOutput(BaseModel):
    """Combined Stage 1 + Stage 2 output to minimize LLM calls."""

    statements: list[AtomicStatement] = Field(default_factory=list)
    ambiguity_notes: list[str] = Field(default_factory=list)
    search_variants: list[str] = Field(default_factory=list)
    normalization_notes: list[str] = Field(default_factory=list)
    queries: list[PlannedQuery] = Field(default_factory=list)
    stop_conditions: list[str] = Field(default_factory=list)


class CandidateSourceOutput(BaseModel):
    """One candidate source proposed by EvidenceResearchAgent."""

    url: str
    title: str | None = None
    author: str | None = None
    publisher: str | None = None
    published_at: str | None = None
    updated_at: str | None = None
    date_precision: DatePrecision = "unknown"
    date_basis: str = "unknown"
    exact_quote: str | None = None
    supporting_context: str | None = None
    claim_statement_id: str | None = None
    source_type: SourceType = "unknown"
    cited_url: str | None = None
    relationship_basis: RelationshipBasis = "unknown"
    reasoning_note: str = ""


class CandidateEdgeOutput(BaseModel):
    """One candidate citation/relationship edge proposed by EvidenceResearchAgent."""

    from_url: str
    to_url: str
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


class ResearchAgentOutput(BaseModel):
    """Schema returned by EvidenceResearchAgent after TinyFish search/fetch."""

    sources: list[CandidateSourceOutput] = Field(default_factory=list)
    edges: list[CandidateEdgeOutput] = Field(default_factory=list)
    research_gaps: list[str] = Field(default_factory=list)
    stop_reason: str = ""


class VerdictItemOutput(BaseModel):
    """Per-source wording verdict returned by VerdictAgent."""

    source_id: str
    compared_to_source_id: str | None = None
    label: RelationshipLabel = "unresolved"
    rationale: str
    evidence_quotes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class VerdictAgentOutput(BaseModel):
    """Schema returned by VerdictAgent based strictly on verified records."""

    outcome_status: Literal["earliest_source_found", "no_original_source_found", "partial_with_gaps"]
    earliest_source_id: str | None = None
    earliest_headline: str
    earliest_basis: str
    earliest_caveats: list[str] = Field(default_factory=list)
    summary: str
    verdicts: list[VerdictItemOutput] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
