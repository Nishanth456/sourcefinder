"""SQLite persistence repository for runs, progress events, and raw fetched pages."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from reality_check.models.schemas import (
    ResearchResult,
    ResearchRunRequest,
    RunEvent,
    RunStatus,
    utc_now_iso,
)


@dataclass
class RawPageRecord:
    """Raw fetched page content kept separate from user-facing source summaries."""

    run_id: str
    canonical_url: str
    url: str
    final_url: str
    title: str | None
    author: str | None
    publisher: str | None
    published_at: str | None
    updated_at: str | None
    raw_text: str
    page_metadata: dict[str, Any]
    outbound_links: list[str]
    fetched_at: str


class RunRepository:
    """Thread-safe SQLite repository for Reality Check Engine runs."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS research_runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    original_claim TEXT NOT NULL,
                    context TEXT,
                    region TEXT,
                    language TEXT,
                    date_range TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT,
                    result_json TEXT NOT NULL,
                    error_message TEXT
                );

                CREATE TABLE IF NOT EXISTS run_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES research_runs(run_id) ON DELETE CASCADE,
                    UNIQUE (run_id, seq)
                );

                CREATE TABLE IF NOT EXISTS raw_pages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    url TEXT NOT NULL,
                    final_url TEXT NOT NULL,
                    title TEXT,
                    author TEXT,
                    publisher TEXT,
                    published_at TEXT,
                    updated_at TEXT,
                    raw_text TEXT NOT NULL,
                    page_metadata_json TEXT NOT NULL,
                    outbound_links_json TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES research_runs(run_id) ON DELETE CASCADE,
                    UNIQUE (run_id, canonical_url)
                );
                """
            )

    def create_run(self, run_id: str, request: ResearchRunRequest) -> ResearchResult:
        """Create and persist a new queued run."""
        now = utc_now_iso()
        initial = ResearchResult(
            run_id=run_id,
            status="queued",
            original_claim=request.original_claim,
            research_mode=request.research_mode,
            context=request.context,
            region=request.region,
            language=request.language,
            date_range=request.date_range,
            created_at=now,
            updated_at=now,
            summary="Queued for research.",
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO research_runs (
                    run_id, status, original_claim, context, region, language,
                    date_range, created_at, updated_at, completed_at, result_json, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    initial.status,
                    initial.original_claim,
                    initial.context,
                    initial.region,
                    initial.language,
                    initial.date_range,
                    initial.created_at,
                    initial.updated_at,
                    None,
                    initial.model_dump_json(),
                    None,
                ),
            )
        return initial

    def save_result(self, result: ResearchResult) -> None:
        """Persist the latest structured run state."""
        result.updated_at = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE research_runs
                SET status = ?, updated_at = ?, completed_at = ?, result_json = ?, error_message = ?
                WHERE run_id = ?
                """,
                (
                    result.status,
                    result.updated_at,
                    result.completed_at,
                    result.model_dump_json(),
                    result.error_message,
                    result.run_id,
                ),
            )

    def get_run(self, run_id: str) -> ResearchResult | None:
        """Fetch a run and its recorded events."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM research_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            result = ResearchResult.model_validate_json(row["result_json"])
            event_rows = conn.execute(
                """
                SELECT run_id, seq, timestamp, stage, event_type, summary, status, details_json
                FROM run_events
                WHERE run_id = ?
                ORDER BY seq ASC
                """,
                (run_id,),
            ).fetchall()
            result.events = [
                RunEvent(
                    run_id=er["run_id"],
                    seq=er["seq"],
                    timestamp=er["timestamp"],
                    stage=er["stage"],
                    event_type=er["event_type"],
                    summary=er["summary"],
                    status=er["status"],
                    details=json.loads(er["details_json"]),
                )
                for er in event_rows
            ]
            return result

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent runs ordered newest first for UI history."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT run_id, status, original_claim, created_at, updated_at, completed_at
                FROM research_runs
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def append_event(
        self,
        *,
        run_id: str,
        stage: RunStatus,
        event_type: str,
        summary: str,
        status: str = "info",
        details: dict[str, Any] | None = None,
    ) -> RunEvent:
        """Append a sequenced, sanitized event to a run."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM run_events WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            next_seq = int(row["max_seq"]) + 1 if row else 1
            event = RunEvent(
                run_id=run_id,
                seq=next_seq,
                stage=stage,
                event_type=event_type,
                summary=summary,
                status=status,  # type: ignore[arg-type]
                details=details or {},
            )
            conn.execute(
                """
                INSERT INTO run_events (
                    run_id, seq, timestamp, stage, event_type, summary, status, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.run_id,
                    event.seq,
                    event.timestamp,
                    event.stage,
                    event.event_type,
                    event.summary,
                    event.status,
                    json.dumps(event.details),
                ),
            )
            return event

    def get_events_after(self, run_id: str, after_seq: int = 0) -> list[RunEvent]:
        """Return events with seq > after_seq for SSE streaming."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT run_id, seq, timestamp, stage, event_type, summary, status, details_json
                FROM run_events
                WHERE run_id = ? AND seq > ?
                ORDER BY seq ASC
                """,
                (run_id, after_seq),
            ).fetchall()
            return [
                RunEvent(
                    run_id=r["run_id"],
                    seq=r["seq"],
                    timestamp=r["timestamp"],
                    stage=r["stage"],
                    event_type=r["event_type"],
                    summary=r["summary"],
                    status=r["status"],
                    details=json.loads(r["details_json"]),
                )
                for r in rows
            ]

    def upsert_raw_page(self, page: RawPageRecord) -> None:
        """Store fetched raw page content for deterministic quote verification."""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO raw_pages (
                    run_id, canonical_url, url, final_url, title, author, publisher,
                    published_at, updated_at, raw_text, page_metadata_json,
                    outbound_links_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, canonical_url) DO UPDATE SET
                    url = excluded.url,
                    final_url = excluded.final_url,
                    title = excluded.title,
                    author = excluded.author,
                    publisher = excluded.publisher,
                    published_at = excluded.published_at,
                    updated_at = excluded.updated_at,
                    raw_text = excluded.raw_text,
                    page_metadata_json = excluded.page_metadata_json,
                    outbound_links_json = excluded.outbound_links_json,
                    fetched_at = excluded.fetched_at
                """,
                (
                    page.run_id,
                    page.canonical_url,
                    page.url,
                    page.final_url,
                    page.title,
                    page.author,
                    page.publisher,
                    page.published_at,
                    page.updated_at,
                    page.raw_text,
                    json.dumps(page.page_metadata),
                    json.dumps(page.outbound_links),
                    page.fetched_at,
                ),
            )

    def get_raw_pages(self, run_id: str) -> dict[str, RawPageRecord]:
        """Load all fetched raw pages for a run keyed by canonical_url."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM raw_pages WHERE run_id = ?",
                (run_id,),
            ).fetchall()
            pages: dict[str, RawPageRecord] = {}
            for r in rows:
                pages[r["canonical_url"]] = RawPageRecord(
                    run_id=r["run_id"],
                    canonical_url=r["canonical_url"],
                    url=r["url"],
                    final_url=r["final_url"],
                    title=r["title"],
                    author=r["author"],
                    publisher=r["publisher"],
                    published_at=r["published_at"],
                    updated_at=r["updated_at"],
                    raw_text=r["raw_text"],
                    page_metadata=json.loads(r["page_metadata_json"]),
                    outbound_links=json.loads(r["outbound_links_json"]),
                    fetched_at=r["fetched_at"],
                )
            return pages
