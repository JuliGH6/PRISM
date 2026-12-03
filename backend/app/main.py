"""FastAPI application entrypoint for PRISM — Post-Browser Data-Driven AI Agent Platform."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import health, prism
from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient
from app.config import Settings, get_settings
from app.prism.engine import PrismEngine
from app.prism.storage import PrismStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def create_app(
    *,
    settings: Settings | None = None,
    keenable_client: KeenableClient | None = None,
    llm_client: LLMClient | None = None,
    prism_store: PrismStore | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        keenable = keenable_client or KeenableClient(cfg)
        llm = llm_client or LLMClient(cfg)
        p_store = prism_store or PrismStore(cfg.database_path)
        await p_store.init()

        app.state.settings = cfg
        app.state.keenable = keenable
        app.state.llm = llm
        app.state.prism_store = p_store
        app.state.prism_engine = PrismEngine(
            settings=cfg,
            keenable=keenable,
            llm=llm,
            store=p_store,
        )
        try:
            yield
        finally:
            if keenable_client is None:
                await keenable.aclose()
            if llm_client is None:
                await llm.aclose()

    app = FastAPI(
        title="PRISM — Post-Browser AI Agent API",
        version="0.1.0",
        description=(
            "Data-driven post-browser AI agent platform powered by Keenable. "
            "Acquires raw web data and compiles adaptive briefs, weighted decision matrices, "
            "timelines, audio briefings, action decks, and live JSON/CSV datasets."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(prism.router)

    if FRONTEND_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_frontend() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app


app = create_app()
