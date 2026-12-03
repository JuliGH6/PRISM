"""FastAPI routes for PRISM — Post-Browser Web Agent Platform."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from app.api.deps import get_prism_engine, get_prism_store
from app.prism.blueprints import AGENT_BLUEPRINTS
from app.prism.engine import PrismEngine, render_capsule_csv, render_capsule_markdown
from app.prism.schemas import (
    AgentBlueprint,
    CapsuleListItem,
    CreateFeedRequest,
    DataCapsule,
    DrillDownRequest,
    LivingFeed,
    PrismRequest,
    RefractRequest,
)
from app.prism.storage import PrismStore

router = APIRouter(prefix="/api/v1/prism", tags=["prism"])


def _format_sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


@router.get("/blueprints", response_model=list[AgentBlueprint])
async def list_agent_blueprints() -> list[AgentBlueprint]:
    """Return curated Post-Browser Agent archetypes and starter prompts."""
    return AGENT_BLUEPRINTS


@router.post("/run", response_model=DataCapsule)
async def run_prism(
    req: PrismRequest,
    engine: PrismEngine = Depends(get_prism_engine),
) -> DataCapsule:
    """Synchronously run a Post-Browser Agent and return a multi-surface Data Capsule."""
    try:
        return await engine.run(req)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/stream")
async def stream_prism(
    req: PrismRequest,
    engine: PrismEngine = Depends(get_prism_engine),
) -> StreamingResponse:
    """Stream live SSE events as Keenable acquires raw web data and compiles the surface."""

    async def event_generator() -> AsyncIterator[str]:
        try:
            async for event_name, payload in engine.stream(req):
                yield _format_sse(event_name, payload)
        except Exception as exc:
            yield _format_sse("error", {"code": "stream_failed", "message": str(exc)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/capsules", response_model=list[CapsuleListItem])
async def list_capsules(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    store: PrismStore = Depends(get_prism_store),
) -> list[CapsuleListItem]:
    return await store.list_capsules(limit=limit, offset=offset)


@router.get("/capsules/{capsule_id}", response_model=DataCapsule)
async def get_capsule(
    capsule_id: str,
    store: PrismStore = Depends(get_prism_store),
) -> DataCapsule:
    capsule = await store.get_capsule(capsule_id)
    if capsule is None:
        raise HTTPException(status_code=404, detail=f"Capsule '{capsule_id}' not found.")
    return capsule


@router.delete("/capsules/{capsule_id}")
async def delete_capsule(
    capsule_id: str,
    store: PrismStore = Depends(get_prism_store),
) -> dict[str, bool]:
    deleted = await store.delete_capsule(capsule_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Capsule '{capsule_id}' not found.")
    return {"deleted": True}


@router.post("/capsules/{capsule_id}/refract", response_model=DataCapsule)
async def refract_capsule(
    capsule_id: str,
    req: RefractRequest,
    engine: PrismEngine = Depends(get_prism_engine),
) -> DataCapsule:
    """Refract a cached Data Capsule into a different consumption modality without re-browsing."""
    updated = await engine.refract(capsule_id, req)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Capsule '{capsule_id}' not found.")
    return updated


@router.post("/capsules/{capsule_id}/drill", response_model=DataCapsule)
async def drill_capsule(
    capsule_id: str,
    req: DrillDownRequest,
    engine: PrismEngine = Depends(get_prism_engine),
) -> DataCapsule:
    """Ask a follow-up question or pull additional live Keenable data into a Data Capsule."""
    updated = await engine.drill_down(capsule_id, req)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Capsule '{capsule_id}' not found.")
    return updated


@router.get("/capsules/{capsule_id}/data.json")
async def export_capsule_json(
    capsule_id: str,
    store: PrismStore = Depends(get_prism_store),
) -> JSONResponse:
    """Live machine-readable JSON dataset endpoint (Web-as-an-API)."""
    capsule = await store.get_capsule(capsule_id)
    if capsule is None:
        raise HTTPException(status_code=404, detail=f"Capsule '{capsule_id}' not found.")
    ds = capsule.surfaces.dataset
    return JSONResponse(
        content={
            "capsule_id": capsule.capsule_id,
            "intent": capsule.intent,
            "updated_at": capsule.updated_at.isoformat(),
            "title": ds.title,
            "columns": ds.columns,
            "row_count": len(ds.rows),
            "rows": ds.rows,
            "sources": [
                {"id": s.source_id, "title": s.title, "url": s.url, "domain": s.domain}
                for s in capsule.sources
            ],
        }
    )


@router.get("/capsules/{capsule_id}/data.csv")
async def export_capsule_csv(
    capsule_id: str,
    store: PrismStore = Depends(get_prism_store),
) -> PlainTextResponse:
    """Download the compiled structured dataset as RFC 4180 CSV."""
    capsule = await store.get_capsule(capsule_id)
    if capsule is None:
        raise HTTPException(status_code=404, detail=f"Capsule '{capsule_id}' not found.")
    return PlainTextResponse(
        content=render_capsule_csv(capsule),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{capsule.capsule_id}.csv"'},
    )


@router.get("/capsules/{capsule_id}/brief.md")
async def export_capsule_markdown(
    capsule_id: str,
    store: PrismStore = Depends(get_prism_store),
) -> PlainTextResponse:
    """Download the capsule as clean Markdown."""
    capsule = await store.get_capsule(capsule_id)
    if capsule is None:
        raise HTTPException(status_code=404, detail=f"Capsule '{capsule_id}' not found.")
    return PlainTextResponse(
        content=render_capsule_markdown(capsule),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{capsule.capsule_id}.md"'},
    )


# ------------------------------------------------------------------
# Living Pulse Feeds (Zero-Noise Topic Subscriptions with Delta)
# ------------------------------------------------------------------


@router.post("/feeds", response_model=LivingFeed)
async def create_feed(
    req: CreateFeedRequest,
    store: PrismStore = Depends(get_prism_store),
) -> LivingFeed:
    feed = LivingFeed(
        feed_id=f"feed_{uuid.uuid4().hex[:10]}",
        name=req.name.strip(),
        intent=req.intent.strip(),
        agent_mode=req.agent_mode,
        time_range=req.time_range,
        created_at=datetime.now(UTC),
    )
    await store.save_feed(feed)
    return feed


@router.get("/feeds", response_model=list[LivingFeed])
async def list_feeds(
    store: PrismStore = Depends(get_prism_store),
) -> list[LivingFeed]:
    return await store.list_feeds()


@router.post("/feeds/{feed_id}/refresh")
async def refresh_feed(
    feed_id: str,
    engine: PrismEngine = Depends(get_prism_engine),
) -> dict:
    res = await engine.refresh_feed(feed_id)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Feed '{feed_id}' not found.")
    feed, capsule = res
    return {
        "feed": feed.model_dump(mode="json"),
        "capsule": capsule.model_dump(mode="json"),
    }


@router.delete("/feeds/{feed_id}")
async def delete_feed(
    feed_id: str,
    store: PrismStore = Depends(get_prism_store),
) -> dict[str, bool]:
    deleted = await store.delete_feed(feed_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Feed '{feed_id}' not found.")
    return {"deleted": True}
