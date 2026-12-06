import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  cancelResearchRun,
  createResearchRun,
  getResearchRun,
  listResearchRuns,
  subscribeRunEvents,
} from "./api";
import { ProcessTracker } from "./components/ProcessTracker";
import { TimelineView } from "./components/TimelineView";
import { VerificationAndActivityPanel } from "./components/VerificationAndActivityPanel";
import {
  TERMINAL_STATUSES,
  type ResearchMode,
  type ResearchResult,
  type RunEvent,
  type RunSummaryItem,
} from "./types";

const EXAMPLE_CLAIM = "Banglore is the next silicon valley";

export function App() {
  const [claim, setClaim] = useState(EXAMPLE_CLAIM);
  const [researchMode, setResearchMode] = useState<ResearchMode>("fast");
  const [showOptions, setShowOptions] = useState(false);
  const [context, setContext] = useState("");
  const [region, setRegion] = useState("");
  const [language, setLanguage] = useState("");
  const [dateRange, setDateRange] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [run, setRun] = useState<ResearchResult | null>(null);
  const [recentRuns, setRecentRuns] = useState<RunSummaryItem[]>([]);

  const refreshRecentRuns = useCallback(async () => {
    try {
      const items = await listResearchRuns(12);
      setRecentRuns(items);
    } catch {
      // Non-fatal
    }
  }, []);

  const loadRun = useCallback(async (runId: string) => {
    try {
      setErrorMsg(null);
      const data = await getResearchRun(runId);
      setRun(data);
      const url = new URL(window.location.href);
      url.searchParams.set("run", runId);
      window.history.replaceState({}, "", url.toString());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load run");
    }
  }, []);

  useEffect(() => {
    void refreshRecentRuns();
    const params = new URLSearchParams(window.location.search);
    const initialRun = params.get("run");
    if (initialRun) {
      void loadRun(initialRun);
    }
  }, [loadRun, refreshRecentRuns]);

  // Connect SSE when viewing an active (non-terminal) run
  useEffect(() => {
    if (!run || TERMINAL_STATUSES.has(run.status)) {
      return;
    }

    const lastSeq =
      run.events.length > 0 ? run.events[run.events.length - 1].seq : 0;

    const unsubscribe = subscribeRunEvents(run.run_id, lastSeq, {
      onEvent: (ev: RunEvent) => {
        setRun((prev) => {
          if (!prev || prev.run_id !== ev.run_id) return prev;
          if (prev.events.some((existing) => existing.seq === ev.seq)) {
            return prev;
          }
          return {
            ...prev,
            status: ev.stage,
            events: [...prev.events, ev],
          };
        });
        if (
          [
            "claim_decomposed",
            "plan_ready",
            "research_collected",
            "verification_completed",
            "verdict_ready",
            "run_completed",
            "run_failed",
            "run_cancelled",
          ].includes(ev.event_type)
        ) {
          void loadRun(ev.run_id);
        }
      },
      onStreamEnd: () => {
        void loadRun(run.run_id);
        void refreshRecentRuns();
      },
      onError: () => {
        // Fallback poll on reconnect gap
        void loadRun(run.run_id);
      },
    });

    const pollTimer = window.setInterval(() => {
      void loadRun(run.run_id);
    }, 3500);

    return () => {
      unsubscribe();
      window.clearInterval(pollTimer);
    };
  }, [run?.run_id, run?.status, loadRun, refreshRecentRuns]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!claim.trim()) {
      setErrorMsg("Please enter a claim to trace.");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const created = await createResearchRun({
        original_claim: claim,
        research_mode: researchMode,
        context: context.trim() || null,
        region: region.trim() || null,
        language: language.trim() || null,
        date_range: dateRange.trim() || null,
      });
      await loadRun(created.run_id);
      await refreshRecentRuns();
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to start research run"
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCancel() {
    if (!run) return;
    try {
      await cancelResearchRun(run.run_id);
      await loadRun(run.run_id);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to cancel run");
    }
  }

  const isRunning = run !== null && !TERMINAL_STATUSES.has(run.status);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <div>
            <span className="brand-kicker">REALITY CHECK ENGINE · GEMINI ADK × TINYFISH</span>
            <h1>Paste any claim. Trace it to the source.</h1>
          </div>
        </div>

        {recentRuns.length > 0 && (
          <div className="recent-picker">
            <label htmlFor="recent-run-select">Recent runs:</label>
            <select
              id="recent-run-select"
              value={run?.run_id ?? ""}
              onChange={(e) => {
                if (e.target.value) void loadRun(e.target.value);
              }}
            >
              <option value="">Select a run...</option>
              {recentRuns.map((item) => (
                <option key={item.run_id} value={item.run_id}>
                  [{item.status}] {item.original_claim.slice(0, 48)}
                </option>
              ))}
            </select>
          </div>
        )}
      </header>

      <main className="main-container">
        <section className="panel input-panel">
          <form onSubmit={handleSubmit}>
            <label className="field-label" htmlFor="claim-input">
              Claim to investigate (preserved verbatim)
            </label>
            <textarea
              id="claim-input"
              rows={2}
              value={claim}
              onChange={(e) => setClaim(e.target.value)}
              placeholder="Paste any claim, statistic, quote, or headline..."
              disabled={submitting}
            />

            <div className="form-actions">
              <div className="left-actions">
                <select
                  aria-label="Research mode"
                  className="mode-select"
                  value={researchMode}
                  onChange={(e) => setResearchMode(e.target.value as ResearchMode)}
                  disabled={submitting || isRunning}
                >
                  <option value="fast">Fast (TinySearch + TinyFetch)</option>
                  <option value="deep">Deep (TinyResearch + TinyFetch)</option>
                </select>
                <button
                  type="submit"
                  className="btn-primary"
                  disabled={submitting || isRunning}
                >
                  {submitting
                    ? "Starting run..."
                    : isRunning
                      ? "Research in progress..."
                      : "Trace this claim"}
                </button>
                {isRunning && (
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={handleCancel}
                  >
                    Cancel run
                  </button>
                )}
                <button
                  type="button"
                  className="btn-ghost"
                  onClick={() => setClaim(EXAMPLE_CLAIM)}
                >
                  Use example claim
                </button>
              </div>

              <button
                type="button"
                className="btn-ghost"
                onClick={() => setShowOptions((v) => !v)}
              >
                {showOptions ? "Hide optional context ▲" : "Optional context ▼"}
              </button>
            </div>

            {showOptions && (
              <div className="optional-grid">
                <div>
                  <label htmlFor="opt-context">Context</label>
                  <input
                    id="opt-context"
                    value={context}
                    onChange={(e) => setContext(e.target.value)}
                    placeholder="Where did you see this claim?"
                  />
                </div>
                <div>
                  <label htmlFor="opt-region">Region</label>
                  <input
                    id="opt-region"
                    value={region}
                    onChange={(e) => setRegion(e.target.value)}
                    placeholder="e.g., IN, US"
                  />
                </div>
                <div>
                  <label htmlFor="opt-lang">Language</label>
                  <input
                    id="opt-lang"
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    placeholder="e.g., en"
                  />
                </div>
                <div>
                  <label htmlFor="opt-dates">Date range</label>
                  <input
                    id="opt-dates"
                    value={dateRange}
                    onChange={(e) => setDateRange(e.target.value)}
                    placeholder="e.g., 1995-2025"
                  />
                </div>
              </div>
            )}

            {errorMsg && <div className="error-banner">{errorMsg}</div>}
          </form>
        </section>

        {run && (
          <>
            <ProcessTracker
              status={run.status}
              createdAt={run.created_at}
              completedAt={run.completed_at}
              events={run.events}
            />

            {run.error_message && (
              <section className="panel error-panel">
                <h3>Run Error</h3>
                <p>{run.error_message}</p>
              </section>
            )}

            <TimelineView result={run} />
            <VerificationAndActivityPanel result={run} />
          </>
        )}
      </main>
    </div>
  );
}

export default App;
