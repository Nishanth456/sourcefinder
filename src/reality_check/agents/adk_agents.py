"""Google ADK agent runners and JSON extraction helpers."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

from google.adk.agents import LlmAgent
from google.adk.runners import InMemoryRunner
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from pydantic import BaseModel

from reality_check.agents.prompts import (
    DECOMPOSE_AND_PLAN_INSTRUCTION,
    DECOMPOSER_INSTRUCTION,
    EVIDENCE_EXTRACTOR_INSTRUCTION,
    PLANNER_INSTRUCTION,
    RESEARCH_TRACE_INSTRUCTION,
    VERDICT_INSTRUCTION,
)
from reality_check.agents.schemas import (
    DecomposeAndPlanOutput,
    DecomposerAgentOutput,
    PlannerAgentOutput,
    ResearchAgentOutput,
    VerdictAgentOutput,
)
from reality_check.mcp.tinyfish import (
    build_activity_record,
    canonicalize_url,
    parse_fetch_results,
    unwrap_mcp_tool_response,
)
from reality_check.models.schemas import (
    ClaimBreakdown,
    ResearchPlan,
    ResearchRunRequest,
    RunStatus,
    SearchActivity,
    SourceEdge,
    SourceRecord,
    VerificationCheck,
    utc_now_iso,
)
from reality_check.settings import Settings, redact_secrets
from reality_check.storage.repository import RawPageRecord, RunRepository

ModelT = TypeVar("ModelT", bound=BaseModel)
EventEmitter = Callable[[RunStatus, str, str, str, dict[str, Any] | None], None]


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from raw text or markdown code fences."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Model returned an empty response.")

    # Direct parse first
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Look for ```json ... ``` or ``` ... ``` block
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        parsed = json.loads(fence_match.group(1))
        if isinstance(parsed, dict):
            return parsed

    # Fallback: outermost { ... }
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        parsed = json.loads(cleaned[first_brace : last_brace + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Could not extract a valid JSON object from model output.")


def _is_transient_gemini_error(exc: Exception) -> bool:
    """Detect transient 503 or short-window 429 errors; do not retry daily quota limits."""
    msg = str(exc)
    if any(daily in msg for daily in ("PerDay", "GenerateRequestsPerDay", "FreeTier")):
        return False
    return any(code in msg for code in ("503", "UNAVAILABLE", "429"))


async def _run_structured_agent(
    *,
    name: str,
    instruction: str,
    prompt: str,
    output_schema: type[ModelT],
    settings: Settings,
) -> ModelT:
    """Execute a tool-free Gemini ADK LlmAgent constrained by a Pydantic output_schema."""
    last_exc: Exception | None = None
    for attempt in range(3):
        agent = LlmAgent(
            name=name,
            model=settings.gemini_model,
            instruction=instruction,
            output_schema=output_schema,
        )
        runner = InMemoryRunner(agent=agent, app_name=f"reality_check_{name}")
        session = await runner.session_service.create_session(
            app_name=f"reality_check_{name}",
            user_id="system",
        )
        user_content = types.Content(
            role="user",
            parts=[types.Part.from_text(text=prompt)],
        )

        final_text = ""
        try:
            async for event in runner.run_async(
                user_id="system",
                session_id=session.id,
                new_message=user_content,
            ):
                if event.is_final_response() and event.content:
                    final_text = "".join(part.text or "" for part in event.content.parts)
            data = extract_json_object(final_text)
            return output_schema.model_validate(data)
        except Exception as exc:
            last_exc = exc
            if attempt < 2 and _is_transient_gemini_error(exc):
                await asyncio.sleep(2.5 * (attempt + 1))
                continue
            raise
    assert last_exc is not None
    raise last_exc


async def run_claim_decomposer(
    *,
    request: ResearchRunRequest,
    settings: Settings,
) -> ClaimBreakdown:
    """Stage 1: Split submitted claim into checkable statements and search variants."""
    prompt_payload = {
        "original_claim": request.original_claim,
        "optional_context": request.context,
        "optional_region": request.region,
        "optional_language": request.language,
        "optional_date_range": request.date_range,
    }
    output = await _run_structured_agent(
        name="claim_decomposer",
        instruction=DECOMPOSER_INSTRUCTION,
        prompt=(
            "Decompose this submitted claim while preserving the original wording exactly:\n"
            + json.dumps(prompt_payload, indent=2)
        ),
        output_schema=DecomposerAgentOutput,
        settings=settings,
    )
    return ClaimBreakdown(
        original_claim=request.original_claim,
        statements=output.statements,
        ambiguity_notes=output.ambiguity_notes,
        search_variants=output.search_variants,
        normalization_notes=output.normalization_notes,
    )


async def run_research_planner(
    *,
    request: ResearchRunRequest,
    breakdown: ClaimBreakdown,
    settings: Settings,
) -> ResearchPlan:
    """Stage 2: Create a bounded TinyFish query plan."""
    prompt_payload = {
        "original_claim": request.original_claim,
        "breakdown": breakdown.model_dump(),
        "optional_context": request.context,
        "optional_region": request.region,
        "optional_language": request.language,
        "optional_date_range": request.date_range,
        "max_total_queries": settings.max_total_queries,
        "max_fetches": settings.max_total_fetches,
        "max_citation_depth": settings.max_citation_depth,
    }
    output = await _run_structured_agent(
        name="research_planner",
        instruction=PLANNER_INSTRUCTION,
        prompt=(
            f"Create a bounded research plan with at most {settings.max_total_queries} queries:\n"
            + json.dumps(prompt_payload, indent=2)
        ),
        output_schema=PlannerAgentOutput,
        settings=settings,
    )
    bounded_queries = output.queries[: settings.max_total_queries]
    return ResearchPlan(
        queries=bounded_queries,
        max_fetches=settings.max_total_fetches,
        max_citation_depth=settings.max_citation_depth,
        stop_conditions=output.stop_conditions
        or [
            f"Stop after {settings.max_total_queries} search calls or {settings.max_total_fetches} page fetches.",
            "Stop early if additional queries stop surfacing earlier or distinct sources.",
        ],
    )


class TinyFishResearchCollector:
    """Tracks TinyFish tool calls, enforces budgets, caches raw pages, and emits live events."""

    def __init__(
        self,
        *,
        run_id: str,
        settings: Settings,
        repo: RunRepository,
        emit: EventEmitter,
    ) -> None:
        self.run_id = run_id
        self.settings = settings
        self.repo = repo
        self.emit = emit
        self.activities: list[SearchActivity] = []
        self.search_count = 0
        self.fetch_url_count = 0
        self.seen_queries: set[str] = set()
        self.fetched_canonical_urls: set[str] = set()
        self._inflight: dict[str, dict[str, Any]] = {}

    def before_tool(
        self,
        tool: BaseTool,
        args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Enforce budgets, enrich fetch parameters, and log start event."""
        tool_name = tool.name
        call_key = f"{tool_name}:{time.monotonic_ns()}"
        tool_context.state["_last_call_key"] = call_key

        if tool_name == "search":
            query = str(args.get("query") or "").strip()
            normalized_q = f"{query.lower()}|{args.get('domain_type', 'web')}|{args.get('page', 0)}"
            if normalized_q in self.seen_queries:
                return {
                    "skipped": True,
                    "reason": "Duplicate search query already executed in this run.",
                    "results": [],
                }
            if self.search_count >= self.settings.max_total_queries:
                return {
                    "budget_exhausted": True,
                    "reason": f"Search budget reached ({self.settings.max_total_queries} queries). Synthesize collected evidence now.",
                    "results": [],
                }
            self.seen_queries.add(normalized_q)
            self.search_count += 1
            self._inflight[call_key] = {
                "started_at": utc_now_iso(),
                "t0": time.monotonic(),
                "args": dict(args),
            }
            self.emit(
                "searching",
                "search_started",
                f"Searching TinyFish ({self.search_count}/{self.settings.max_total_queries}): {query}",
                "info",
                {"query": query, "domain_type": args.get("domain_type", "web")},
            )
            return None

        if tool_name == "fetch_content":
            raw_urls = args.get("urls") or []
            if not isinstance(raw_urls, list):
                raw_urls = [str(raw_urls)]
            remaining = self.settings.max_total_fetches - self.fetch_url_count
            if remaining <= 0:
                return {
                    "budget_exhausted": True,
                    "reason": f"Fetch budget reached ({self.settings.max_total_fetches} URLs). Synthesize collected evidence now.",
                    "results": [],
                }

            filtered_urls: list[str] = []
            for u in raw_urls:
                u_str = str(u).strip()
                if not u_str:
                    continue
                canon = canonicalize_url(u_str)
                if canon and canon not in self.fetched_canonical_urls:
                    filtered_urls.append(u_str)
                    self.fetched_canonical_urls.add(canon)

            if not filtered_urls:
                return {
                    "skipped": True,
                    "reason": "All requested URLs were already fetched in this run.",
                    "results": [],
                }

            capped_urls = filtered_urls[: min(remaining, self.settings.max_fetches_per_batch)]
            args["urls"] = capped_urls
            args["format"] = "markdown"
            args["links"] = True
            args["page_metadata"] = True
            args.setdefault("per_url_timeout_ms", int(min(self.settings.tool_timeout_seconds * 1000, 45000)))

            self.fetch_url_count += len(capped_urls)
            self._inflight[call_key] = {
                "started_at": utc_now_iso(),
                "t0": time.monotonic(),
                "args": dict(args),
            }
            self.emit(
                "fetching",
                "fetch_started",
                f"Fetching {len(capped_urls)} candidate page(s) via TinyFish ({self.fetch_url_count}/{self.settings.max_total_fetches} budget).",
                "info",
                {"urls": capped_urls},
            )
            return None

        return None

    def after_tool(
        self,
        tool: BaseTool,
        args: dict[str, Any],
        tool_context: ToolContext,
        tool_response: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Parse TinyFish MCP results, store raw pages, record SearchActivity, and emit events."""
        call_key = str(tool_context.state.get("_last_call_key") or "")
        meta = self._inflight.pop(call_key, None)
        started_at = meta["started_at"] if meta else utc_now_iso()
        duration_ms = int((time.monotonic() - meta["t0"]) * 1000) if meta else 0
        ended_at = utc_now_iso()

        if isinstance(tool_response, dict) and (
            tool_response.get("budget_exhausted") or tool_response.get("skipped")
        ):
            return None

        payload = unwrap_mcp_tool_response(tool_response)
        act_id = f"ACT-{len(self.activities) + 1:03d}"

        if tool.name == "search":
            results = payload.get("results") or []
            count = len(results) if isinstance(results, list) else 0
            status = "succeeded" if count > 0 else "empty"
            query = str(args.get("query") or "")
            summary = f"Search returned {count} result(s) for '{query}'."
            activity = build_activity_record(
                activity_id=act_id,
                tool_name="search",
                args=args,
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                status=status,
                result_count=count,
                summary=summary,
                settings=self.settings,
            )
            self.activities.append(activity)
            self.emit(
                "searching",
                "search_completed",
                summary,
                "success" if count > 0 else "warning",
                {"activity_id": act_id, "query": query, "result_count": count, "duration_ms": duration_ms},
            )
            return None

        if tool.name == "fetch_content":
            pages, errors = parse_fetch_results(run_id=self.run_id, payload=payload)
            for page in pages:
                self.repo.upsert_raw_page(page)

            err_note = None
            if errors:
                err_note = "; ".join(
                    f"{e.get('url', 'unknown')}: {e.get('error') or e.get('code') or 'fetch failed'}"
                    for e in errors[:3]
                )

            status = "succeeded" if pages else ("failed" if errors else "empty")
            summary = f"Fetched {len(pages)} page(s)" + (f" ({len(errors)} failed)" if errors else "") + "."
            activity = build_activity_record(
                activity_id=act_id,
                tool_name="fetch_content",
                args=args,
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                status=status,
                result_count=len(pages),
                summary=summary,
                error_summary=err_note,
                settings=self.settings,
            )
            self.activities.append(activity)
            self.emit(
                "fetching",
                "fetch_completed",
                summary,
                "success" if pages else "warning",
                {
                    "activity_id": act_id,
                    "fetched_titles": [p.title or p.final_url for p in pages],
                    "error_count": len(errors),
                    "duration_ms": duration_ms,
                },
            )
            return None

        return None

    def on_tool_error(
        self,
        tool: BaseTool,
        args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Turn transient MCP tool errors into recorded gaps without crashing the run."""
        call_key = str(tool_context.state.get("_last_call_key") or "")
        meta = self._inflight.pop(call_key, None)
        started_at = meta["started_at"] if meta else utc_now_iso()
        duration_ms = int((time.monotonic() - meta["t0"]) * 1000) if meta else 0
        ended_at = utc_now_iso()

        safe_err = redact_secrets(f"{type(error).__name__}: {error}", self.settings)
        act_id = f"ACT-{len(self.activities) + 1:03d}"
        activity = build_activity_record(
            activity_id=act_id,
            tool_name=tool.name,
            args=args,
            started_at=started_at,
            ended_at=ended_at,
            duration_ms=duration_ms,
            status="failed",
            result_count=0,
            summary=f"{tool.name} failed with a recoverable error.",
            error_summary=safe_err,
            settings=self.settings,
        )
        self.activities.append(activity)
        self.emit(
            "fetching" if tool.name == "fetch_content" else "searching",
            "tool_error",
            f"TinyFish {tool.name} encountered a recoverable error.",
            "warning",
            {"activity_id": act_id, "error": safe_err},
        )
        return {"error": safe_err, "results": []}


async def run_evidence_research_agent(
    *,
    run_id: str,
    request: ResearchRunRequest,
    breakdown: ClaimBreakdown,
    plan: ResearchPlan,
    toolset: McpToolset,
    settings: Settings,
    repo: RunRepository,
    emit: EventEmitter,
    activities_out: list[SearchActivity] | None = None,
) -> tuple[ResearchAgentOutput, list[SearchActivity]]:
    """Stage 3: Run Gemini ADK EvidenceResearchAgent with TinyFish MCP tools."""
    collector = TinyFishResearchCollector(
        run_id=run_id,
        settings=settings,
        repo=repo,
        emit=emit,
    )
    if activities_out is not None:
        collector.activities = activities_out

    prompt_payload = {
        "original_claim": request.original_claim,
        "optional_context": request.context,
        "optional_region": request.region,
        "optional_language": request.language,
        "optional_date_range": request.date_range,
        "breakdown": breakdown.model_dump(),
        "research_plan": plan.model_dump(),
        "budgets": {
            "max_total_queries": settings.max_total_queries,
            "max_total_fetches": settings.max_total_fetches,
            "max_citation_depth": settings.max_citation_depth,
        },
    }

    final_text = ""
    for attempt in range(3):
        agent = LlmAgent(
            name="evidence_researcher",
            model=settings.gemini_model,
            instruction=RESEARCH_TRACE_INSTRUCTION,
            tools=[toolset],
            before_tool_callback=collector.before_tool,
            after_tool_callback=collector.after_tool,
            on_tool_error_callback=collector.on_tool_error,
        )
        runner = InMemoryRunner(agent=agent, app_name="reality_check_researcher")
        session = await runner.session_service.create_session(
            app_name="reality_check_researcher",
            user_id="system",
        )
        user_content = types.Content(
            role="user",
            parts=[
                types.Part.from_text(
                    text=(
                        "Execute the research plan using TinyFish `search` and `fetch_content`, "
                        "follow explicit citations toward the earliest/primary source, and return the JSON ledger:\n"
                        + json.dumps(prompt_payload, indent=2)
                    )
                )
            ],
        )
        try:
            async for event in runner.run_async(
                user_id="system",
                session_id=session.id,
                new_message=user_content,
            ):
                if event.is_final_response() and event.content:
                    final_text = "".join(part.text or "" for part in event.content.parts)
            break
        except Exception as exc:
            if attempt < 2 and _is_transient_gemini_error(exc):
                emit(
                    "searching",
                    "tool_error",
                    f"Transient model error ({type(exc).__name__}); retrying shortly...",
                    "warning",
                    {"attempt": attempt + 1},
                )
                await asyncio.sleep(3.0 * (attempt + 1))
                continue
            raise

    try:
        parsed = extract_json_object(final_text)
        output = ResearchAgentOutput.model_validate(parsed)
    except Exception as exc:
        output = ResearchAgentOutput(
            sources=[],
            edges=[],
            research_gaps=[
                f"Research agent output could not be parsed cleanly ({type(exc).__name__}); "
                "falling back to raw fetched pages recorded during the run."
            ],
            stop_reason="output_parse_fallback",
        )

    return output, collector.activities


async def run_verdict_agent(
    *,
    request: ResearchRunRequest,
    breakdown: ClaimBreakdown,
    verified_sources: list[SourceRecord],
    undated_sources: list[SourceRecord],
    excluded_sources: list[SourceRecord],
    verified_edges: list[SourceEdge],
    checks: list[VerificationCheck],
    research_gaps: list[str],
    settings: Settings,
) -> VerdictAgentOutput:
    """Stage 5: Assign evidence-linked wording labels strictly from verified sources."""
    prompt_payload = {
        "original_claim": request.original_claim,
        "statements": [s.model_dump() for s in breakdown.statements],
        "ambiguity_notes": breakdown.ambiguity_notes,
        "verified_timeline_sources": [
            {
                "source_id": s.source_id,
                "title": s.title,
                "author": s.author,
                "publisher": s.publisher,
                "published_at": s.published_at,
                "updated_at": s.updated_at,
                "date_precision": s.date_precision,
                "date_basis": s.date_basis,
                "url": s.url,
                "source_type": s.source_type,
                "exact_quote": s.exact_quote,
                "supporting_context": s.supporting_context,
                "cited_url": s.cited_url,
                "relationship_basis": s.relationship_basis,
                "verification_status": s.verification_status,
            }
            for s in verified_sources
        ],
        "verified_undated_sources": [
            {
                "source_id": s.source_id,
                "title": s.title,
                "author": s.author,
                "publisher": s.publisher,
                "url": s.url,
                "source_type": s.source_type,
                "exact_quote": s.exact_quote,
                "verification_status": s.verification_status,
            }
            for s in undated_sources
        ],
        "excluded_or_failed_sources": [
            {
                "source_id": s.source_id,
                "url": s.url,
                "verification_status": s.verification_status,
                "reasoning_note": s.reasoning_note,
            }
            for s in excluded_sources
        ],
        "verified_edges": [e.model_dump() for e in verified_edges],
        "failed_or_unknown_checks": [
            c.model_dump() for c in checks if c.status != "pass"
        ],
        "research_gaps": research_gaps,
    }

    return await _run_structured_agent(
        name="verdict_agent",
        instruction=VERDICT_INSTRUCTION,
        prompt=(
            "Analyze only the verified sources and edges below, determine the earliest source found "
            "(if any), and assign calibrated relationship labels:\n"
            + json.dumps(prompt_payload, indent=2)
        ),
        output_schema=VerdictAgentOutput,
        settings=settings,
    )


async def run_decompose_and_plan(
    *,
    request: ResearchRunRequest,
    settings: Settings,
) -> tuple[ClaimBreakdown, ResearchPlan]:
    """Combined Stage 1 + Stage 2 in a single Gemini ADK call."""
    prompt_payload = {
        "original_claim": request.original_claim,
        "optional_context": request.context,
        "optional_region": request.region,
        "optional_language": request.language,
        "optional_date_range": request.date_range,
        "max_total_queries": settings.max_total_queries,
        "max_fetches": settings.max_total_fetches,
    }
    output = await _run_structured_agent(
        name="decompose_and_plan",
        instruction=DECOMPOSE_AND_PLAN_INSTRUCTION,
        prompt=(
            f"Decompose this claim and design at most {settings.max_total_queries} TinyFish search queries:\n"
            + json.dumps(prompt_payload, indent=2)
        ),
        output_schema=DecomposeAndPlanOutput,
        settings=settings,
    )
    breakdown = ClaimBreakdown(
        original_claim=request.original_claim,
        statements=output.statements,
        ambiguity_notes=output.ambiguity_notes,
        search_variants=output.search_variants,
        normalization_notes=output.normalization_notes,
    )
    plan = ResearchPlan(
        queries=output.queries[: settings.max_total_queries],
        max_fetches=settings.max_total_fetches,
        max_citation_depth=settings.max_citation_depth,
        stop_conditions=output.stop_conditions
        or [
            f"Run up to {settings.max_total_queries} sequential searches and fetch up to {settings.max_total_fetches} pages.",
        ],
    )
    return breakdown, plan


async def _call_tinyfish_mcp_tool(
    *,
    toolset: McpToolset,
    tool_name: str,
    arguments: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    """Invoke a TinyFish MCP tool directly through ADK's McpToolset session manager."""
    session = await toolset._mcp_session_manager.create_session()
    mcp_res = await asyncio.wait_for(
        session.call_tool(tool_name, arguments=arguments),
        timeout=timeout_seconds,
    )
    raw_dict = mcp_res.model_dump() if hasattr(mcp_res, "model_dump") else dict(mcp_res)
    return unwrap_mcp_tool_response(raw_dict)


async def run_sequential_tinyfish_research(
    *,
    run_id: str,
    plan: ResearchPlan,
    toolset: McpToolset,
    settings: Settings,
    repo: RunRepository,
    emit: EventEmitter,
    activities_out: list[SearchActivity],
) -> tuple[list[RawPageRecord], list[str]]:
    """Execute planned TinyFish searches sequentially and batch-fetch top URLs (0 LLM calls)."""
    research_gaps: list[str] = []
    candidate_scores: dict[str, int] = {}
    candidate_urls: dict[str, str] = {}

    # 1. Sequential searches (never parallel)
    for idx, pq in enumerate(plan.queries[: settings.max_total_queries], start=1):
        act_id = f"ACT-{len(activities_out) + 1:03d}"
        started_at = utc_now_iso()
        t0 = time.monotonic()
        search_args: dict[str, Any] = {
            "query": pq.query,
            "purpose": pq.purpose,
            "domain_type": pq.domain_type,
        }
        emit(
            "searching",
            "search_started",
            f"Searching TinyFish ({idx}/{len(plan.queries)}): {pq.query}",
            "info",
            {"query": pq.query, "domain_type": pq.domain_type},
        )
        try:
            payload = await _call_tinyfish_mcp_tool(
                toolset=toolset,
                tool_name="search",
                arguments=search_args,
                timeout_seconds=settings.tool_timeout_seconds,
            )
            results = payload.get("results") or []
            count = len(results) if isinstance(results, list) else 0
            duration_ms = int((time.monotonic() - t0) * 1000)
            ended_at = utc_now_iso()
            summary = f"Search returned {count} result(s) for '{pq.query}'."
            activities_out.append(
                build_activity_record(
                    activity_id=act_id,
                    tool_name="search",
                    args=search_args,
                    started_at=started_at,
                    ended_at=ended_at,
                    duration_ms=duration_ms,
                    status="succeeded" if count > 0 else "empty",
                    result_count=count,
                    summary=summary,
                    settings=settings,
                )
            )
            emit(
                "searching",
                "search_completed",
                summary,
                "success" if count > 0 else "warning",
                {"activity_id": act_id, "result_count": count, "duration_ms": duration_ms},
            )
            for pos, item in enumerate(results if isinstance(results, list) else []):
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                canon = canonicalize_url(url)
                if not canon:
                    continue
                candidate_urls.setdefault(canon, url)
                candidate_scores[canon] = candidate_scores.get(canon, 0) + max(1, 10 - pos)
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            safe_err = redact_secrets(f"{type(exc).__name__}: {exc}", settings)
            activities_out.append(
                build_activity_record(
                    activity_id=act_id,
                    tool_name="search",
                    args=search_args,
                    started_at=started_at,
                    ended_at=utc_now_iso(),
                    duration_ms=duration_ms,
                    status="failed",
                    result_count=0,
                    summary=f"Search failed for '{pq.query}'.",
                    error_summary=safe_err,
                    settings=settings,
                )
            )
            research_gaps.append(f"TinyFish search failed for '{pq.query}': {safe_err}")
            emit("searching", "tool_error", f"Search failed: {safe_err}", "warning", {"activity_id": act_id})

    # 2. Batch fetch top unique candidate URLs
    ranked_canons = sorted(
        candidate_scores.keys(),
        key=lambda c: candidate_scores[c],
        reverse=True,
    )
    first_batch_urls = [
        candidate_urls[c] for c in ranked_canons[: min(settings.max_fetches_per_batch, settings.max_total_fetches)]
    ]
    fetched_canons: set[str] = set()
    all_pages: list[RawPageRecord] = []

    async def _fetch_batch(urls: list[str], purpose: str) -> list[RawPageRecord]:
        if not urls:
            return []
        act_id = f"ACT-{len(activities_out) + 1:03d}"
        started_at = utc_now_iso()
        t0 = time.monotonic()
        fetch_args: dict[str, Any] = {
            "urls": urls,
            "format": "markdown",
            "links": True,
            "page_metadata": True,
            "purpose": purpose,
            "per_url_timeout_ms": int(min(settings.tool_timeout_seconds * 1000, 45000)),
        }
        emit(
            "fetching",
            "fetch_started",
            f"Fetching {len(urls)} page(s) via TinyFish.",
            "info",
            {"urls": urls},
        )
        try:
            payload = await _call_tinyfish_mcp_tool(
                toolset=toolset,
                tool_name="fetch_content",
                arguments=fetch_args,
                timeout_seconds=max(settings.tool_timeout_seconds, 60.0),
            )
            pages, errors = parse_fetch_results(run_id=run_id, payload=payload)
            for p in pages:
                repo.upsert_raw_page(p)
                fetched_canons.add(p.canonical_url)
            for u in urls:
                cu = canonicalize_url(u)
                if cu:
                    fetched_canons.add(cu)

            err_note = None
            if errors:
                err_note = "; ".join(
                    f"{e.get('url', 'unknown')}: {e.get('error') or e.get('code') or 'fetch failed'}"
                    for e in errors[:3]
                )
                research_gaps.append(f"Some candidate pages failed to fetch: {err_note}")

            duration_ms = int((time.monotonic() - t0) * 1000)
            summary = f"Fetched {len(pages)} page(s)" + (f" ({len(errors)} failed)" if errors else "") + "."
            activities_out.append(
                build_activity_record(
                    activity_id=act_id,
                    tool_name="fetch_content",
                    args=fetch_args,
                    started_at=started_at,
                    ended_at=utc_now_iso(),
                    duration_ms=duration_ms,
                    status="succeeded" if pages else ("failed" if errors else "empty"),
                    result_count=len(pages),
                    summary=summary,
                    error_summary=err_note,
                    settings=settings,
                )
            )
            emit(
                "fetching",
                "fetch_completed",
                summary,
                "success" if pages else "warning",
                {"activity_id": act_id, "fetched_titles": [p.title or p.final_url for p in pages]},
            )
            return pages
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            safe_err = redact_secrets(f"{type(exc).__name__}: {exc}", settings)
            activities_out.append(
                build_activity_record(
                    activity_id=act_id,
                    tool_name="fetch_content",
                    args=fetch_args,
                    started_at=started_at,
                    ended_at=utc_now_iso(),
                    duration_ms=duration_ms,
                    status="failed",
                    result_count=0,
                    summary="Page fetch batch failed.",
                    error_summary=safe_err,
                    settings=settings,
                )
            )
            research_gaps.append(f"TinyFish fetch_content failed: {safe_err}")
            emit("fetching", "tool_error", f"Fetch failed: {safe_err}", "warning", {"activity_id": act_id})
            return []

    all_pages.extend(
        await _fetch_batch(first_batch_urls, "Read top search candidates to extract verbatim quotes and citations")
    )

    # 3. Single citation/remaining-candidate follow-up batch within remaining fetch budget
    remaining_budget = settings.max_total_fetches - len(first_batch_urls)
    if remaining_budget > 0:
        followup_urls: list[str] = []
        # First prefer unfetched top-ranked search candidates, then outbound links from fetched pages
        for c in ranked_canons:
            if c not in fetched_canons and candidate_urls[c] not in followup_urls:
                followup_urls.append(candidate_urls[c])
                if len(followup_urls) >= remaining_budget:
                    break
        if len(followup_urls) < remaining_budget:
            # Score outbound links so we follow likely primary/cited articles instead of nav links
            query_tokens = {
                tok
                for pq in plan.queries
                for tok in re.findall(r"[a-z0-9]{4,}", pq.query.lower())
            }
            scored_links: list[tuple[int, str]] = []
            seen_outbound: set[str] = set()
            for page in all_pages:
                page_host = urlparse(page.final_url or page.url).netloc.lower()
                for link in page.outbound_links:
                    lc = canonicalize_url(link)
                    if (
                        not lc
                        or lc in fetched_canons
                        or lc in seen_outbound
                        or not link.startswith(("http://", "https://"))
                        or link in followup_urls
                    ):
                        continue
                    if any(
                        skip in lc
                        for skip in (
                            "twitter.com/intent",
                            "x.com/intent",
                            "facebook.com/sharer",
                            "linkedin.com/share",
                            "/privacy",
                            "/terms",
                            "/login",
                            "/signup",
                            "/about",
                            "/contact",
                            ".png",
                            ".jpg",
                            ".jpeg",
                            ".svg",
                            ".css",
                            ".js",
                        )
                    ):
                        continue
                    seen_outbound.add(lc)
                    link_lower = link.lower()
                    link_host = urlparse(link).netloc.lower()
                    score = sum(2 for tok in query_tokens if tok in link_lower)
                    if link_host and page_host and link_host != page_host:
                        score += 3  # Prefer external cited sources over same-site navigation
                    if any(hint in link_lower for hint in (".pdf", "doi.org", "arxiv", "hbr.org", "hbs.edu", "research", "study", "report")):
                        score += 3
                    if score > 0:
                        scored_links.append((score, link))
            scored_links.sort(key=lambda pair: pair[0], reverse=True)
            for _, link in scored_links:
                followup_urls.append(link)
                if len(followup_urls) >= remaining_budget:
                    break

        if followup_urls:
            emit(
                "tracing",
                "stage_started",
                f"Stage 3b: Following {len(followup_urls)} additional citation/candidate URL(s).",
                "info",
            )
            all_pages.extend(
                await _fetch_batch(followup_urls, "Follow cited or remaining candidate pages toward earliest source")
            )

    return all_pages, research_gaps


async def run_evidence_extractor(
    *,
    request: ResearchRunRequest,
    breakdown: ClaimBreakdown,
    raw_pages: list[RawPageRecord],
    settings: Settings,
) -> ResearchAgentOutput:
    """LLM Call #2: Extract verbatim quotes, metadata, and citation edges from fetched pages."""
    if not raw_pages:
        return ResearchAgentOutput(
            sources=[],
            edges=[],
            research_gaps=["No pages were successfully fetched via TinyFish."],
            stop_reason="no_pages_fetched",
        )

    pages_payload = [
        {
            "url": p.final_url or p.url,
            "title": p.title,
            "author": p.author,
            "publisher": p.publisher,
            "published_at": p.published_at,
            "updated_at": p.updated_at,
            "outbound_links": p.outbound_links[:25],
            "raw_text_excerpt": p.raw_text[:6000],
        }
        for p in raw_pages
    ]

    prompt_payload = {
        "original_claim": request.original_claim,
        "statements": [s.model_dump() for s in breakdown.statements],
        "fetched_pages": pages_payload,
    }

    return await _run_structured_agent(
        name="evidence_extractor",
        instruction=EVIDENCE_EXTRACTOR_INSTRUCTION,
        prompt=(
            "Extract verbatim quotes, explicit metadata, and citation edges from these TinyFish-fetched pages:\n"
            + json.dumps(prompt_payload, indent=2)
        ),
        output_schema=ResearchAgentOutput,
        settings=settings,
    )


def _extract_urls_recursive(obj: Any) -> list[str]:
    """Collect HTTP(S) URLs from nested TinyResearch JSON or markdown text."""
    found: list[str] = []
    seen: set[str] = set()
    url_re = re.compile(r"https?://[^\s<>\"'\)\]]+")

    def _walk(node: Any) -> None:
        if isinstance(node, str):
            for match in url_re.findall(node):
                cleaned = match.rstrip(".,;:")
                canon = canonicalize_url(cleaned)
                if canon and canon not in seen:
                    seen.add(canon)
                    found.append(cleaned)
        elif isinstance(node, list):
            for item in node:
                _walk(item)
        elif isinstance(node, dict):
            for val in node.values():
                _walk(val)

    _walk(obj)
    return found


async def run_tinyfish_deep_research(
    *,
    run_id: str,
    request: ResearchRunRequest,
    breakdown: ClaimBreakdown,
    toolset: McpToolset,
    settings: Settings,
    repo: RunRepository,
    emit: EventEmitter,
    activities_out: list[SearchActivity],
) -> tuple[list[RawPageRecord], list[str]]:
    """Run TinyResearch (`run_deep_research_async` + `get_deep_research`) then `fetch_content`."""
    research_gaps: list[str] = []
    variants_hint = ", ".join(breakdown.search_variants[:4])
    deep_query = (
        f"Trace the origin and spread of the claim: {request.original_claim!r}. "
        f"Search variants: {variants_hint}. "
        "Identify the earliest verifiable primary source (with exact quote, author, publisher, publication date, and direct URL) "
        "plus later articles that repeat, round, change, or misquote it."
    )
    if request.context:
        deep_query += f" Context: {request.context}."
    if request.region:
        deep_query += f" Region: {request.region}."
    if request.date_range:
        deep_query += f" Date range: {request.date_range}."

    # 1. Start TinyResearch async run
    act_start_id = f"ACT-{len(activities_out) + 1:03d}"
    t0 = time.monotonic()
    started_at = utc_now_iso()
    start_args = {"query": deep_query[:9500], "mode": "deep"}
    emit(
        "searching",
        "search_started",
        "Starting TinyResearch deep provenance investigation...",
        "info",
        {"mode": "deep"},
    )
    start_payload = await _call_tinyfish_mcp_tool(
        toolset=toolset,
        tool_name="run_deep_research_async",
        arguments=start_args,
        timeout_seconds=max(settings.tool_timeout_seconds, 60.0),
    )
    research_run_id = str(start_payload.get("research_run_id") or "").strip()
    activities_out.append(
        build_activity_record(
            activity_id=act_start_id,
            tool_name="run_deep_research_async",
            args=start_args,
            started_at=started_at,
            ended_at=utc_now_iso(),
            duration_ms=int((time.monotonic() - t0) * 1000),
            status="succeeded" if research_run_id else "failed",
            result_count=1 if research_run_id else 0,
            summary=(
                f"Started TinyResearch run {research_run_id}."
                if research_run_id
                else "TinyResearch did not return a research_run_id."
            ),
            settings=settings,
        )
    )
    if not research_run_id:
        research_gaps.append("TinyResearch failed to return a research_run_id.")
        return [], research_gaps

    # 2. Poll get_deep_research until output_ready=True (up to ~10 minutes)
    report_payload: dict[str, Any] = {}
    output_ready = False
    for poll_idx in range(1, 25):
        poll_act_id = f"ACT-{len(activities_out) + 1:03d}"
        pt0 = time.monotonic()
        p_started = utc_now_iso()
        poll_args = {"research_run_id": research_run_id}
        emit(
            "searching",
            "search_started",
            f"Waiting for TinyResearch report (poll {poll_idx}/24)...",
            "info",
            {"research_run_id": research_run_id, "poll": poll_idx},
        )
        poll_res = await _call_tinyfish_mcp_tool(
            toolset=toolset,
            tool_name="get_deep_research",
            arguments=poll_args,
            timeout_seconds=45.0,
        )
        output_ready = bool(poll_res.get("output_ready"))
        report_payload = poll_res
        activities_out.append(
            build_activity_record(
                activity_id=poll_act_id,
                tool_name="get_deep_research",
                args=poll_args,
                started_at=p_started,
                ended_at=utc_now_iso(),
                duration_ms=int((time.monotonic() - pt0) * 1000),
                status="succeeded" if output_ready else "running",
                result_count=1 if output_ready else 0,
                summary=(
                    "TinyResearch report ready."
                    if output_ready
                    else f"TinyResearch still running (status: {poll_res.get('status', 'in_progress')})."
                ),
                settings=settings,
            )
        )
        if output_ready:
            break

    if not output_ready:
        research_gaps.append("TinyResearch did not finish within the polling window.")

    # 3. Extract cited URLs from TinyResearch report and batch-fetch via fetch_content for deterministic verification
    cited_urls = _extract_urls_recursive(report_payload)[: settings.max_total_fetches]
    emit(
        "searching",
        "search_completed",
        f"TinyResearch surfaced {len(cited_urls)} candidate URL(s) for verification.",
        "success" if cited_urls else "warning",
        {"url_count": len(cited_urls)},
    )
    if not cited_urls:
        research_gaps.append("TinyResearch did not return any fetchable HTTP(S) source URLs.")
        return [], research_gaps

    all_pages: list[RawPageRecord] = []
    batch_size = settings.max_fetches_per_batch
    for start_idx in range(0, len(cited_urls), batch_size):
        batch_urls = cited_urls[start_idx : start_idx + batch_size]
        act_id = f"ACT-{len(activities_out) + 1:03d}"
        ft0 = time.monotonic()
        f_started = utc_now_iso()
        fetch_args: dict[str, Any] = {
            "urls": batch_urls,
            "format": "markdown",
            "links": True,
            "page_metadata": True,
            "purpose": "Verify TinyResearch cited sources deterministically",
            "per_url_timeout_ms": int(min(settings.tool_timeout_seconds * 1000, 45000)),
        }
        emit(
            "fetching",
            "fetch_started",
            f"Fetching {len(batch_urls)} TinyResearch-cited page(s) via TinyFetch.",
            "info",
            {"urls": batch_urls},
        )
        try:
            payload = await _call_tinyfish_mcp_tool(
                toolset=toolset,
                tool_name="fetch_content",
                arguments=fetch_args,
                timeout_seconds=max(settings.tool_timeout_seconds, 60.0),
            )
            pages, errors = parse_fetch_results(run_id=run_id, payload=payload)
            for p in pages:
                repo.upsert_raw_page(p)
            all_pages.extend(pages)
            err_note = None
            if errors:
                err_note = "; ".join(
                    f"{e.get('url', 'unknown')}: {e.get('error') or e.get('code') or 'fetch failed'}"
                    for e in errors[:3]
                )
                research_gaps.append(f"Some TinyResearch-cited pages failed to fetch: {err_note}")
            summary = f"Fetched {len(pages)} page(s)" + (f" ({len(errors)} failed)" if errors else "") + "."
            activities_out.append(
                build_activity_record(
                    activity_id=act_id,
                    tool_name="fetch_content",
                    args=fetch_args,
                    started_at=f_started,
                    ended_at=utc_now_iso(),
                    duration_ms=int((time.monotonic() - ft0) * 1000),
                    status="succeeded" if pages else ("failed" if errors else "empty"),
                    result_count=len(pages),
                    summary=summary,
                    error_summary=err_note,
                    settings=settings,
                )
            )
            emit(
                "fetching",
                "fetch_completed",
                summary,
                "success" if pages else "warning",
                {"activity_id": act_id, "fetched_titles": [p.title or p.final_url for p in pages]},
            )
        except Exception as exc:
            safe_err = redact_secrets(f"{type(exc).__name__}: {exc}", settings)
            activities_out.append(
                build_activity_record(
                    activity_id=act_id,
                    tool_name="fetch_content",
                    args=fetch_args,
                    started_at=f_started,
                    ended_at=utc_now_iso(),
                    duration_ms=int((time.monotonic() - ft0) * 1000),
                    status="failed",
                    result_count=0,
                    summary="TinyFetch batch failed.",
                    error_summary=safe_err,
                    settings=settings,
                )
            )
            research_gaps.append(f"TinyFetch failed on TinyResearch URLs: {safe_err}")
            emit("fetching", "tool_error", f"Fetch failed: {safe_err}", "warning", {"activity_id": act_id})

    return all_pages, research_gaps
