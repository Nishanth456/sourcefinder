import {
  type RelationshipLabel,
  type ResearchResult,
  type SourceEdge,
  type SourceRecord,
} from "../types";

interface TimelineViewProps {
  result: ResearchResult;
}

const LABEL_META: Record<
  RelationshipLabel,
  { text: string; icon: string; className: string }
> = {
  repeated: { text: "REPEATED", icon: "≡", className: "badge-repeated" },
  rounded: { text: "ROUNDED", icon: "≈", className: "badge-rounded" },
  changed: { text: "CHANGED", icon: "≠", className: "badge-changed" },
  misquoted: { text: "MISQUOTED", icon: "!", className: "badge-misquoted" },
  unresolved: { text: "UNRESOLVED", icon: "?", className: "badge-unresolved" },
};

function SourceCard({
  source,
  orderLabel,
  isEarliest,
  edges,
}: {
  source: SourceRecord;
  orderLabel: string;
  isEarliest: boolean;
  edges: SourceEdge[];
}) {
  const labelInfo = LABEL_META[source.relationship_label];
  const outgoingEdges = edges.filter((e) => e.from_source_id === source.source_id);

  return (
    <article className={`source-card ${isEarliest ? "source-earliest" : ""}`}>
      <div className="source-card-header">
        <div className="source-badges">
          <span className={isEarliest ? "order-pill earliest" : "order-pill"}>
            {orderLabel}
          </span>
          <span className="type-pill">
            {source.source_type.replace(/_/g, " ").toUpperCase()}
          </span>
          <span className={`verdict-badge ${labelInfo.className}`}>
            <span aria-hidden="true">{labelInfo.icon}</span> {labelInfo.text}
          </span>
          <span className={`verify-pill verify-${source.verification_status}`}>
            {source.verification_status === "pass"
              ? "✓ QUOTE VERIFIED"
              : source.verification_status === "fail"
                ? "✕ CHECK FAILED"
                : "? UNVERIFIED"}
          </span>
        </div>
        <span className="source-id-tag">{source.source_id}</span>
      </div>

      <h4 className="source-title">
        <a href={source.url} target="_blank" rel="noopener noreferrer">
          {source.title || source.url}
        </a>
      </h4>

      <div className="source-meta-row">
        <span>
          <strong>Publisher:</strong> {source.publisher || "Unknown"}
        </span>
        <span>
          <strong>Author:</strong> {source.author || "Unknown"}
        </span>
        <span>
          <strong>Published:</strong>{" "}
          {source.published_at
            ? `${source.published_at} (${source.date_precision}, ${source.date_basis})`
            : "Date not found"}
        </span>
        {source.updated_at && (
          <span>
            <strong>Updated:</strong> {source.updated_at}
          </span>
        )}
      </div>

      {source.exact_quote ? (
        <blockquote className="exact-quote">
          <span className="quote-tag">VERBATIM QUOTE FROM FETCHED PAGE</span>
          <p>“{source.exact_quote}”</p>
        </blockquote>
      ) : (
        <div className="empty-inline">No verbatim quote recorded.</div>
      )}

      {source.reasoning_note && (
        <p className="reasoning-note">
          <strong>Evidence &amp; relationship:</strong> {source.reasoning_note}
        </p>
      )}

      {outgoingEdges.length > 0 && (
        <div className="edge-list">
          {outgoingEdges.map((edge) => (
            <div key={edge.edge_id} className="edge-chip">
              <span className="edge-type">{edge.edge_type.toUpperCase()}</span>
              <span>
                →{" "}
                {edge.to_source_id ? (
                  <strong>{edge.to_source_id}</strong>
                ) : edge.external_url ? (
                  <a
                    href={edge.external_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {edge.external_url}
                  </a>
                ) : (
                  "External / unresolved"
                )}
              </span>
              {edge.evidence && <span className="edge-evidence">({edge.evidence})</span>}
              <span className={`verify-pill verify-${edge.verification_status}`}>
                {edge.verification_status}
              </span>
            </div>
          ))}
        </div>
      )}

      <div className="source-footer">
        <a
          className="direct-link"
          href={source.url}
          target="_blank"
          rel="noopener noreferrer"
        >
          Open verified URL ↗
        </a>
        {source.fetched_at && (
          <span className="fetched-at">
            Fetched {new Date(source.fetched_at).toLocaleString()}
          </span>
        )}
      </div>
    </article>
  );
}

export function TimelineView({ result }: TimelineViewProps) {
  const earliestId = result.earliest_source?.source_id;
  const hasAnySources =
    result.timeline_sources.length > 0 || result.undated_sources.length > 0;

  return (
    <div className="results-stack">
      {/* Summary & Earliest Source Banner */}
      <section className="panel summary-panel">
        <div className="panel-header">
          <div>
            <span className="eyebrow">CLAIM SUMMARY &amp; OUTCOME</span>
            <h2>
              {result.earliest_source?.headline ||
                (result.outcome_status === "no_original_source_found"
                  ? "No original source found in this run"
                  : "Research Result")}
            </h2>
          </div>
          <span className={`outcome-pill outcome-${result.outcome_status}`}>
            {result.outcome_status.replace(/_/g, " ").toUpperCase()}
          </span>
        </div>

        <div className="preserved-claim-box">
          <span className="quote-tag">PRESERVED USER INPUT</span>
          <p className="preserved-claim-text">{result.original_claim}</p>
        </div>

        <p className="summary-text">{result.summary}</p>

        {result.earliest_source && (
          <div className="earliest-basis-box">
            <strong>
              {result.earliest_source.found
                ? "Earliest-source basis:"
                : "Best finding & basis in this run:"}
            </strong>{" "}
            {result.earliest_source.basis}
          </div>
        )}

        {result.limitations.length > 0 && (
          <div className="limitations-box">
            <strong>Limitations &amp; research gaps:</strong>
            <ul>
              {result.limitations.map((lim, i) => (
                <li key={i}>{lim}</li>
              ))}
            </ul>
          </div>
        )}
      </section>

      {/* Claim Decomposition & Query Plan */}
      {result.claim_breakdown && (
        <section className="panel">
          <div className="panel-header">
            <div>
              <span className="eyebrow">STAGE 1 &amp; 2 · DECOMPOSITION &amp; QUERIES</span>
              <h3>Checkable Statements &amp; Search Variants</h3>
            </div>
          </div>

          <div className="two-col">
            <div>
              <h4>Atomic Statements</h4>
              <ul className="clean-list">
                {result.claim_breakdown.statements.map((st) => (
                  <li key={st.statement_id} className="statement-item">
                    <span className="mono-tag">{st.statement_id}</span>
                    <div>
                      <div>{st.text}</div>
                      <small>
                        {st.statement_type.replace(/_/g, " ")}
                        {st.checkability_notes ? ` — ${st.checkability_notes}` : ""}
                      </small>
                    </div>
                  </li>
                ))}
              </ul>
              {result.claim_breakdown.ambiguity_notes.length > 0 && (
                <div className="note-box">
                  <strong>Ambiguity &amp; framing notes:</strong>
                  <ul>
                    {result.claim_breakdown.ambiguity_notes.map((n, i) => (
                      <li key={i}>{n}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            <div>
              <h4>Search Variants &amp; Planned Queries</h4>
              <div className="variant-chips">
                {result.claim_breakdown.search_variants.map((v, i) => (
                  <span key={i} className="variant-chip">
                    {v}
                  </span>
                ))}
              </div>
              {result.research_plan && (
                <ul className="clean-list query-list">
                  {result.research_plan.queries.map((q) => (
                    <li key={q.query_id}>
                      <span className="mono-tag">{q.query_id}</span>{" "}
                      <strong>{q.query}</strong>
                      <small>
                        {" "}
                        ({q.domain_type}) — {q.purpose}
                      </small>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Chronological Source Timeline */}
      <section className="panel">
        <div className="panel-header">
          <div>
            <span className="eyebrow">CHRONOLOGICAL SOURCE TIMELINE</span>
            <h3>
              Verified Sources ({result.timeline_sources.length} dated
              {result.undated_sources.length > 0
                ? `, ${result.undated_sources.length} undated`
                : ""}
              )
            </h3>
          </div>
        </div>

        {!hasAnySources ? (
          <div className="empty-box">
            <strong>No original source found in this run.</strong>
            <p>
              No candidate pages passed deterministic fetch and verbatim quote
              verification. See the verification checks and TinyFish activity log
              below for what was searched and fetched.
            </p>
          </div>
        ) : (
          <div className="timeline-list">
            {result.timeline_sources.map((src, idx) => {
              const isEarliest =
                earliestId !== null && earliestId !== undefined
                  ? src.source_id === earliestId
                  : idx === 0;
              const orderLabel = isEarliest
                ? result.earliest_source?.found
                  ? "EARLIEST VERIFIED IN THIS RUN"
                  : "BEST / EARLIEST VERIFIED FOUND"
                : `LATER SOURCE #${idx + 1}`;
              return (
                <SourceCard
                  key={src.source_id}
                  source={src}
                  orderLabel={orderLabel}
                  isEarliest={isEarliest}
                  edges={result.source_edges}
                />
              );
            })}
          </div>
        )}

        {result.undated_sources.length > 0 && (
          <div className="undated-section">
            <h4>Undated / Ordering Uncertain ({result.undated_sources.length})</h4>
            <p className="muted-caption">
              These verified pages did not expose a reliable original publication
              date and are kept out of strict chronological order.
            </p>
            <div className="timeline-list">
              {result.undated_sources.map((src) => (
                <SourceCard
                  key={src.source_id}
                  source={src}
                  orderLabel="UNDATED VERIFIED"
                  isEarliest={false}
                  edges={result.source_edges}
                />
              ))}
            </div>
          </div>
        )}

        {result.excluded_sources.length > 0 && (
          <details className="excluded-disclosure">
            <summary>
              Excluded candidates that failed verification (
              {result.excluded_sources.length})
            </summary>
            <div className="timeline-list">
              {result.excluded_sources.map((src) => (
                <SourceCard
                  key={src.source_id}
                  source={src}
                  orderLabel="EXCLUDED CANDIDATE"
                  isEarliest={false}
                  edges={result.source_edges}
                />
              ))}
            </div>
          </details>
        )}
      </section>
    </div>
  );
}
