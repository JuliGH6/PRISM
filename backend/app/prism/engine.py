"""Core async orchestration engine for PRISM — Post-Browser Web Agent Platform."""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

from app.clients.keenable import KeenableClient, KeenableError, SearchResult, normalize_domain
from app.clients.llm import LLMClient
from app.config import Settings
from app.prism.schemas import (
    DataCapsule,
    DrillDownRequest,
    FeedDelta,
    FollowUpNote,
    LivingFeed,
    PrismRequest,
    RefractRequest,
    SourceDatum,
    SurfaceType,
    TelemetryStats,
)
from app.prism.storage import PrismStore
from app.prism.synthesizer import PrismSynthesizer

logger = logging.getLogger(__name__)


def _published_after_for_range(time_range: str) -> str | None:
    now = datetime.now(UTC)
    if time_range == "week":
        return (now - timedelta(days=7)).strftime("%Y-%m-%d")
    if time_range == "month":
        return (now - timedelta(days=35)).strftime("%Y-%m-%d")
    if time_range == "year":
        return (now - timedelta(days=365)).strftime("%Y-%m-%d")
    return None


class PrismEngine:
    """Acquires raw live web data via Keenable and compiles ephemeral consumption surfaces."""

    def __init__(
        self,
        *,
        settings: Settings,
        keenable: KeenableClient,
        llm: LLMClient,
        store: PrismStore,
    ) -> None:
        self._settings = settings
        self._keenable = keenable
        self._llm = llm
        self._store = store
        self._synthesizer = PrismSynthesizer(llm)

    async def run(self, req: PrismRequest) -> DataCapsule:
        """Execute full post-browser acquisition and synthesis, returning the DataCapsule."""
        capsule: DataCapsule | None = None
        async for event_name, payload in self.stream(req):
            if event_name == "capsule_ready":
                capsule = DataCapsule.model_validate(payload)
            elif event_name == "error":
                raise RuntimeError(payload.get("message", "PRISM synthesis failed"))
        if capsule is None:
            raise RuntimeError("PRISM stream completed without producing a DataCapsule.")
        return capsule

    async def stream(self, req: PrismRequest) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Yield structured (event_name, payload) pairs for live SSE streaming."""
        t0 = time.perf_counter()
        capsule_id = f"cap_{uuid.uuid4().hex[:12]}"
        provider, model = self._llm.resolve_model(tier="strong", override=req.llm_provider)

        yield (
            "started",
            {
                "capsule_id": capsule_id,
                "intent": req.intent,
                "agent_mode": req.agent_mode.value,
                "llm_provider": provider,
                "llm_model": model,
                "keenable_mode": self._settings.keenable_mode,
            },
        )

        # Stage 1: Query Planning
        plan = await self._synthesizer.plan(
            intent=req.intent,
            agent_mode=req.agent_mode,
            custom_columns=req.custom_columns,
            time_range=req.time_range,
            provider_override=req.llm_provider,
        )
        planned_queries: list[dict[str, Any]] = plan["queries"]
        recommended_surface = req.preferred_surface or SurfaceType(plan["recommended_surface"])
        desired_columns: list[str] = plan.get("desired_columns") or req.custom_columns

        yield (
            "plan_ready",
            {
                "capsule_id": capsule_id,
                "recommended_surface": recommended_surface.value,
                "queries": [q["query"] for q in planned_queries],
                "desired_columns": desired_columns,
            },
        )

        # Stage 2: Parallel Keenable Search (no browser, pure data)
        t_search = time.perf_counter()
        published_after = _published_after_for_range(req.time_range)
        per_query_limit = max(3, min(6, (req.max_sources // max(len(planned_queries), 1)) + 2))

        async def _run_one_search(q_spec: dict[str, Any]) -> tuple[dict[str, Any], list[SearchResult]]:
            try:
                hits = await self._keenable.search(
                    q_spec["query"],
                    mode="realtime",
                    published_after=published_after,
                    max_results=per_query_limit,
                    snippet_max_length=2200,
                    session_id=capsule_id,
                )
                return q_spec, hits
            except KeenableError as exc:
                logger.warning("Keenable search failed for '%s': %s", q_spec["query"], exc)
                return q_spec, []

        search_batches = await asyncio.gather(*(_run_one_search(q) for q in planned_queries))
        search_ms = int((time.perf_counter() - t_search) * 1000)

        # Deduplicate sources across queries while tagging independent/community sources
        sources: list[SourceDatum] = []
        seen_urls: set[str] = set()
        for q_spec, hits in search_batches:
            for hit in hits:
                url = hit.url.strip()
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                domain = normalize_domain(url) or "web"
                is_ind = bool(q_spec.get("independent_only")) or any(
                    d in domain for d in ("reddit.com", "news.ycombinator.com", "trustpilot", "rtings", "notebookcheck")
                )
                sources.append(
                    SourceDatum(
                        source_id=f"S{len(sources) + 1}",
                        title=hit.title or domain,
                        url=url,
                        domain=domain,
                        published_at=hit.published_at,
                        acquired_at=hit.acquired_at,
                        snippet=hit.snippet,
                        is_independent=is_ind,
                        query_used=q_spec["query"],
                    )
                )
                if len(sources) >= req.max_sources:
                    break
            if len(sources) >= req.max_sources:
                break

        yield (
            "sources_acquired",
            {
                "capsule_id": capsule_id,
                "count": len(sources),
                "search_ms": search_ms,
                "sources": [
                    {
                        "source_id": s.source_id,
                        "title": s.title,
                        "domain": s.domain,
                        "url": s.url,
                        "is_independent": s.is_independent,
                    }
                    for s in sources
                ],
            },
        )

        # Stage 3: Selective Batched Keenable Fetch for top sources (pure stripped Markdown, zero HTML)
        fetch_ms = 0
        fetches_count = 0
        if req.deep_fetch and sources:
            t_fetch = time.perf_counter()
            # Pick up to 3 diverse-domain URLs with shortest snippets or highest value
            fetch_candidates: list[SourceDatum] = []
            seen_domains: set[str] = set()
            for s in sources:
                if s.domain not in seen_domains and len(fetch_candidates) < 3:
                    fetch_candidates.append(s)
                    seen_domains.add(s.domain)

            if fetch_candidates:
                try:
                    fetched_pages = await self._keenable.fetch(
                        [s.url for s in fetch_candidates],
                        max_chars=6500,
                        session_id=capsule_id,
                    )
                    by_url = {p.url: p for p in fetched_pages if p.ok}
                    for s in fetch_candidates:
                        page = by_url.get(s.url)
                        if page:
                            s.fetched_excerpt = page.content[:4500]
                            s.chars_fetched = page.total_chars or len(page.content)
                            if not s.published_at and page.published_at:
                                s.published_at = page.published_at
                            fetches_count += 1
                except KeenableError as exc:
                    logger.warning("Batched Keenable fetch skipped (%s); proceeding with snippets.", exc)
            fetch_ms = int((time.perf_counter() - t_fetch) * 1000)

            yield (
                "deep_fetched",
                {
                    "capsule_id": capsule_id,
                    "fetched_count": fetches_count,
                    "fetch_ms": fetch_ms,
                },
            )

        # Stage 4: Synthesize complete multi-surface Data Capsule
        t_synth = time.perf_counter()
        synthesized = await self._synthesizer.synthesize_capsule(
            intent=req.intent,
            agent_mode=req.agent_mode,
            sources=sources,
            desired_columns=desired_columns,
            provider_override=req.llm_provider,
        )
        synth_ms = int((time.perf_counter() - t_synth) * 1000)
        total_ms = int((time.perf_counter() - t0) * 1000)

        # Compute concrete "zero-browser" efficiency telemetry
        # Average modern web page transfers ~2.4MB (HTML+JS+CSS+trackers); conservative HTML+asset estimate ~420 KB/page
        signal_bytes = sum(len(s.snippet.encode("utf-8")) + len(s.fetched_excerpt.encode("utf-8")) for s in sources)
        telemetry = TelemetryStats(
            keenable_queries=len(planned_queries),
            keenable_fetches=fetches_count,
            total_latency_ms=total_ms,
            search_latency_ms=search_ms,
            fetch_latency_ms=fetch_ms,
            synthesis_latency_ms=synth_ms,
            sources_synthesized=len(sources),
            webpages_avoided=max(len(sources), 1),
            estimated_html_kb_skipped=max(len(sources), 1) * 420,
            pure_signal_kb=round(max(signal_bytes, 1024) / 1024.0, 1),
            llm_provider=provider,
            llm_model=model,
            keenable_mode=self._settings.keenable_mode,
        )

        now = datetime.now(UTC)
        capsule = DataCapsule(
            capsule_id=capsule_id,
            created_at=now,
            updated_at=now,
            intent=req.intent,
            agent_mode=req.agent_mode,
            recommended_surface=recommended_surface,
            active_surface=recommended_surface,
            title=synthesized["title"],
            subtitle=synthesized["subtitle"],
            tldr=synthesized["tldr"],
            queries_executed=[q["query"] for q in planned_queries],
            key_metrics=synthesized["key_metrics"],
            sources=sources,
            surfaces=synthesized["surfaces"],
            telemetry=telemetry,
        )

        await self._store.save_capsule(capsule)
        yield ("capsule_ready", capsule.model_dump(mode="json"))

    async def refract(self, capsule_id: str, req: RefractRequest) -> DataCapsule | None:
        """Refract an existing Data Capsule into another modality without re-browsing."""
        capsule = await self._store.get_capsule(capsule_id)
        if capsule is None:
            return None

        updated_surfaces = await self._synthesizer.refract_surface(
            capsule=capsule,
            target_surface=req.target_surface,
            instructions=req.instructions,
            provider_override=req.llm_provider,
        )
        capsule.surfaces = updated_surfaces
        capsule.active_surface = req.target_surface
        capsule.updated_at = datetime.now(UTC)
        await self._store.save_capsule(capsule)
        return capsule

    async def drill_down(self, capsule_id: str, req: DrillDownRequest) -> DataCapsule | None:
        """Run a targeted follow-up against Keenable and mutate the Data Capsule in place."""
        capsule = await self._store.get_capsule(capsule_id)
        if capsule is None:
            return None

        new_sources: list[SourceDatum] = []
        if req.fetch_more_data:
            existing_urls = {s.url for s in capsule.sources}
            query = f"{capsule.title} {req.question}"[:220]
            try:
                hits = await self._keenable.search(
                    query,
                    mode="realtime",
                    max_results=4,
                    snippet_max_length=2000,
                    session_id=capsule.capsule_id,
                )
                capsule.telemetry.keenable_queries += 1
                for hit in hits:
                    if not hit.url or hit.url in existing_urls:
                        continue
                    existing_urls.add(hit.url)
                    next_num = len(capsule.sources) + len(new_sources) + 1
                    new_sources.append(
                        SourceDatum(
                            source_id=f"S{next_num}",
                            title=hit.title or (normalize_domain(hit.url) or "web"),
                            url=hit.url,
                            domain=normalize_domain(hit.url) or "web",
                            published_at=hit.published_at,
                            acquired_at=hit.acquired_at,
                            snippet=hit.snippet,
                            query_used=query,
                        )
                    )
                    if len(new_sources) >= 3:
                        break
            except KeenableError as exc:
                logger.warning("Drill-down Keenable search failed: %s", exc)

        result = await self._synthesizer.synthesize_drill_down(
            capsule=capsule,
            question=req.question,
            new_sources=new_sources,
            provider_override=req.llm_provider,
        )

        if new_sources:
            capsule.sources.extend(new_sources)
            capsule.telemetry.sources_synthesized = len(capsule.sources)
            capsule.telemetry.webpages_avoided = len(capsule.sources)
            capsule.telemetry.estimated_html_kb_skipped = len(capsule.sources) * 420
            capsule.queries_executed.append(f"follow-up: {req.question}")

        if result.get("new_metrics"):
            capsule.key_metrics = [*capsule.key_metrics[:4], *result["new_metrics"]][:6]

        capsule.follow_ups.append(
            FollowUpNote(
                question=req.question,
                answer=result["answer"],
                added_source_ids=[s.source_id for s in new_sources],
                key_findings=result.get("key_findings", []),
            )
        )
        capsule.updated_at = datetime.now(UTC)
        await self._store.save_capsule(capsule)
        return capsule

    async def refresh_feed(self, feed_id: str) -> tuple[LivingFeed, DataCapsule] | None:
        """Re-query Keenable for a Living Pulse Feed and compute a real delta vs previous snapshot."""
        feed = await self._store.get_feed(feed_id)
        if feed is None:
            return None

        prev_capsule = (
            await self._store.get_capsule(feed.latest_capsule_id)
            if feed.latest_capsule_id
            else None
        )
        latest = await self.run(
            PrismRequest(
                intent=feed.intent,
                agent_mode=feed.agent_mode,
                time_range=feed.time_range,
                max_sources=6,
                deep_fetch=True,
            )
        )

        prev_urls = {s.url for s in prev_capsule.sources} if prev_capsule else set()
        new_sources = [s for s in latest.sources if s.url not in prev_urls]
        if prev_capsule is None:
            highlights = [f"Initial baseline captured ({len(latest.sources)} live sources)."]
            summary = f"Baseline established: {latest.tldr}"
        elif new_sources:
            highlights = [f"New source: {s.title} ({s.domain})" for s in new_sources[:4]]
            summary = (
                f"Detected {len(new_sources)} new live source(s) since last check. {latest.tldr}"
            )
        else:
            highlights = ["No new URLs appeared since the previous snapshot — zero noise to read."]
            summary = "Topic is steady; no fresh URLs since your previous Living Feed check."

        now = datetime.now(UTC)
        feed.last_checked_at = now
        feed.latest_capsule_id = latest.capsule_id
        feed.last_delta = FeedDelta(
            checked_at=now,
            previous_capsule_id=prev_capsule.capsule_id if prev_capsule else None,
            latest_capsule_id=latest.capsule_id,
            new_sources_count=len(new_sources),
            new_highlights=highlights,
            summary=summary,
        )
        await self._store.save_feed(feed)
        return feed, latest


# ------------------------------------------------------------------
# Clean Export Renderers (CSV / Markdown)
# ------------------------------------------------------------------


def render_capsule_csv(capsule: DataCapsule) -> str:
    """Serialize a Data Capsule's structured Dataset surface into RFC 4180 CSV."""
    ds = capsule.surfaces.dataset
    buf = io.StringIO()
    cols = ds.columns or (list(ds.rows[0].keys()) if ds.rows else ["Title", "Source"])
    writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for row in ds.rows:
        writer.writerow({k: row.get(k, "") for k in cols})
    return buf.getvalue()


def render_capsule_markdown(capsule: DataCapsule) -> str:
    """Render a Data Capsule into a clean, publication-grade Markdown briefing."""
    lines: list[str] = [
        f"# {capsule.title}",
        "",
        f"*{capsule.subtitle}*",
        "",
        f"> **TL;DR:** {capsule.tldr}",
        "",
        (
            f"**Agent:** `{capsule.agent_mode.value}` | **Sources Synthesized:** {len(capsule.sources)} | "
            f"**Webpages Avoided:** {capsule.telemetry.webpages_avoided} | "
            f"**Latency:** {capsule.telemetry.total_latency_ms} ms"
        ),
        "",
    ]

    if capsule.key_metrics:
        lines.append("## Key Numbers")
        lines.append("")
        for m in capsule.key_metrics:
            cites = f" [{', '.join(m.source_ids)}]" if m.source_ids else ""
            lines.append(f"- **{m.label}:** `{m.value}` — {m.detail}{cites}")
        lines.append("")

    for sec in capsule.surfaces.brief.sections:
        lines.append(f"## {sec.heading}")
        lines.append("")
        lines.append(sec.summary)
        lines.append("")
        for b in sec.bullets:
            lines.append(f"- {b}")
        lines.append("")

    ds = capsule.surfaces.dataset
    if ds.columns and ds.rows:
        lines.append("## Structured Dataset")
        lines.append("")
        lines.append("| " + " | ".join(ds.columns) + " |")
        lines.append("| " + " | ".join("---" for _ in ds.columns) + " |")
        for row in ds.rows:
            vals = [str(row.get(c, "—")).replace("|", "\\|") for c in ds.columns]
            lines.append("| " + " | ".join(vals) + " |")
        lines.append("")

    if capsule.sources:
        lines.append("## Provenance Sources (Acquired via Keenable)")
        lines.append("")
        for s in capsule.sources:
            pub = f" ({s.published_at[:10]})" if s.published_at else ""
            lines.append(f"- **[{s.source_id}]** [{s.title}]({s.url}) — `{s.domain}`{pub}")
        lines.append("")

    return "\n".join(lines)
