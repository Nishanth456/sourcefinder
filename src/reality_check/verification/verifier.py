"""Deterministic verification of quotes, URLs, dates, edges, and chronology."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from reality_check.agents.schemas import ResearchAgentOutput
from reality_check.mcp.tinyfish import canonicalize_url, extract_domain
from reality_check.models.schemas import (
    DatePrecision,
    SourceEdge,
    SourceRecord,
    VerificationCheck,
    VerificationStatus,
)
from reality_check.storage.repository import RawPageRecord

_WHITESPACE_RE = re.compile(r"\s+")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_DECORATION_RE = re.compile(r"[*_`>#]+")


def is_valid_http_url(url: str | None) -> bool:
    """Validate that a URL is an absolute HTTP(S) URL with a host."""
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def _normalize_text(text: str, *, strip_markdown: bool = False) -> str:
    """Apply narrow, deterministic Unicode/whitespace normalization for quote matching."""
    normalized = (
        text.replace("\u00a0", " ")
        .replace("\u200b", "")
        .replace("\ufeff", "")
        .replace("“", '"')
        .replace("”", '"')
        .replace("„", '"')
        .replace("‘", "'")
        .replace("’", "'")
        .replace("—", "-")
        .replace("–", "-")
    )
    if strip_markdown:
        normalized = _MD_LINK_RE.sub(r"\1", normalized)
        normalized = _MD_DECORATION_RE.sub("", normalized)
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip()
    return normalized


def verify_quote_in_text(quote: str | None, page_text: str) -> tuple[VerificationStatus, str]:
    """Deterministically verify that `quote` exists inside fetched `page_text`."""
    if not quote or not quote.strip():
        return "fail", "No verbatim quote was provided."
    if not page_text or not page_text.strip():
        return "fail", "Fetched page contained no extractable text."

    raw_quote = quote.strip()
    if raw_quote in page_text:
        return "pass", "Exact character-for-character substring match in fetched page text."

    norm_quote = _normalize_text(raw_quote, strip_markdown=False)
    norm_page = _normalize_text(page_text, strip_markdown=False)
    if norm_quote and norm_quote in norm_page:
        return "pass", "Verified in fetched page text after whitespace and Unicode punctuation normalization."

    md_quote = _normalize_text(raw_quote, strip_markdown=True)
    md_page = _normalize_text(page_text, strip_markdown=True)
    if md_quote and md_quote in md_page:
        return "pass", "Verified in fetched page text after stripping Markdown formatting and normalizing whitespace."

    return "fail", "Quoted passage was not found verbatim in the fetched page text."


def parse_publication_date(raw_date: str | None) -> tuple[datetime | None, DatePrecision]:
    """Parse a date string without inventing missing components."""
    if not raw_date or not isinstance(raw_date, str):
        return None, "unknown"
    text = raw_date.strip()
    if not text or text.lower() in {"unknown", "null", "none", "n/a"}:
        return None, "unknown"

    # Year only: YYYY
    if re.fullmatch(r"\d{4}", text):
        year = int(text)
        if 1900 <= year <= 2100:
            return datetime(year, 1, 1, tzinfo=timezone.utc), "year"
        return None, "unknown"

    # Year-month: YYYY-MM
    m_ym = re.fullmatch(r"(\d{4})-(\d{1,2})", text)
    if m_ym:
        y, m = int(m_ym.group(1)), int(m_ym.group(2))
        if 1900 <= y <= 2100 and 1 <= m <= 12:
            return datetime(y, m, 1, tzinfo=timezone.utc), "month"
        return None, "unknown"

    # ISO date: YYYY-MM-DD
    m_ymd = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m_ymd:
        y, m, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        try:
            return datetime(y, m, d, tzinfo=timezone.utc), "day"
        except ValueError:
            return None, "unknown"

    # Full ISO datetime
    try:
        iso_candidate = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        precision: DatePrecision = "datetime" if ("T" in text or ":" in text) else "day"
        return dt, precision
    except ValueError:
        pass

    # Common human formats
    for fmt, prec in (
        ("%B %d, %Y", "day"),
        ("%b %d, %Y", "day"),
        ("%d %B %Y", "day"),
        ("%d %b %Y", "day"),
        ("%B %Y", "month"),
        ("%b %Y", "month"),
        ("%Y/%m/%d", "day"),
    ):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return dt, prec  # type: ignore[return-value]
        except ValueError:
            continue

    # RFC 2822 (e.g., "Wed, 21 Oct 2015 07:28:00 GMT")
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt, "datetime"
    except Exception:
        return None, "unknown"


def _precision_rank(precision: DatePrecision) -> int:
    return {"datetime": 0, "day": 1, "month": 2, "year": 3, "unknown": 4}[precision]


def verify_and_assemble_evidence(
    *,
    research_output: ResearchAgentOutput,
    raw_pages: dict[str, RawPageRecord],
) -> tuple[
    list[SourceRecord],
    list[SourceRecord],
    list[SourceRecord],
    list[SourceEdge],
    list[VerificationCheck],
]:
    """Deterministically verify candidate sources, quotes, dates, and edges.

    Returns:
        (timeline_sources, undated_sources, excluded_sources, verified_edges, checks)
    """
    checks: list[VerificationCheck] = []
    check_counter = 0

    def add_check(
        target_type: str,
        target_id: str,
        check_name: str,
        status: VerificationStatus,
        explanation: str,
    ) -> None:
        nonlocal check_counter
        check_counter += 1
        checks.append(
            VerificationCheck(
                check_id=f"CHK-{check_counter:03d}",
                target_type=target_type,  # type: ignore[arg-type]
                target_id=target_id,
                check_name=check_name,
                status=status,
                explanation=explanation,
            )
        )

    # Index raw pages by both canonical url and canonical final_url
    page_index: dict[str, RawPageRecord] = dict(raw_pages)
    for page in raw_pages.values():
        for alias in (page.url, page.final_url):
            c = canonicalize_url(alias)
            if c and c not in page_index:
                page_index[c] = page

    deduped_sources: dict[str, SourceRecord] = {}
    dated_records: list[tuple[tuple[datetime, int, str, str], SourceRecord]] = []
    undated_records: list[SourceRecord] = []
    excluded_records: list[SourceRecord] = []

    for idx, cand in enumerate(research_output.sources, start=1):
        source_id = f"SRC-{idx:03d}"
        url_ok = is_valid_http_url(cand.url)
        add_check(
            "source",
            source_id,
            "url_format",
            "pass" if url_ok else "fail",
            "Valid absolute HTTP(S) URL." if url_ok else f"Invalid URL: {cand.url}",
        )

        canon = canonicalize_url(cand.url) if url_ok else ""
        if canon and canon in deduped_sources:
            # Skip duplicate candidate URL for the same page
            continue

        raw_page = page_index.get(canon) if canon else None
        if raw_page is None:
            record = SourceRecord(
                source_id=source_id,
                title=cand.title,
                author=cand.author,
                publisher=cand.publisher or (extract_domain(cand.url) if url_ok else None),
                published_at=None,
                updated_at=None,
                date_precision="unknown",
                date_basis="unknown",
                url=cand.url,
                canonical_url=canon or None,
                exact_quote=cand.exact_quote,
                supporting_context=cand.supporting_context,
                claim_statement_id=cand.claim_statement_id,
                source_type=cand.source_type,
                cited_url=cand.cited_url,
                relationship_basis=cand.relationship_basis,
                verification_status="fail",
                relationship_label="unresolved",
                reasoning_note="Excluded from verified evidence: page was not fetched via TinyFish during this run.",
                fetch_status="search_only",
            )
            add_check(
                "source",
                source_id,
                "page_fetched",
                "fail",
                "Candidate URL was not present in TinyFish fetched pages for this run.",
            )
            excluded_records.append(record)
            if canon:
                deduped_sources[canon] = record
            continue

        add_check(
            "source",
            source_id,
            "page_fetched",
            "pass",
            f"Fetched via TinyFish at {raw_page.fetched_at}.",
        )

        # Quote check against fetched raw text
        quote_status, quote_expl = verify_quote_in_text(cand.exact_quote, raw_page.raw_text)
        add_check("source", source_id, "quote_verbatim", quote_status, quote_expl)

        # Prefer extracted page metadata if candidate left metadata blank, without mixing updated_at into published_at
        published_raw = cand.published_at or raw_page.published_at
        updated_raw = cand.updated_at or raw_page.updated_at

        pub_dt, pub_prec = parse_publication_date(published_raw)
        if published_raw and pub_dt is None:
            add_check(
                "source",
                source_id,
                "publication_date",
                "fail",
                f"Unparseable publication date '{published_raw}'; treated as unknown.",
            )
            published_clean = None
            date_basis = "unknown"
        elif pub_dt is not None:
            published_clean = published_raw.strip() if isinstance(published_raw, str) else pub_dt.isoformat()
            date_basis = cand.date_basis if cand.date_basis != "unknown" else (
                "page_metadata" if raw_page.published_at else "extracted_text"
            )
            add_check(
                "source",
                source_id,
                "publication_date",
                "pass",
                f"Verified publication date ({pub_prec}) from {date_basis}.",
            )
        else:
            published_clean = None
            date_basis = "unknown"
            add_check(
                "source",
                source_id,
                "publication_date",
                "unknown",
                "No verifiable original publication date found on page.",
            )

        # Check updated_at separately so it is never confused with original publication date
        upd_dt, _ = parse_publication_date(updated_raw)
        updated_clean = updated_raw.strip() if (updated_raw and upd_dt is not None) else None

        overall_status: VerificationStatus = "pass" if (url_ok and quote_status == "pass") else "fail"
        raw_hash = hashlib.sha256(raw_page.raw_text.encode("utf-8", errors="ignore")).hexdigest()[:16]

        record = SourceRecord(
            source_id=source_id,
            title=cand.title or raw_page.title,
            author=cand.author or raw_page.author,
            publisher=cand.publisher or raw_page.publisher or extract_domain(raw_page.final_url),
            published_at=published_clean,
            updated_at=updated_clean,
            date_precision=pub_prec,
            date_basis=date_basis,
            url=raw_page.final_url or raw_page.url,
            canonical_url=raw_page.canonical_url,
            exact_quote=cand.exact_quote,
            supporting_context=cand.supporting_context,
            claim_statement_id=cand.claim_statement_id,
            source_type=cand.source_type,
            cited_url=cand.cited_url,
            relationship_basis=cand.relationship_basis,
            verification_status=overall_status,
            relationship_label="unresolved",
            reasoning_note=cand.reasoning_note if overall_status == "pass" else f"Failed quote verification: {quote_expl}",
            fetched_at=raw_page.fetched_at,
            fetch_status="fetched",
            raw_text_hash=raw_hash,
            raw_text_length=len(raw_page.raw_text),
            outbound_links=raw_page.outbound_links[:50],
        )

        deduped_sources[raw_page.canonical_url] = record
        if canon:
            deduped_sources[canon] = record

        if overall_status != "pass":
            excluded_records.append(record)
        elif pub_dt is not None:
            sort_key = (
                pub_dt,
                _precision_rank(pub_prec),
                (record.publisher or "").lower(),
                (record.title or "").lower(),
            )
            dated_records.append((sort_key, record))
        else:
            undated_records.append(record)

    # Sort verified dated sources oldest-first; undated deterministically by publisher/title
    dated_records.sort(key=lambda pair: pair[0])
    timeline_sources = [pair[1] for pair in dated_records]
    undated_records.sort(key=lambda r: ((r.publisher or "").lower(), (r.title or "").lower(), r.url))

    # Build lookup by source_id and canonical_url for edge validation
    verified_by_id: dict[str, SourceRecord] = {
        r.source_id: r for r in (timeline_sources + undated_records)
    }
    verified_by_canon: dict[str, SourceRecord] = {}
    for r in timeline_sources + undated_records:
        if r.canonical_url:
            verified_by_canon[r.canonical_url] = r
        c = canonicalize_url(r.url)
        if c:
            verified_by_canon[c] = r

    verified_edges: list[SourceEdge] = []
    for idx, edge in enumerate(research_output.edges, start=1):
        edge_id = f"EDGE-{idx:03d}"
        from_canon = canonicalize_url(edge.from_url)
        to_canon = canonicalize_url(edge.to_url)
        from_rec = verified_by_canon.get(from_canon)
        to_rec = verified_by_canon.get(to_canon)

        if from_rec is None:
            add_check(
                "edge",
                edge_id,
                "edge_source_verified",
                "fail",
                f"Origin source {edge.from_url} is not a verified fetched source.",
            )
            continue

        # Link verification for hyperlinks/cites
        from_page = page_index.get(from_canon)
        outbound_canons = {canonicalize_url(u) for u in (from_page.outbound_links if from_page else [])}
        link_present = bool(
            to_canon and (
                to_canon in outbound_canons
                or (from_page and edge.to_url in from_page.raw_text)
            )
        )

        if edge.edge_type == "hyperlinks" and not link_present:
            edge_status: VerificationStatus = "fail"
            add_check(
                "edge",
                edge_id,
                "hyperlink_present",
                "fail",
                f"Hyperlink to {edge.to_url} was not found in outbound links of {from_rec.source_id}.",
            )
        elif to_rec is not None:
            edge_status = "pass" if (link_present or edge.edge_type != "hyperlinks") else "unknown"
            add_check(
                "edge",
                edge_id,
                "edge_target_resolved",
                edge_status,
                f"Resolved edge {from_rec.source_id} -> {to_rec.source_id} ({edge.edge_type}).",
            )
        else:
            edge_status = "unknown"
            add_check(
                "edge",
                edge_id,
                "edge_target_resolved",
                "unknown",
                f"External target {edge.to_url} was not fetched/verified in this run.",
            )

        if to_rec is not None and from_rec.cites_source_id is None:
            from_rec.cites_source_id = to_rec.source_id

        verified_edges.append(
            SourceEdge(
                edge_id=edge_id,
                from_source_id=from_rec.source_id,
                to_source_id=to_rec.source_id if to_rec else None,
                external_url=None if to_rec else (edge.to_url if is_valid_http_url(edge.to_url) else None),
                edge_type=edge.edge_type,
                evidence=edge.evidence,
                confidence=edge.confidence,
                verification_status=edge_status,
            )
        )

    # Timeline consistency check
    if timeline_sources:
        add_check(
            "timeline",
            "TIMELINE",
            "chronology_order",
            "pass",
            f"Ordered {len(timeline_sources)} dated source(s) by verified publication date; "
            f"{len(undated_records)} undated source(s) placed in separate uncertain-order group.",
        )
    else:
        add_check(
            "timeline",
            "TIMELINE",
            "chronology_order",
            "unknown",
            "No dated verified sources available to build a chronological sequence.",
        )

    return timeline_sources, undated_records, excluded_records, verified_edges, checks
