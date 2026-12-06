import type { ResearchResult } from "../types";

interface Props {
  result: ResearchResult;
}

export function VerificationAndActivityPanel({ result }: Props) {
  const passCount = result.verification_checks.filter(
    (c) => c.status === "pass"
  ).length;
  const failCount = result.verification_checks.filter(
    (c) => c.status === "fail"
  ).length;
  const unknownCount = result.verification_checks.filter(
    (c) => c.status === "unknown"
  ).length;

  return (
    <div className="two-col-panels">
      {/* Deterministic Verification Panel */}
      <section className="panel">
        <div className="panel-header">
          <div>
            <span className="eyebrow">DETERMINISTIC PYTHON CHECKS</span>
            <h3>Verification Audit ({result.verification_checks.length})</h3>
          </div>
          <div className="meta-pills">
            <span className="verify-pill verify-pass">{passCount} PASS</span>
            <span className="verify-pill verify-fail">{failCount} FAIL</span>
            <span className="verify-pill verify-unknown">{unknownCount} UNKNOWN</span>
          </div>
        </div>

        {result.verification_checks.length === 0 ? (
          <div className="empty-inline">Checks will appear after evidence collection.</div>
        ) : (
          <div className="table-wrap">
            <table className="audit-table">
              <thead>
                <tr>
                  <th>Target</th>
                  <th>Check</th>
                  <th>Status</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {result.verification_checks.map((chk) => (
                  <tr key={chk.check_id}>
                    <td className="mono-cell">{chk.target_id}</td>
                    <td>{chk.check_name}</td>
                    <td>
                      <span className={`verify-pill verify-${chk.status}`}>
                        {chk.status.toUpperCase()}
                      </span>
                    </td>
                    <td>{chk.explanation}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* TinyFish Observed Activity Log */}
      <section className="panel">
        <div className="panel-header">
          <div>
            <span className="eyebrow">OBSERVED TINYFISH MCP ACTIVITY</span>
            <h3>Searches &amp; Page Fetches ({result.activities.length})</h3>
          </div>
        </div>

        {result.activities.length === 0 ? (
          <div className="empty-inline">
            No TinyFish tool calls recorded yet for this run.
          </div>
        ) : (
          <div className="activity-cards">
            {result.activities.map((act) => (
              <div key={act.activity_id} className="activity-card">
                <div className="activity-card-top">
                  <span className="mono-tag">{act.tool_name}</span>
                  <span className={`verify-pill verify-${act.status === "succeeded" ? "pass" : act.status === "failed" ? "fail" : "unknown"}`}>
                    {act.status.toUpperCase()}
                  </span>
                  <span className="muted-caption">
                    {act.result_count} result(s)
                    {act.duration_ms !== null ? ` · ${act.duration_ms}ms` : ""}
                  </span>
                </div>
                <div className="activity-target">{act.query_or_urls}</div>
                <div className="activity-summary">{act.summary}</div>
                {act.error_summary && (
                  <div className="activity-error">{act.error_summary}</div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
