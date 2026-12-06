"""FastAPI application entry point for Reality Check Engine."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from reality_check.api.routes import router
from reality_check.mcp.tinyfish import TinyFishProxyManager
from reality_check.research.pipeline import ResearchPipeline
from reality_check.settings import PROJECT_ROOT, Settings, load_settings
from reality_check.storage.repository import RunRepository


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the Reality Check Engine FastAPI application."""
    cfg = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        repo = RunRepository(cfg.sqlite_path)
        proxy_manager = TinyFishProxyManager(cfg)
        pipeline = ResearchPipeline(
            settings=cfg,
            repo=repo,
            proxy_manager=proxy_manager,
        )
        app.state.settings = cfg
        app.state.repo = repo
        app.state.proxy_manager = proxy_manager
        app.state.pipeline = pipeline
        app.state.active_tasks = {}

        try:
            yield
        finally:
            active: dict[str, asyncio.Task[Any]] = getattr(app.state, "active_tasks", {})
            for task in list(active.values()):
                if not task.done():
                    task.cancel()
            if active:
                await asyncio.gather(*active.values(), return_exceptions=True)
            proxy_manager.stop()

    app = FastAPI(
        title="Reality Check Engine",
        description="Trace a claim to the earliest verifiable source found and compare wording changes.",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(router)

    frontend_dist: Path = PROJECT_ROOT / "frontend" / "dist"
    if frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")

    return app


app = create_app()
