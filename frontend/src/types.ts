export type RunStatus =
  | "queued"
  | "decomposing"
  | "planning"
  | "searching"
  | "fetching"
  | "tracing"
  | "verifying"
  | "comparing"
  | "completed"
  | "completed_with_gaps"
  | "failed"
  | "cancelled";

export type DatePrecision = "datetime" | "day" | "month" | "year" | "unknown";
export type SourceType =
  | "primary_evidence"
  | "reporting"
  | "commentary"
  | "syndication"
  | "unknown";
export type RelationshipBasis =
  | "citation"
  | "hyperlink"
  | "wording_match"
  | "qualified_inference"
  | "unknown";
export type VerificationStatus = "pass" | "fail" | "unknown";
export type RelationshipLabel =
  | "repeated"
  | "rounded"
  | "changed"
  | "misquoted"
  | "unresolved";
export type OutcomeStatus =
  | "earliest_source_found"
  | "no_original_source_found"
  | "partial_with_gaps"
  | "failed";

export type ResearchMode = "fast" | "deep";

export interface ResearchRunRequest {
  original_claim: string;
  research_mode?: ResearchMode;
  context?: string | null;
  region?: string | null;
  language?: string | null;
  date_range?: string | null;
}

export interface AtomicStatement {
  statement_id: string;
  text: string;
  statement_type: "factual_claim" | "opinion_or_comparison" | "attribution" | "unclear";
  checkability_notes: string;
}

export interface ClaimBreakdown {
  original_claim: string;
  statements: AtomicStatement[];
  ambiguity_notes: string[];
  search_variants: string[];
  normalization_notes: string[];
}

export interface PlannedQuery {
  query_id: string;
  statement_id: string;
  query: string;
  purpose: string;
  target_source_type: SourceType;
  domain_type: "web" | "news" | "research_paper";
  layer: string;
}

export interface ResearchPlan {
  queries: PlannedQuery[];
  max_fetches: number;
  max_citation_depth: number;
  stop_conditions: string[];
}

export interface SearchActivity {
  activity_id: string;
  tool_name: "search" | "fetch_content" | "run_deep_research_async" | "get_deep_research";
  query_or_urls: string;
  purpose: string;
  started_at: string;
  ended_at: string | null;
  duration_ms: number | null;
  status: "running" | "succeeded" | "empty" | "failed";
  result_count: number;
  summary: string;
  error_summary: string | null;
}

export interface SourceRecord {
  source_id: string;
  title: string | null;
  author: string | null;
  publisher: string | null;
  published_at: string | null;
  updated_at: string | null;
  date_precision: DatePrecision;
  date_basis: string;
  url: string;
  canonical_url: string | null;
  exact_quote: string | null;
  supporting_context: string | null;
  claim_statement_id: string | null;
  source_type: SourceType;
  cites_source_id: string | null;
  cited_url: string | null;
  relationship_basis: RelationshipBasis;
  verification_status: VerificationStatus;
  relationship_label: RelationshipLabel;
  reasoning_note: string;
  fetched_at: string | null;
  fetch_status: "fetched" | "search_only" | "failed";
  fetch_error: string | null;
  raw_text_hash: string | null;
  raw_text_length: number;
  outbound_links: string[];
}

export interface SourceEdge {
  edge_id: string;
  from_source_id: string;
  to_source_id: string | null;
  external_url: string | null;
  edge_type:
    | "cites"
    | "hyperlinks"
    | "syndicates"
    | "paraphrases"
    | "wording_match"
    | "unresolved";
  evidence: string;
  confidence: "high" | "medium" | "low";
  verification_status: VerificationStatus;
}

export interface VerificationCheck {
  check_id: string;
  target_type: "source" | "edge" | "timeline";
  target_id: string;
  check_name: string;
  status: VerificationStatus;
  explanation: string;
}

export interface VerdictItem {
  source_id: string;
  compared_to_source_id: string | null;
  label: RelationshipLabel;
  rationale: string;
  evidence_quotes: string[];
  limitations: string[];
}

export interface EarliestSourceFinding {
  found: boolean;
  source_id: string | null;
  headline: string;
  basis: string;
  caveats: string[];
}

export interface RunEvent {
  run_id: string;
  seq: number;
  timestamp: string;
  stage: RunStatus;
  event_type: string;
  summary: string;
  status: "info" | "success" | "warning" | "error";
  details: Record<string, unknown>;
}

export interface ResearchResult {
  run_id: string;
  status: RunStatus;
  original_claim: string;
  research_mode?: ResearchMode;
  context: string | null;
  region: string | null;
  language: string | null;
  date_range: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  outcome_status: OutcomeStatus;
  summary: string;
  limitations: string[];
  claim_breakdown: ClaimBreakdown | null;
  research_plan: ResearchPlan | null;
  earliest_source: EarliestSourceFinding | null;
  timeline_sources: SourceRecord[];
  undated_sources: SourceRecord[];
  excluded_sources: SourceRecord[];
  source_edges: SourceEdge[];
  verification_checks: VerificationCheck[];
  verdicts: VerdictItem[];
  activities: SearchActivity[];
  events: RunEvent[];
  error_message: string | null;
}

export interface CreateRunResponse {
  run_id: string;
  status: RunStatus;
  original_claim: string;
  created_at: string;
}

export interface RunSummaryItem {
  run_id: string;
  status: RunStatus;
  original_claim: string;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export const TERMINAL_STATUSES: ReadonlySet<RunStatus> = new Set([
  "completed",
  "completed_with_gaps",
  "failed",
  "cancelled",
]);
