"""End-to-end async research pipeline orchestrating ADK, TinyFish, and verification."""

from __future__ import annotations

import asyncio
from typing import Any

from reality_check.agents.adk_agents import (
    run_decompose_and_plan,
    run_evidence_extractor,
    run_sequential_tinyfish_research,
    run_tinyfish_deep_research,
    run_verdict_agent,
)
from reality_check.mcp.tinyfish import (
    TinyFishProxyManager,
    build_tinyfish_toolset,
    close_toolset_safely,
)
from reality_check.models.schemas import (
    EarliestSourceFinding,
    ResearchResult,
    ResearchRunRequest,
    RunStatus,
    VerdictItem,
    utc_now_iso,
)
from reality_check.settings import Settings, redact_secrets
from reality_check.storage.repository import RunRepository
from reality_check.verification.verifier import verify_and_assemble_evidence


class ResearchPipeline:
    """Coordinates a single-claim investigation from submission to verified timeline."""

    def __init__(
        self,
        *,
        settings: Settings,
        repo: RunRepository,
        proxy_manager: TinyFishProxyManager,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._proxy_manager = proxy_manager

    async def execute_run(self, run_id: str, request: ResearchRunRequest) -> ResearchResult:
        """Execute all six pipeline stages for `run_id`, persisting incremental state."""
        result = self._repo.get_run(run_id)
        if result is None:
            result = self._repo.create_run(run_id, request)

        def emit(
            stage: RunStatus,
            event_type: str,
            summary: str,
            status: str = "info",
            details: dict[str, Any] | None = None,
        ) -> None:
            safe_summary = redact_secrets(summary, self._settings)
            self._repo.append_event(
                run_id=run_id,
                stage=stage,
                event_type=event_type,
                summary=safe_summary,
                status=status,
                details=details or {},
            )

        def transition(stage: RunStatus, summary: str | None = None) -> None:
            result.status = stage
            if summary:
                result.summary = summary
            self._repo.save_result(result)

        emit(
            "queued",
            "run_started",
            f"Started investigation for claim: {request.original_claim}",
            "info",
            {"original_claim": request.original_claim},
        )

        try:
            self._settings.validate_required_credentials()

            # Stage 1 & 2: Split claim & build 3-query plan (LLM Call #1)
            transition("decomposing", "Splitting claim and planning 3 TinyFish searches...")
            emit("decomposing", "stage_started", "Stage 1 & 2: Decomposing claim and planning 3 searches with Gemini ADK.", "info")
            breakdown, plan = await asyncio.wait_for(
                run_decompose_and_plan(request=request, settings=self._settings),
                timeout=self._settings.stage_timeout_seconds,
            )
            result.claim_breakdown = breakdown
            result.research_plan = plan
            self._repo.save_result(result)
            emit(
                "decomposing",
                "claim_decomposed",
                f"Prepared {len(breakdown.statements)} statement(s) and {len(breakdown.search_variants)} search variant(s).",
                "success",
                {
                    "statement_count": len(breakdown.statements),
                    "search_variants": breakdown.search_variants,
                },
            )
            transition("planning", "Research plan ready.")
            emit(
                "planning",
                "plan_ready",
                f"Planned {len(plan.queries)} sequential TinyFish search(es) (fetch cap: {plan.max_fetches}).",
                "success",
                {"queries": [q.query for q in plan.queries]},
            )

            # Stage 3: TinyFish research (Fast: TinySearch+TinyFetch | Deep: TinyResearch+TinyFetch), then ADK extraction (LLM Call #2)
            is_deep = request.research_mode == "deep"
            transition(
                "searching",
                "Running TinyResearch deep investigation and fetching cited pages..."
                if is_deep
                else "Running sequential TinySearch queries and fetching candidate pages...",
            )
            emit(
                "searching",
                "stage_started",
                "Stage 3: Connecting to TinyFish MCP ("
                + ("TinyResearch deep mode" if is_deep else "sequential TinySearch mode")
                + ").",
                "info",
            )

            await asyncio.to_thread(self._proxy_manager.ensure_running)
            toolset = build_tinyfish_toolset(self._settings)
            try:
                if is_deep:
                    fetched_pages, fetch_gaps = await asyncio.wait_for(
                        run_tinyfish_deep_research(
                            run_id=run_id,
                            request=request,
                            breakdown=breakdown,
                            toolset=toolset,
                            settings=self._settings,
                            repo=self._repo,
                            emit=emit,
                            activities_out=result.activities,
                        ),
                        timeout=max(self._settings.run_timeout_seconds, 720.0),
                    )
                else:
                    fetched_pages, fetch_gaps = await asyncio.wait_for(
                        run_sequential_tinyfish_research(
                            run_id=run_id,
                            plan=plan,
                            toolset=toolset,
                            settings=self._settings,
                            repo=self._repo,
                            emit=emit,
                            activities_out=result.activities,
                        ),
                        timeout=self._settings.run_timeout_seconds,
                    )
            finally:
                await close_toolset_safely(toolset)
                self._repo.save_result(result)

            transition("tracing", "Extracting verbatim quotes and citation edges from fetched pages...")
            emit("tracing", "stage_started", f"Extracting quotes and citation edges from {len(fetched_pages)} fetched page(s).", "info")
            research_output = await asyncio.wait_for(
                run_evidence_extractor(
                    request=request,
                    breakdown=breakdown,
                    raw_pages=fetched_pages,
                    settings=self._settings,
                ),
                timeout=self._settings.stage_timeout_seconds,
            )
            if fetch_gaps:
                research_output.research_gaps.extend(fetch_gaps)

            self._repo.save_result(result)
            emit(
                "tracing",
                "research_collected",
                f"Extracted {len(research_output.sources)} candidate source(s) across {len(result.activities)} TinyFish tool call(s).",
                "success" if research_output.sources else "warning",
                {"candidate_count": len(research_output.sources), "activity_count": len(result.activities)},
            )

            # Stage 4: Deterministic verification (plain Python)
            transition("verifying", "Verifying quotes, URLs, dates, and citation links deterministically...")
            emit("verifying", "stage_started", "Stage 4: Running deterministic quote, URL, date, and edge checks.", "info")
            raw_pages = self._repo.get_raw_pages(run_id)
            timeline_sources, undated_sources, excluded_sources, verified_edges, checks = (
                verify_and_assemble_evidence(
                    research_output=research_output,
                    raw_pages=raw_pages,
                )
            )
            result.timeline_sources = timeline_sources
            result.undated_sources = undated_sources
            result.excluded_sources = excluded_sources
            result.source_edges = verified_edges
            result.verification_checks = checks
            self._repo.save_result(result)

            pass_count = sum(1 for c in checks if c.status == "pass")
            fail_count = sum(1 for c in checks if c.status == "fail")
            emit(
                "verifying",
                "verification_completed",
                f"Deterministic checks complete: {len(timeline_sources)} dated verified, "
                f"{len(undated_sources)} undated verified, {len(excluded_sources)} excluded "
                f"({pass_count} check(s) passed, {fail_count} failed).",
                "success" if (timeline_sources or undated_sources) else "warning",
                {
                    "dated_verified": len(timeline_sources),
                    "undated_verified": len(undated_sources),
                    "excluded": len(excluded_sources),
                    "checks_passed": pass_count,
                    "checks_failed": fail_count,
                },
            )

            # Stage 5: Verdict & wording classification (Gemini ADK over verified records only)
            transition("comparing", "Comparing verified wording and building calibrated verdict...")
            emit("comparing", "stage_started", "Stage 5: Classifying wording changes and earliest supported source.", "info")

            verified_all = timeline_sources + undated_sources
            verified_ids = {s.source_id for s in verified_all}
            research_gaps = list(research_output.research_gaps)
            if excluded_sources:
                research_gaps.append(
                    f"{len(excluded_sources)} candidate source(s) failed deterministic fetch/quote verification and were excluded from verdict evidence."
                )

            if not verified_all:
                result.outcome_status = "no_original_source_found"
                result.earliest_source = EarliestSourceFinding(
                    found=False,
                    source_id=None,
                    headline="No original source found in this run",
                    basis="No candidate source passed deterministic fetch and verbatim quote verification.",
                    caveats=research_gaps
                    or ["Search limits, blocked pages, or quote verification failures prevented confirming a source chain."],
                )
                result.summary = (
                    "No verifiable original source was established during this run. "
                    "This reflects the scope and verification results of this search rather than proof that no source exists."
                )
                result.limitations = result.earliest_source.caveats
            else:
                verdict_out = await asyncio.wait_for(
                    run_verdict_agent(
                        request=request,
                        breakdown=breakdown,
                        verified_sources=timeline_sources,
                        undated_sources=undated_sources,
                        excluded_sources=excluded_sources,
                        verified_edges=verified_edges,
                        checks=checks,
                        research_gaps=research_gaps,
                        settings=self._settings,
                    ),
                    timeout=self._settings.stage_timeout_seconds,
                )

                # Enforce strict grounding: earliest_source_id must exist in verified_ids
                earliest_id = (
                    verdict_out.earliest_source_id
                    if verdict_out.earliest_source_id in verified_ids
                    else (
                        timeline_sources[0].source_id
                        if timeline_sources
                        else (undated_sources[0].source_id if undated_sources else None)
                    )
                )
                found_earliest = earliest_id is not None and verdict_out.outcome_status != "no_original_source_found"

                result.outcome_status = verdict_out.outcome_status
                result.earliest_source = EarliestSourceFinding(
                    found=found_earliest,
                    source_id=earliest_id,
                    headline=verdict_out.earliest_headline,
                    basis=verdict_out.earliest_basis,
                    caveats=verdict_out.earliest_caveats,
                )
                result.summary = verdict_out.summary
                result.limitations = list(dict.fromkeys([*verdict_out.limitations, *research_gaps]))

                verdict_by_id: dict[str, VerdictItem] = {}
                for v in verdict_out.verdicts:
                    if v.source_id not in verified_ids:
                        continue
                    compared_id = v.compared_to_source_id if v.compared_to_source_id in verified_ids else None
                    item = VerdictItem(
                        source_id=v.source_id,
                        compared_to_source_id=compared_id,
                        label=v.label,
                        rationale=v.rationale,
                        evidence_quotes=v.evidence_quotes,
                        limitations=v.limitations,
                    )
                    verdict_by_id[v.source_id] = item

                for src in verified_all:
                    if src.source_id in verdict_by_id:
                        v = verdict_by_id[src.source_id]
                        src.relationship_label = v.label
                        src.reasoning_note = v.rationale
                result.verdicts = list(verdict_by_id.values())

            has_gaps = bool(
                result.limitations
                or excluded_sources
                or result.outcome_status != "earliest_source_found"
                or any(a.status == "failed" for a in result.activities)
            )
            result.status = "completed_with_gaps" if has_gaps else "completed"
            result.completed_at = utc_now_iso()
            self._repo.save_result(result)

            emit(
                result.status,
                "verdict_ready",
                result.earliest_source.headline if result.earliest_source else "Verdict ready.",
                "success" if result.outcome_status == "earliest_source_found" else "warning",
                {"outcome_status": result.outcome_status},
            )
            emit(
                result.status,
                "run_completed",
                f"Run finished with status '{result.status}'.",
                "success" if result.status == "completed" else "warning",
                {"run_id": run_id},
            )
            return result

        except asyncio.CancelledError:
            result.status = "cancelled"
            result.completed_at = utc_now_iso()
            result.error_message = "Run was cancelled."
            self._repo.save_result(result)
            emit("cancelled", "run_cancelled", "Research run was cancelled.", "warning", {})
            raise
        except Exception as exc:
            detail = str(exc).strip()
            if isinstance(exc, TimeoutError) and not detail:
                detail = "Operation exceeded configured timeout."
            raw_msg = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
            safe_msg = redact_secrets(raw_msg, self._settings)
            result.status = "failed"
            result.outcome_status = "failed"
            result.completed_at = utc_now_iso()
            result.error_message = safe_msg
            if not result.summary or result.summary.endswith("..."):
                result.summary = f"Run failed: {safe_msg}"
            self._repo.save_result(result)
            emit("failed", "run_failed", f"Run failed: {safe_msg}", "error", {"error": safe_msg})
            return result
