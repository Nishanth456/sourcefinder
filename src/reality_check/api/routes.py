"""FastAPI routes and SSE streaming for Reality Check Engine."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from reality_check.models.schemas import (
    CreateRunResponse,
    ResearchResult,
    ResearchRunRequest,
)

TERMINAL_STATUSES = frozenset({"completed", "completed_with_gaps", "failed", "cancelled"})

router = APIRouter(prefix="/api", tags=["reality-check"])


@router.get("/health")
async def health() -> dict[str, str]:
    """Minimal health check without exposing secrets or configuration."""
    return {"status": "ok"}


@router.get("/research-runs")
async def list_research_runs(request: Request, limit: int = 20) -> list[dict[str, Any]]:
    """List recent runs for quick navigation in the UI."""
    repo = request.app.state.repo
    bounded_limit = max(1, min(limit, 50))
    return repo.list_runs(limit=bounded_limit)


@router.post(
    "/research-runs",
    response_model=CreateRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_research_run(
    payload: ResearchRunRequest,
    request: Request,
) -> CreateRunResponse:
    """Validate claim input, persist a queued run, and start background research."""
    repo = request.app.state.repo
    pipeline = request.app.state.pipeline
    active_tasks: dict[str, asyncio.Task[Any]] = request.app.state.active_tasks

    run_id = uuid.uuid4().hex[:12]
    created = repo.create_run(run_id, payload)

    async def _runner() -> None:
        try:
            await pipeline.execute_run(run_id, payload)
        finally:
            active_tasks.pop(run_id, None)

    task = asyncio.create_task(_runner(), name=f"run-{run_id}")
    active_tasks[run_id] = task

    return CreateRunResponse(
        run_id=created.run_id,
        status=created.status,
        original_claim=created.original_claim,
        created_at=created.created_at,
    )


@router.get("/research-runs/{run_id}", response_model=ResearchResult)
async def get_research_run(run_id: str, request: Request) -> ResearchResult:
    """Fetch current run status, events, timeline, and verification details."""
    repo = request.app.state.repo
    result = repo.get_run(run_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research run not found.")
    return result


@router.post("/research-runs/{run_id}/cancel")
async def cancel_research_run(run_id: str, request: Request) -> dict[str, str]:
    """Cancel an in-flight research run if still running."""
    repo = request.app.state.repo
    active_tasks: dict[str, asyncio.Task[Any]] = request.app.state.active_tasks
    result = repo.get_run(run_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Research run not found.")
    task = active_tasks.get(run_id)
    if task is not None and not task.done():
        task.cancel()
        return {"run_id": run_id, "status": "cancelling"}
    return {"run_id": run_id, "status": result.status}


@router.get("/research-runs/{run_id}/events")
async def stream_research_events(
    run_id: str,
    request: Request,
    after_seq: int = 0,
) -> StreamingResponse:
    """Stream sanitized progress events for a run over Server-Sent Events (SSE)."""
    repo = request.app.state.repo
    initial = repo.get_run(run_id)
    if initial is None:
        raise HTTPException(status_code=404, detail="Research run not found.")

    last_event_id = request.headers.get("last-event-id")
    start_seq = after_seq
    if last_event_id and last_event_id.isdigit():
        start_seq = max(start_seq, int(last_event_id))

    async def event_generator() -> AsyncIterator[str]:
        seq_cursor = start_seq
        heartbeat_ticks = 0

        while True:
            if await request.is_disconnected():
                break

            events = repo.get_events_after(run_id, after_seq=seq_cursor)
            if events:
                heartbeat_ticks = 0
                for evt in events:
                    seq_cursor = evt.seq
                    yield (
                        f"id: {evt.seq}\n"
                        f"event: {evt.event_type}\n"
                        f"data: {evt.model_dump_json()}\n\n"
                    )
            else:
                heartbeat_ticks += 1
                if heartbeat_ticks >= 25:
                    heartbeat_ticks = 0
                    yield f": heartbeat {json.dumps({'run_id': run_id})}\n\n"

            current = repo.get_run(run_id)
            if current is None:
                break
            remaining = repo.get_events_after(run_id, after_seq=seq_cursor)
            if current.status in TERMINAL_STATUSES and not remaining:
                yield (
                    f"event: stream_end\n"
                    f"data: {json.dumps({'run_id': run_id, 'status': current.status})}\n\n"
                )
                break

            await asyncio.sleep(0.35)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
