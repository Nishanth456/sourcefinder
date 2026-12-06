"""TinyFish MCP sidecar lifecycle and ADK McpToolset adapter."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

from reality_check.models.schemas import SearchActivity, utc_now_iso
from reality_check.settings import Settings, redact_secrets
from reality_check.storage.repository import RawPageRecord


def canonicalize_url(url: str) -> str:
    """Normalize a URL deterministically for deduplication."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{scheme}://{netloc}{path}{query}"


def extract_domain(url: str) -> str:
    """Extract a clean host/domain for display."""
    parsed = urlparse(url or "")
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host or url


def _find_cached_tinyfish_mcp_entrypoint() -> Path | None:
    """Locate cached `@tiny-fish/mcp/dist/index.js` in npm npx cache if available."""
    local_app_data = os.getenv("LOCALAPPDATA", "")
    candidates: list[Path] = []
    if local_app_data:
        npx_root = Path(local_app_data) / "npm-cache" / "_npx"
        if npx_root.exists():
            candidates.extend(npx_root.glob("*/node_modules/@tiny-fish/mcp/dist/index.js"))
    home_npx = Path.home() / ".npm" / "_npx"
    if home_npx.exists():
        candidates.extend(home_npx.glob("*/node_modules/@tiny-fish/mcp/dist/index.js"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


class TinyFishProxyManager:
    """Manages the local `@tiny-fish/mcp` loopback reverse proxy sidecar."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._proc: subprocess.Popen[str] | None = None
        self._started_by_us = False

    @property
    def health_url(self) -> str:
        parsed = urlparse(self._settings.tinyfish_mcp_url)
        return f"{parsed.scheme}://{parsed.netloc}/healthz"

    def is_healthy(self) -> bool:
        """Check whether the local proxy `/healthz` endpoint responds 200."""
        try:
            resp = httpx.get(self.health_url, timeout=2.0)
            return resp.status_code == 200
        except Exception:
            return False

    def ensure_running(self, startup_timeout: float = 25.0) -> bool:
        """Ensure the local TinyFish MCP proxy is listening on loopback.

        Returns True if we spawned the process, False if an existing healthy proxy was reused.
        """
        if self.is_healthy():
            return False

        if not self._settings.tinyfish_auto_start_proxy:
            raise RuntimeError(
                f"TinyFish MCP proxy is not reachable at {self.health_url} and auto-start is disabled."
            )

        if not self._settings.tinyfish_api_key.strip():
            raise RuntimeError("TINYFISH_API_KEY is required to start the TinyFish MCP proxy.")

        env = os.environ.copy()
        env["PORT"] = str(self._settings.mcp_port)
        env["TINYFISH_API_KEY"] = self._settings.tinyfish_api_key

        cached_entry = _find_cached_tinyfish_mcp_entrypoint()
        node_cmd = shutil.which("node")
        if cached_entry and node_cmd:
            cmd = [node_cmd, str(cached_entry)]
        else:
            npx_cmd = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
            cmd = [npx_cmd, "-y", "@tiny-fish/mcp"]

        self._proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self._started_by_us = True

        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline:
            if self.is_healthy():
                return True
            if self._proc.poll() is not None:
                err_text = ""
                if self._proc.stderr:
                    err_text = self._proc.stderr.read() or ""
                safe_err = redact_secrets(err_text.strip(), self._settings)
                raise RuntimeError(
                    f"TinyFish MCP proxy exited prematurely (code {self._proc.returncode}): {safe_err}"
                )
            time.sleep(0.25)

        self.stop()
        raise RuntimeError(f"TinyFish MCP proxy failed to become healthy at {self.health_url}.")

    def stop(self) -> None:
        """Stop the proxy process cleanly if we started it."""
        if not self._started_by_us or self._proc is None:
            return
        proc = self._proc
        self._proc = None
        self._started_by_us = False

        if proc.poll() is not None:
            return

        if os.name == "nt":
            # Kill full process tree on Windows so npx/node children don't linger.
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)


def build_tinyfish_toolset(settings: Settings) -> McpToolset:
    """Create a read-only ADK McpToolset limited to TinyFish search, fetch, and deep research."""
    return McpToolset(
        connection_params=StreamableHTTPConnectionParams(
            url=settings.tinyfish_mcp_url,
            timeout=settings.tool_timeout_seconds,
            sse_read_timeout=max(settings.tool_timeout_seconds * 2.0, 120.0),
            terminate_on_close=False,
        ),
        tool_filter=["search", "fetch_content", "run_deep_research_async", "get_deep_research"],
    )


def unwrap_mcp_tool_response(raw_response: Any) -> dict[str, Any]:
    """Extract structured JSON payload from ADK's MCP tool response dict."""
    if not isinstance(raw_response, dict):
        return {"raw": str(raw_response)}

    structured = raw_response.get("structuredContent")
    if isinstance(structured, dict):
        return structured

    content = raw_response.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text", "")
                if isinstance(text, str):
                    try:
                        parsed = json.loads(text)
                        if isinstance(parsed, dict):
                            return parsed
                    except json.JSONDecodeError:
                        return {"text": text}
    return raw_response


def parse_fetch_results(
    *,
    run_id: str,
    payload: dict[str, Any],
) -> tuple[list[RawPageRecord], list[dict[str, Any]]]:
    """Convert a TinyFish `fetch_content` payload into RawPageRecords and per-URL errors."""
    pages: list[RawPageRecord] = []
    errors: list[dict[str, Any]] = []
    now = utc_now_iso()

    for item in payload.get("results", []) or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        final_url = str(item.get("final_url") or url).strip()
        canonical = canonicalize_url(final_url or url)
        if not canonical:
            continue

        page_meta = item.get("page_metadata")
        if not isinstance(page_meta, dict):
            page_meta = {}

        # Extract dates from top-level fields or page_metadata (article/og tags)
        published_at = _pick_first_str(
            item.get("published_date"),
            item.get("published_at"),
            _nested_meta(page_meta, "article", "published_time"),
            _nested_meta(page_meta, "og", "published_time"),
            _nested_meta(page_meta, "other", "pubdate"),
            _nested_meta(page_meta, "other", "publish-date"),
            _nested_meta(page_meta, "other", "date"),
            _nested_meta(page_meta, "other", "DC.date.issued"),
        )
        updated_at = _pick_first_str(
            item.get("modified_date"),
            item.get("updated_at"),
            _nested_meta(page_meta, "article", "modified_time"),
            _nested_meta(page_meta, "og", "updated_time"),
            _nested_meta(page_meta, "other", "last-modified"),
        )
        author = _pick_first_str(
            item.get("author"),
            _nested_meta(page_meta, "article", "author"),
            _nested_meta(page_meta, "other", "author"),
            _nested_meta(page_meta, "twitter", "creator"),
        )
        publisher = _pick_first_str(
            item.get("site_name"),
            _nested_meta(page_meta, "og", "site_name"),
            _nested_meta(page_meta, "article", "publisher"),
            extract_domain(final_url or url),
        )

        outbound = item.get("links")
        if not isinstance(outbound, list):
            outbound = []
        outbound_urls = [str(link).strip() for link in outbound if isinstance(link, str) and link.strip()]

        raw_text = str(item.get("text") or "")
        pages.append(
            RawPageRecord(
                run_id=run_id,
                canonical_url=canonical,
                url=url or final_url,
                final_url=final_url or url,
                title=_pick_first_str(item.get("title"), _nested_meta(page_meta, "og", "title")),
                author=author,
                publisher=publisher,
                published_at=published_at,
                updated_at=updated_at,
                raw_text=raw_text,
                page_metadata=page_meta,
                outbound_links=outbound_urls,
                fetched_at=now,
            )
        )

    for err in payload.get("errors", []) or []:
        if isinstance(err, dict):
            errors.append(err)

    return pages, errors


def _pick_first_str(*values: Any) -> str | None:
    for val in values:
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list) and val:
            first = val[0]
            if isinstance(first, str) and first.strip():
                return first.strip()
    return None


def _nested_meta(meta: dict[str, Any], section: str, key: str) -> Any:
    sub = meta.get(section)
    if isinstance(sub, dict):
        if key in sub:
            return sub[key]
        lower_key = key.lower()
        for k, v in sub.items():
            if isinstance(k, str) and k.lower() == lower_key:
                return v
    return None


async def close_toolset_safely(toolset: McpToolset) -> None:
    """Close ADK McpToolset without throwing on shutdown cleanup."""
    try:
        await asyncio.wait_for(toolset.close(), timeout=10.0)
    except Exception:
        pass


def build_activity_record(
    *,
    activity_id: str,
    tool_name: str,
    args: dict[str, Any],
    started_at: str,
    ended_at: str,
    duration_ms: int,
    status: str,
    result_count: int,
    summary: str,
    error_summary: str | None = None,
    settings: Settings | None = None,
) -> SearchActivity:
    """Create a sanitized SearchActivity object safe for UI rendering."""
    if tool_name in ("search", "run_deep_research_async"):
        target = str(args.get("query") or "")
    elif tool_name == "get_deep_research":
        target = str(args.get("research_run_id") or "")
    else:
        urls = args.get("urls") or []
        target = ", ".join(str(u) for u in urls[:5])
        if len(urls) > 5:
            target += f" (+{len(urls) - 5} more)"

    allowed_tools = {"search", "fetch_content", "run_deep_research_async", "get_deep_research"}
    normalized_tool = tool_name if tool_name in allowed_tools else "fetch_content"

    return SearchActivity(
        activity_id=activity_id,
        tool_name=normalized_tool,  # type: ignore[arg-type]
        query_or_urls=redact_secrets(target, settings),
        purpose=redact_secrets(str(args.get("purpose") or ""), settings),
        started_at=started_at,
        ended_at=ended_at,
        duration_ms=duration_ms,
        status=status,  # type: ignore[arg-type]
        result_count=result_count,
        summary=redact_secrets(summary, settings),
        error_summary=redact_secrets(error_summary, settings) if error_summary else None,
    )
