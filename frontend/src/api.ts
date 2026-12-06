import type {
  CreateRunResponse,
  ResearchResult,
  ResearchRunRequest,
  RunEvent,
  RunSummaryItem,
} from "./types";

async function parseJsonOrThrow<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.text();
    throw new Error(body || `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

export async function createResearchRun(
  payload: ResearchRunRequest
): Promise<CreateRunResponse> {
  const resp = await fetch("/api/research-runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow<CreateRunResponse>(resp);
}

export async function getResearchRun(runId: string): Promise<ResearchResult> {
  const resp = await fetch(`/api/research-runs/${encodeURIComponent(runId)}`);
  return parseJsonOrThrow<ResearchResult>(resp);
}

export async function listResearchRuns(limit = 15): Promise<RunSummaryItem[]> {
  const resp = await fetch(`/api/research-runs?limit=${limit}`);
  return parseJsonOrThrow<RunSummaryItem[]>(resp);
}

export async function cancelResearchRun(runId: string): Promise<void> {
  const resp = await fetch(
    `/api/research-runs/${encodeURIComponent(runId)}/cancel`,
    { method: "POST" }
  );
  if (!resp.ok) {
    throw new Error(`Failed to cancel run: HTTP ${resp.status}`);
  }
}

export function subscribeRunEvents(
  runId: string,
  afterSeq: number,
  handlers: {
    onEvent: (event: RunEvent) => void;
    onStreamEnd: (status: string) => void;
    onError: () => void;
  }
): () => void {
  const url = `/api/research-runs/${encodeURIComponent(runId)}/events?after_seq=${afterSeq}`;
  const source = new EventSource(url);

  const eventTypes = [
    "run_started",
    "stage_started",
    "claim_decomposed",
    "plan_ready",
    "search_started",
    "search_completed",
    "fetch_started",
    "fetch_completed",
    "tool_error",
    "research_collected",
    "verification_completed",
    "verdict_ready",
    "run_completed",
    "run_failed",
    "run_cancelled",
  ];

  const handleMessage = (ev: MessageEvent<string>) => {
    try {
      const parsed = JSON.parse(ev.data) as RunEvent;
      handlers.onEvent(parsed);
    } catch {
      // Ignore malformed SSE line
    }
  };

  for (const type of eventTypes) {
    source.addEventListener(type, handleMessage as EventListener);
  }

  source.addEventListener("stream_end", ((ev: MessageEvent<string>) => {
    try {
      const parsed = JSON.parse(ev.data) as { status?: string };
      handlers.onStreamEnd(parsed.status ?? "completed");
    } catch {
      handlers.onStreamEnd("completed");
    }
    source.close();
  }) as EventListener);

  source.onerror = () => {
    handlers.onError();
  };

  return () => {
    source.close();
  };
}
