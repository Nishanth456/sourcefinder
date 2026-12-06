"""Application configuration and secret-redaction utilities."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"

_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"tf_[0-9A-Za-z\-_]{12,}"),
]


class Settings(BaseModel):
    """Runtime settings loaded from environment variables."""

    google_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-3.8-flash")
    tinyfish_api_key: str = Field(default="")
    tinyfish_mcp_url: str = Field(default="http://127.0.0.1:3711/mcp")
    tinyfish_auto_start_proxy: bool = Field(default=True)
    database_url: str = Field(default="sqlite:///./data/reality_check.db")

    # Bounded research budgets and timeouts
    max_queries_per_statement: int = Field(default=3, ge=1, le=10)
    max_total_queries: int = Field(default=3, ge=1, le=10)
    max_fetches_per_batch: int = Field(default=5, ge=1, le=10)
    max_total_fetches: int = Field(default=8, ge=1, le=20)
    max_citation_depth: int = Field(default=2, ge=1, le=5)
    tool_timeout_seconds: float = Field(default=45.0, ge=5.0, le=180.0)
    stage_timeout_seconds: float = Field(default=150.0, ge=15.0, le=300.0)
    run_timeout_seconds: float = Field(default=420.0, ge=30.0, le=900.0)

    @property
    def sqlite_path(self) -> Path:
        """Resolve the SQLite file path from DATABASE_URL."""
        raw = self.database_url.strip()
        if raw.startswith("sqlite:///"):
            rel_or_abs = raw[len("sqlite:///"):]
            path = Path(rel_or_abs)
            if not path.is_absolute():
                path = (PROJECT_ROOT / path).resolve()
            return path
        return (PROJECT_ROOT / "data" / "reality_check.db").resolve()

    @property
    def mcp_port(self) -> int:
        """Extract the loopback port from TINYFISH_MCP_URL."""
        parsed = urlparse(self.tinyfish_mcp_url)
        if parsed.port:
            return parsed.port
        return 3711

    def validate_required_credentials(self) -> None:
        """Ensure required API credentials are configured without exposing values."""
        missing: list[str] = []
        if not self.google_api_key.strip():
            missing.append("GOOGLE_API_KEY")
        if not self.tinyfish_api_key.strip():
            missing.append("TINYFISH_API_KEY")
        if missing:
            raise ValueError(f"Missing required environment variable(s): {', '.join(missing)}")


def load_settings(env_path: Path | None = None) -> Settings:
    """Load settings from `.env` (if present) and process environment."""
    target = env_path or DEFAULT_ENV_PATH
    if target.exists():
        load_dotenv(target, override=False)

    return Settings(
        google_api_key=os.getenv("GOOGLE_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash",
        tinyfish_api_key=os.getenv("TINYFISH_API_KEY", "").strip(),
        tinyfish_mcp_url=os.getenv("TINYFISH_MCP_URL", "http://127.0.0.1:3711/mcp").strip()
        or "http://127.0.0.1:3711/mcp",
        tinyfish_auto_start_proxy=os.getenv("TINYFISH_AUTO_START_PROXY", "true").strip().lower()
        in {"1", "true", "yes", "on"},
        database_url=os.getenv("DATABASE_URL", "sqlite:///./data/reality_check.db").strip()
        or "sqlite:///./data/reality_check.db",
    )


def redact_secrets(text: str, settings: Settings | None = None) -> str:
    """Redact API keys and common credential formats from logs or UI messages."""
    if not text:
        return text
    sanitized = text
    candidates: list[str] = []
    if settings is not None:
        candidates.extend([settings.google_api_key, settings.tinyfish_api_key])
    for env_name in ("GOOGLE_API_KEY", "TINYFISH_API_KEY"):
        val = os.getenv(env_name, "").strip()
        if val:
            candidates.append(val)
    for secret in candidates:
        if secret and len(secret) >= 6:
            sanitized = sanitized.replace(secret, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        sanitized = pattern.sub("[REDACTED]", sanitized)
    return sanitized
