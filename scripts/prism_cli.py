#!/usr/bin/env python3
"""PRISM CLI — Consume the live web from your terminal with zero browser tabs."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient
from app.config import get_settings
from app.prism.engine import (
    PrismEngine,
    render_capsule_csv,
    render_capsule_markdown,
)
from app.prism.schemas import AgentMode, PrismRequest
from app.prism.storage import PrismStore


async def _main() -> int:
    parser = argparse.ArgumentParser(
        description="PRISM CLI: Query the live web via Keenable and emit pure Brief, CSV, JSON, or Audio Script."
    )
    parser.add_argument("intent", help="What you want to know, compare, track, or compile.")
    parser.add_argument(
        "--mode",
        choices=[m.value for m in AgentMode],
        default=AgentMode.MORPH.value,
        help="Post-browser agent mode (default: morph).",
    )
    parser.add_argument(
        "--format",
        choices=["markdown", "csv", "json", "audio"],
        default="markdown",
        help="Output consumption modality (default: markdown).",
    )
    parser.add_argument(
        "--columns",
        default="",
        help="Comma-separated columns for Schema mode (e.g. 'Provider,GPU,Price').",
    )
    parser.add_argument("--no-fetch", action="store_true", help="Use Keenable Search snippets only (fastest).")
    args = parser.parse_args()

    settings = get_settings()
    keenable = KeenableClient(settings)
    llm = LLMClient(settings)
    store = PrismStore(":memory:")
    engine = PrismEngine(settings=settings, keenable=keenable, llm=llm, store=store)

    try:
        cols = [c.strip() for c in args.columns.split(",") if c.strip()]
        capsule = await engine.run(
            PrismRequest(
                intent=args.intent,
                agent_mode=AgentMode(args.mode),
                custom_columns=cols,
                deep_fetch=not args.no_fetch,
            )
        )
        if args.format == "csv":
            print(render_capsule_csv(capsule))
        elif args.format == "json":
            print(json.dumps(capsule.model_dump(mode="json"), indent=2))
        elif args.format == "audio":
            audio = capsule.surfaces.audio
            print(f"=== {audio.title} ({audio.total_duration_sec}s) ===\n")
            for ch in audio.chapters:
                print(f"[{ch.index}. {ch.title}]\n{ch.script}\n")
        else:
            print(render_capsule_markdown(capsule))
        return 0
    finally:
        await keenable.aclose()
        await llm.aclose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
