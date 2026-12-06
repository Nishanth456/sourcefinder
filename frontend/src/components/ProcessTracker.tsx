import { useEffect, useMemo, useState } from "react";
import { TERMINAL_STATUSES, type RunEvent, type RunStatus } from "../types";

interface ProcessTrackerProps {
  status: RunStatus;
  createdAt: string;
  completedAt: string | null;
  events: RunEvent[];
}

interface PipelineStep {
  key: string;
  num: string;
  title: string;
  subtitle: string;
  stages: RunStatus[];
}

const PIPELINE_STEPS: PipelineStep[] = [
  {
    key: "split",
    num: "01",
    title: "Split",
    subtitle: "Gemini ADK decomposes claim",
    stages: ["queued", "decomposing"],
  },
  {
    key: "plan",
    num: "02",
    title: "Plan",
    subtitle: "Layered TinyFish query plan",
    stages: ["planning"],
  },
  {
    key: "collect",
    num: "03",
    title: "Search & Fetch",
    subtitle: "TinyFish web discovery + page read",
    stages: ["searching", "fetching"],
  },
  {
    key: "trace",
    num: "04",
    title: "Trace",
    subtitle: "Follow citations backward",
    stages: ["tracing"],
  },
  {
    key: "verify",
    num: "05",
    title: "Verify",
    subtitle: "Deterministic quote/date/URL checks",
    stages: ["verifying"],
  },
  {
    key: "verdict",
    num: "06",
    title: "Verdict",
    subtitle: "Calibrated wording comparison",
    stages: ["comparing", "completed", "completed_with_gaps"],
  },
];

function stageIndex(status: RunStatus, events: RunEvent[]): number {
  if (status === "completed" || status === "completed_with_gaps") {
    return PIPELINE_STEPS.length;
  }
  const direct = PIPELINE_STEPS.findIndex((s) => s.stages.includes(status));
  if (direct !== -1) {
    return direct;
  }
  // For failed/cancelled, infer farthest reached stage from events
  let maxIdx = 0;
  for (const ev of events) {
    const idx = PIPELINE_STEPS.findIndex((s) => s.stages.includes(ev.stage));
    if (idx > maxIdx) maxIdx = idx;
  }
  return maxIdx;
}

export function ProcessTracker({
  status,
  createdAt,
  completedAt,
  events,
}: ProcessTrackerProps) {
  const isTerminal = TERMINAL_STATUSES.has(status);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [groupFilter, setGroupFilter] = useState<
    "all" | "searches" | "fetches" | "checks"
  >("all");

  useEffect(() => {
    if (isTerminal) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [isTerminal]);

  const elapsedSeconds = useMemo(() => {
    const start = Date.parse(createdAt);
    const end = completedAt ? Date.parse(completedAt) : nowMs;
    if (Number.isNaN(start) || Number.isNaN(end)) return 0;
    return Math.max(0, Math.round((end - start) / 100) / 10);
  }, [createdAt, completedAt, nowMs]);

  const activeIdx = stageIndex(status, events);

  const groupedCounts = useMemo(() => {
    const searches = events.filter((e) =>
      ["search_started", "search_completed"].includes(e.event_type)
    ).length;
    const fetches = events.filter((e) =>
      ["fetch_started", "fetch_completed"].includes(e.event_type)
    ).length;
    const checks = events.filter((e) =>
      [
        "claim_decomposed",
        "plan_ready",
        "research_collected",
        "verification_completed",
        "verdict_ready",
      ].includes(e.event_type)
    ).length;
    return { searches, fetches, checks };
  }, [events]);

  const visibleEvents = useMemo(() => {
    const filtered = events.filter((e) => {
      if (groupFilter === "searches") {
        return ["search_started", "search_completed", "plan_ready"].includes(
          e.event_type
        );
      }
      if (groupFilter === "fetches") {
        return ["fetch_started", "fetch_completed", "tool_error"].includes(
          e.event_type
        );
      }
      if (groupFilter === "checks") {
        return [
          "claim_decomposed",
          "research_collected",
          "verification_completed",
          "verdict_ready",
          "run_completed",
          "run_failed",
        ].includes(e.event_type);
      }
      return true;
    });
    return [...filtered].reverse();
  }, [events, groupFilter]);

  return (
    <section className="panel process-panel" aria-label="Live pipeline progress">
      <div className="panel-header">
        <div>
          <span className="eyebrow">HOW IT WORKS · LIVE PIPELINE</span>
          <h2>
            {isTerminal
              ? `Pipeline ${status.replace(/_/g, " ")}`
              : `Running stage: ${status.replace(/_/g, " ")}`}
          </h2>
        </div>
        <div className="meta-pills">
          <span className={`status-pill status-${status}`}>
            {status.replace(/_/g, " ").toUpperCase()}
          </span>
          <span className="timer-pill">{elapsedSeconds.toFixed(1)}s elapsed</span>
        </div>
      </div>

      <div className="stepper-grid">
        {PIPELINE_STEPS.map((step, idx) => {
          let state: "done" | "active" | "failed" | "pending" = "pending";
          if (status === "failed" || status === "cancelled") {
            if (idx < activeIdx) state = "done";
            else if (idx === activeIdx) state = "failed";
          } else if (idx < activeIdx) {
            state = "done";
          } else if (idx === activeIdx && !isTerminal) {
            state = "active";
          } else if (isTerminal) {
            state = "done";
          }

          return (
            <div key={step.key} className={`step-card step-${state}`}>
              <div className="step-top">
                <span className="step-num">{step.num}</span>
                <span className="step-badge">
                  {state === "done"
                    ? "DONE"
                    : state === "active"
                      ? "ACTIVE"
                      : state === "failed"
                        ? "STOPPED"
                        : "WAIT"}
                </span>
              </div>
              <div className="step-title">{step.title}</div>
              <div className="step-sub">{step.subtitle}</div>
            </div>
          );
        })}
      </div>

      <div className="activity-feed-header">
        <h3>Observed Process Log ({events.length})</h3>
        <div className="filter-tabs" role="tablist" aria-label="Filter process log">
          <button
            type="button"
            className={groupFilter === "all" ? "tab active" : "tab"}
            onClick={() => setGroupFilter("all")}
          >
            All ({events.length})
          </button>
          <button
            type="button"
            className={groupFilter === "searches" ? "tab active" : "tab"}
            onClick={() => setGroupFilter("searches")}
          >
            Searches ({groupedCounts.searches})
          </button>
          <button
            type="button"
            className={groupFilter === "fetches" ? "tab active" : "tab"}
            onClick={() => setGroupFilter("fetches")}
          >
            Pages Opened ({groupedCounts.fetches})
          </button>
          <button
            type="button"
            className={groupFilter === "checks" ? "tab active" : "tab"}
            onClick={() => setGroupFilter("checks")}
          >
            Stages & Checks ({groupedCounts.checks})
          </button>
        </div>
      </div>

      <div className="event-stream">
        {visibleEvents.length === 0 ? (
          <div className="empty-inline">Waiting for observed pipeline events...</div>
        ) : (
          visibleEvents.map((ev) => (
            <div key={ev.seq} className={`event-row event-${ev.status}`}>
              <span className="event-seq">#{ev.seq}</span>
              <span className="event-stage">{ev.stage}</span>
              <span className="event-summary">{ev.summary}</span>
              <span className="event-time">
                {new Date(ev.timestamp).toLocaleTimeString()}
              </span>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
