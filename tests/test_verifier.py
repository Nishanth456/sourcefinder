"""Unit tests for deterministic quote, date, URL, and edge verification."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from reality_check.agents.schemas import (
    CandidateEdgeOutput,
    CandidateSourceOutput,
    ResearchAgentOutput,
)
from reality_check.settings import Settings, redact_secrets
from reality_check.storage.repository import RawPageRecord
from reality_check.verification.verifier import (
    is_valid_http_url,
    parse_publication_date,
    verify_and_assemble_evidence,
    verify_quote_in_text,
)


class VerifierTests(unittest.TestCase):
    def test_quote_verification_exact_and_normalized(self) -> None:
        page = (
            "# Bangalore Tech Boom\n\n"
            "Observers have long asked whether **Bangalore** is the "
            "[next Silicon Valley](https://example.org/sv) — a phrase used since the 1990s."
        )
        status_exact, _ = verify_quote_in_text("Observers have long asked", page)
        self.assertEqual(status_exact, "pass")

        status_md, _ = verify_quote_in_text(
            "whether Bangalore is the next Silicon Valley - a phrase used since the 1990s.",
            page,
        )
        self.assertEqual(status_md, "pass")

        status_missing, _ = verify_quote_in_text("This sentence does not exist anywhere.", page)
        self.assertEqual(status_missing, "fail")

    def test_date_parsing_preserves_precision(self) -> None:
        dt_year, prec_year = parse_publication_date("2004")
        self.assertIsNotNone(dt_year)
        self.assertEqual(prec_year, "year")

        dt_month, prec_month = parse_publication_date("2004-05")
        self.assertIsNotNone(dt_month)
        self.assertEqual(prec_month, "month")

        dt_day, prec_day = parse_publication_date("2004-05-12")
        self.assertIsNotNone(dt_day)
        self.assertEqual(prec_day, "day")

        dt_bad, prec_bad = parse_publication_date("sometime in spring")
        self.assertIsNone(dt_bad)
        self.assertEqual(prec_bad, "unknown")

    def test_verify_and_assemble_filters_unfetched_and_keeps_updated_separate(self) -> None:
        raw_pages = {
            "https://early.example.com/article": RawPageRecord(
                run_id="run1",
                canonical_url="https://early.example.com/article",
                url="https://early.example.com/article",
                final_url="https://early.example.com/article",
                title="Early Article",
                author="Jane Doe",
                publisher="Early Press",
                published_at="2001-03-10",
                updated_at="2020-01-01",
                raw_text="In 2001, writers called Bangalore the next Silicon Valley.",
                page_metadata={},
                outbound_links=[],
                fetched_at="2026-12-06T00:00:00Z",
            ),
            "https://later.example.com/updated-only": RawPageRecord(
                run_id="run1",
                canonical_url="https://later.example.com/updated-only",
                url="https://later.example.com/updated-only",
                final_url="https://later.example.com/updated-only",
                title="Updated Only Page",
                author=None,
                publisher="Later Blog",
                published_at=None,
                updated_at="2024-06-01",
                raw_text="As reported earlier, Bangalore is the next Silicon Valley.",
                page_metadata={},
                outbound_links=["https://early.example.com/article"],
                fetched_at="2026-12-06T00:00:01Z",
            ),
        }

        research_out = ResearchAgentOutput(
            sources=[
                CandidateSourceOutput(
                    url="https://early.example.com/article",
                    exact_quote="writers called Bangalore the next Silicon Valley.",
                    published_at="2001-03-10",
                    date_precision="day",
                    date_basis="byline",
                    source_type="reporting",
                ),
                CandidateSourceOutput(
                    url="https://later.example.com/updated-only",
                    exact_quote="Bangalore is the next Silicon Valley.",
                    published_at=None,
                    updated_at="2024-06-01",
                    source_type="commentary",
                ),
                CandidateSourceOutput(
                    url="https://unfetched.example.com/snippet-only",
                    exact_quote="Never fetched page",
                ),
                CandidateSourceOutput(
                    url="https://early.example.com/article/",  # canonical duplicate
                    exact_quote="writers called Bangalore the next Silicon Valley.",
                ),
            ],
            edges=[
                CandidateEdgeOutput(
                    from_url="https://later.example.com/updated-only",
                    to_url="https://early.example.com/article",
                    edge_type="hyperlinks",
                    evidence="Linked directly in body",
                    confidence="high",
                )
            ],
        )

        timeline, undated, excluded, edges, checks = verify_and_assemble_evidence(
            research_output=research_out,
            raw_pages=raw_pages,
        )

        self.assertEqual(len(timeline), 1)
        self.assertEqual(timeline[0].published_at, "2001-03-10")
        self.assertEqual(len(undated), 1)
        self.assertIsNone(undated[0].published_at)
        self.assertEqual(undated[0].updated_at, "2024-06-01")
        self.assertEqual(len(excluded), 1)
        self.assertEqual(excluded[0].fetch_status, "search_only")
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].verification_status, "pass")
        self.assertTrue(any(c.check_name == "hyperlink_present" or c.check_name == "edge_target_resolved" for c in checks))

    def test_url_and_secret_redaction(self) -> None:
        self.assertTrue(is_valid_http_url("https://example.org/a"))
        self.assertFalse(is_valid_http_url("javascript:alert(1)"))
        cfg = Settings(google_api_key="AIzaFakeKey1234567890123456", tinyfish_api_key="tf_secret_token_987654")
        redacted = redact_secrets(
            "Failed with AIzaFakeKey1234567890123456 and tf_secret_token_987654",
            cfg,
        )
        self.assertNotIn("AIzaFakeKey", redacted)
        self.assertNotIn("tf_secret_token", redacted)
        self.assertIn("[REDACTED]", redacted)


if __name__ == "__main__":
    unittest.main()
