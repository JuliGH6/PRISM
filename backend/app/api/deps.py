"""FastAPI dependency helpers reading shared PRISM services from app.state."""

from __future__ import annotations

from fastapi import Request

from app.config import Settings
from app.prism.engine import PrismEngine
from app.prism.storage import PrismStore


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_prism_engine(request: Request) -> PrismEngine:
    return request.app.state.prism_engine


def get_prism_store(request: Request) -> PrismStore:
    return request.app.state.prism_store
