"""Healthcheck and service readiness endpoints for PRISM."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import get_app_settings
from app.config import Settings

router = APIRouter(tags=["health"])


class ProviderStatus(BaseModel):
    app_name: str
    keenable_mode: Literal["keyed", "keyless"]
    keenable_time_machine_configured: bool
    wayback_fallback_enabled: bool
    active_llm_provider: Literal["anthropic", "verda", "heuristic"]
    fast_model: str
    strong_model: str


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/v1/status", response_model=ProviderStatus)
async def status(settings: Settings = Depends(get_app_settings)) -> ProviderStatus:
    fast_model, strong_model = settings.active_llm_models
    return ProviderStatus(
        app_name=settings.app_name,
        keenable_mode=settings.keenable_mode,
        keenable_time_machine_configured=bool(
            settings.keenable_api_key and settings.keenable_enable_time_machine
        ),
        wayback_fallback_enabled=settings.enable_wayback_fallback,
        active_llm_provider=settings.active_llm_provider,
        fast_model=fast_model,
        strong_model=strong_model,
    )
