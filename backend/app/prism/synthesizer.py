"""Dual-engine PRISM synthesizer (Anthropic/Verda LLM + smart Markdown/fact heuristic parser)."""

from __future__ import annotations

import logging
import re
from typing import Any

from app.clients.llm import LLMClient, LLMError
from app.prism.prompts import (
    DRILL_SYSTEM_PROMPT,
    PLANNER_SYSTEM_PROMPT,
    SYNTHESIS_SYSTEM_PROMPT,
    build_planner_user_prompt,
    build_refract_system_prompt,
)
from app.prism.schemas import (
    ActionItem,
    AgentMode,
    AudioChapter,
    AudioSurface,
    BriefSection,
    BriefSurface,
    DataCapsule,
    DatasetSurface,
    DeckCard,
    DeckSurface,
    MatrixCriterion,
    MatrixRow,
    MatrixSurface,
    MetricHighlight,
    SourceDatum,
    SurfaceBundle,
    SurfaceType,
    TimelineNode,
    TimelineSurface,
)

logger = logging.getLogger(__name__)

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
_RAW_URL_RE = re.compile(r"https?://\S+")
_PRICE_RE = re.compile(
    r"(?:USD|EUR|GBP|\$|€|£)\s?\d[\d,]*(?:\.\d{1,2})?(?:\s?(?:/hr|/hour|/mo|/month|/yr|/year|M|B|K))?",
    flags=re.IGNORECASE,
)
_METRIC_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s?(?:%|GB/s|GB|TB|MB|ms|sec|hours|hrs|watts|W|TOPS|M|B|K|x)\b",
    flags=re.IGNORECASE,
)
_DATE_IN_TEXT_RE = re.compile(
    r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+20\d{2}|20\d{2}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+20\d{2})\b",
    flags=re.IGNORECASE,
)


def strip_markdown_clean(text: str) -> str:
    """Convert Markdown snippets into crisp plain text suitable for display or speech."""
    out = _MD_LINK_RE.sub(r"\1", text)
    out = _RAW_URL_RE.sub("", out)
    out = re.sub(r"[`*_#>]+", " ", out)
    out = re.sub(r"\|", " ", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def _truncate(text: str, limit: int) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"


def _extract_sentences(text: str, max_sentences: int = 4) -> list[str]:
    """Pull clean, informative sentences from snippet/excerpt text."""
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("|") and not line.strip().startswith("---")
    ]
    joined = strip_markdown_clean(" ".join(lines))
    raw_sents = re.split(r"(?<=[.!?])\s+", joined)
    results: list[str] = []
    seen: set[str] = set()
    for s in raw_sents:
        s = s.strip(" -•·")
        if len(s) < 28 or len(s) > 300:
            continue
        lower = s.lower()
        if any(
            skip in lower
            for skip in (
                "cookie",
                "sign up",
                "subscribe",
                "all rights reserved",
                "privacy policy",
                "opens provider site",
                "click here",
            )
        ):
            continue
        key = lower[:60]
        if key in seen:
            continue
        seen.add(key)
        results.append(s)
        if len(results) >= max_sentences:
            break
    return results


def _parse_markdown_tables(sources: list[SourceDatum]) -> tuple[list[str], list[tuple[dict[str, str], str]]]:
    """Extract real Markdown tables returned by Keenable Search/Fetch."""
    best_headers: list[str] = []
    best_rows: list[tuple[dict[str, str], str]] = []

    for src in sources:
        blob = "\n".join(part for part in [src.snippet, src.fetched_excerpt] if part)
        lines = [ln.strip() for ln in blob.splitlines()]
        idx = 0
        while idx < len(lines):
            line = lines[idx]
            if line.count("|") >= 2:
                block: list[str] = []
                while idx < len(lines) and lines[idx].count("|") >= 2:
                    block.append(lines[idx])
                    idx += 1
                parsed_headers, parsed_rows = _parse_single_md_table(block)
                if len(parsed_rows) > len(best_rows) and len(parsed_headers) >= 2:
                    best_headers = parsed_headers
                    best_rows = [(r, src.source_id) for r in parsed_rows]
            else:
                idx += 1

    return best_headers, best_rows


def _split_md_row(line: str) -> list[str]:
    stripped = line.strip().removeprefix("|").removesuffix("|")
    return [strip_markdown_clean(c) for c in stripped.split("|")]


def _is_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r"[:\-\s]*", c) for c in cells)


def _parse_single_md_table(block: list[str]) -> tuple[list[str], list[dict[str, str]]]:
    if len(block) < 2:
        return [], []
    rows_raw = [_split_md_row(line) for line in block]
    rows_raw = [r for r in rows_raw if any(cell for cell in r)]
    if len(rows_raw) < 2:
        return [], []

    # Check if row 1 is a markdown separator |---|---|
    if len(rows_raw) >= 3 and _is_separator_row(rows_raw[1]):
        headers = [h or ("Entity" if i == 0 else f"Attribute {i + 1}") for i, h in enumerate(rows_raw[0])]
        data_rows = rows_raw[2:]
    else:
        # Some Keenable snippets omit the header row and start directly with pipe-delimited rows
        width = max(len(r) for r in rows_raw)
        if width < 3:
            return [], []
        first = rows_raw[0]
        # Heuristic: if first row contains prices or numbers, synthesize clean column names
        if any(_PRICE_RE.search(c) for c in first):
            headers = _infer_table_headers(rows_raw)
            data_rows = rows_raw
        else:
            headers = [h or ("Entity" if i == 0 else f"Field {i + 1}") for i, h in enumerate(first)]
            data_rows = rows_raw[1:]

    # Filter out CTA-only columns like "Rent ... ↗"
    keep_indices: list[int] = []
    for col_idx, h in enumerate(headers):
        col_vals = [r[col_idx] for r in data_rows if col_idx < len(r)]
        if col_vals and all("opens provider site" in v.lower() or v in {"—", "-", ""} for v in col_vals):
            continue
        if len(keep_indices) < 6:
            keep_indices.append(col_idx)

    if len(keep_indices) < 2:
        return [], []

    clean_headers = [headers[i] for i in keep_indices]
    out_rows: list[dict[str, str]] = []
    seen_first: set[str] = set()
    for r in data_rows:
        if _is_separator_row(r):
            continue
        record: dict[str, str] = {}
        for pos, col_idx in enumerate(keep_indices):
            val = r[col_idx] if col_idx < len(r) else "—"
            val = re.sub(r"\s*\(opens provider site\)\s*↗?", "", val, flags=re.IGNORECASE).strip()
            # Separate concatenated HTML span tags like "NovitaGPU cloud" or "FlexAINeocloud"
            val = re.sub(r"([a-z])([A-Z][a-zA-Z]{2,})", r"\1 · \2", val)
            val = re.sub(r"(AI|GPU|CPU|API|ML)([A-Z][a-z]{2,})", r"\1 · \2", val)
            record[clean_headers[pos]] = _truncate(val or "—", 90)
        first_val = record[clean_headers[0]]
        if not first_val or first_val == "—":
            continue
        dedupe_key = "|".join(record.values()).lower()
        if dedupe_key in seen_first:
            continue
        seen_first.add(dedupe_key)
        out_rows.append(record)
        if len(out_rows) >= 10:
            break

    return clean_headers, out_rows


def _infer_table_headers(rows: list[list[str]]) -> list[str]:
    width = max(len(r) for r in rows)
    headers: list[str] = []
    for idx in range(width):
        samples = [r[idx] for r in rows[:5] if idx < len(r)]
        joined = " ".join(samples)
        if idx == 0:
            headers.append("Item / Spec")
        elif any(_PRICE_RE.search(s) for s in samples):
            headers.append("Price / Rate" if "Price / Rate" not in headers else f"Rate {idx}")
        elif re.search(r"\b(?:GB/s|TB/s)\b", joined, re.IGNORECASE):
            headers.append("Bandwidth")
        elif re.search(r"\b(?:GB|TB)\b", joined, re.IGNORECASE):
            headers.append("Memory / Capacity")
        elif any(w in joined.lower() for w in ("on-demand", "spot", "cloud", "aws", "gcp", "azure", "ovh")):
            headers.append("Provider / Tier")
        else:
            headers.append(f"Attribute {idx}")
    return headers


def infer_recommended_surface(intent: str, agent_mode: AgentMode) -> SurfaceType:
    """Heuristically choose the ideal ephemeral surface for an intent + agent mode."""
    if agent_mode == AgentMode.CONCIERGE:
        return SurfaceType.MATRIX
    if agent_mode == AgentMode.SCHEMA:
        return SurfaceType.DATASET
    lower = intent.lower()
    if any(k in lower for k in ("podcast", "audio", "listen", "spoken", "commute", "voice brief")):
        return SurfaceType.AUDIO
    if any(k in lower for k in ("timeline", "history", "evolution", "changed over", "changelog", "roadmap")):
        return SurfaceType.TIMELINE
    if any(k in lower for k in ("dataset", "csv", "json", "table of", "structured list", "api of", "schema")):
        return SurfaceType.DATASET
    if any(
        k in lower
        for k in ("compare", "vs", "versus", "best ", "pricing", "price", "under $", "under €", "which ")
    ):
        return SurfaceType.MATRIX
    if any(k in lower for k in ("learn", "study", "flashcard", "explain", "how does", "itinerary", "plan a")):
        return SurfaceType.DECK
    if agent_mode == AgentMode.PULSE:
        return SurfaceType.BRIEF
    return SurfaceType.BRIEF


def plan_queries_heuristic(
    *,
    intent: str,
    agent_mode: AgentMode,
    custom_columns: list[str],
    time_range: str,
) -> dict[str, Any]:
    """Build 2-3 high-signal Keenable queries without requiring an LLM key."""
    base = intent.strip().rstrip("?.!")
    time_hint = ""
    if time_range == "week":
        time_hint = " latest this week"
    elif time_range == "month":
        time_hint = " latest recent updates"

    queries: list[dict[str, Any]] = []
    if agent_mode == AgentMode.CONCIERGE:
        queries.append(
            {
                "query": f"{base} specs pricing comparison",
                "purpose": "comparison",
                "independent_only": False,
            }
        )
        queries.append(
            {
                "query": f"{base} reddit real world review pros cons",
                "purpose": "independent_reviews",
                "independent_only": True,
            }
        )
    elif agent_mode == AgentMode.PULSE:
        queries.append(
            {
                "query": f"{base}{time_hint} latest changes announcements",
                "purpose": "timeline",
                "independent_only": False,
            }
        )
        queries.append(
            {
                "query": f"{base} analysis impact key numbers",
                "purpose": "official_data",
                "independent_only": True,
            }
        )
    elif agent_mode == AgentMode.SCHEMA:
        col_hint = " ".join(custom_columns[:4]) if custom_columns else "pricing specs table"
        queries.append(
            {
                "query": f"{base} {col_hint}",
                "purpose": "structured_table",
                "independent_only": False,
            }
        )
        queries.append(
            {
                "query": f"{base} comparison table list",
                "purpose": "comparison",
                "independent_only": False,
            }
        )
    else:  # MORPH
        queries.append(
            {
                "query": f"{base}{time_hint}",
                "purpose": "official_data",
                "independent_only": False,
            }
        )
        queries.append(
            {
                "query": f"{base} comparison benchmarks key data",
                "purpose": "comparison",
                "independent_only": True,
            }
        )

    return {
        "recommended_surface": infer_recommended_surface(intent, agent_mode).value,
        "queries": queries,
        "desired_columns": custom_columns or ["Entity", "Key Metric", "Summary", "Source"],
    }


class PrismSynthesizer:
    """Orchestrates query planning and multi-surface synthesis with LLM + deterministic fallback."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    async def plan(
        self,
        *,
        intent: str,
        agent_mode: AgentMode,
        custom_columns: list[str],
        time_range: str,
        provider_override: str | None = None,
    ) -> dict[str, Any]:
        provider = self._llm.resolve_provider(provider_override)  # type: ignore[arg-type]
        if provider == "heuristic":
            return plan_queries_heuristic(
                intent=intent,
                agent_mode=agent_mode,
                custom_columns=custom_columns,
                time_range=time_range,
            )

        try:
            data = await self._llm.complete_json(
                system_prompt=PLANNER_SYSTEM_PROMPT,
                user_prompt=build_planner_user_prompt(
                    intent=intent,
                    agent_mode=agent_mode,
                    custom_columns=custom_columns,
                    time_range=time_range,
                ),
                tier="fast",
                max_tokens=700,
                provider_override=provider_override,  # type: ignore[arg-type]
            )
            raw_queries = data.get("queries")
            if isinstance(raw_queries, list) and raw_queries:
                cleaned_queries = [
                    {
                        "query": str(q.get("query", "")).strip(),
                        "purpose": str(q.get("purpose", "official_data")),
                        "independent_only": bool(q.get("independent_only", False)),
                    }
                    for q in raw_queries[:3]
                    if isinstance(q, dict) and str(q.get("query", "")).strip()
                ]
                if cleaned_queries:
                    rec = str(data.get("recommended_surface", "")).lower()
                    valid_surfaces = {s.value for s in SurfaceType}
                    if rec not in valid_surfaces:
                        rec = infer_recommended_surface(intent, agent_mode).value
                    return {
                        "recommended_surface": rec,
                        "queries": cleaned_queries,
                        "desired_columns": (
                            custom_columns
                            or [str(c) for c in data.get("desired_columns", []) if c][:6]
                            or ["Entity", "Key Metric", "Summary", "Source"]
                        ),
                    }
        except LLMError as exc:
            logger.warning("PRISM planner LLM failed, using heuristic planner: %s", exc)

        return plan_queries_heuristic(
            intent=intent,
            agent_mode=agent_mode,
            custom_columns=custom_columns,
            time_range=time_range,
        )

    async def synthesize_capsule(
        self,
        *,
        intent: str,
        agent_mode: AgentMode,
        sources: list[SourceDatum],
        desired_columns: list[str],
        provider_override: str | None = None,
    ) -> dict[str, Any]:
        """Build title, subtitle, tldr, key_metrics, and complete SurfaceBundle."""
        provider = self._llm.resolve_provider(provider_override)  # type: ignore[arg-type]
        if provider != "heuristic" and sources:
            try:
                user_prompt = self._build_synthesis_user_prompt(
                    intent=intent,
                    agent_mode=agent_mode,
                    sources=sources,
                    desired_columns=desired_columns,
                )
                raw = await self._llm.complete_json(
                    system_prompt=SYNTHESIS_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    tier="strong",
                    max_tokens=4096,
                    provider_override=provider_override,  # type: ignore[arg-type]
                )
                return self._normalize_llm_synthesis(
                    raw=raw,
                    intent=intent,
                    agent_mode=agent_mode,
                    sources=sources,
                    desired_columns=desired_columns,
                )
            except Exception as exc:
                logger.warning("PRISM synthesis LLM failed, using smart heuristic fallback: %s", exc)

        return self._synthesize_heuristic(
            intent=intent,
            agent_mode=agent_mode,
            sources=sources,
            desired_columns=desired_columns,
        )

    async def refract_surface(
        self,
        *,
        capsule: DataCapsule,
        target_surface: SurfaceType,
        instructions: str | None,
        provider_override: str | None = None,
    ) -> SurfaceBundle:
        """Refract an existing DataCapsule into a tailored target surface without re-browsing."""
        bundle = capsule.surfaces.model_copy(deep=True)
        if not instructions or not instructions.strip():
            return bundle

        provider = self._llm.resolve_provider(provider_override)  # type: ignore[arg-type]
        if provider == "heuristic":
            return self._apply_heuristic_refraction(bundle, capsule, target_surface, instructions.strip())

        try:
            source_context = self._format_sources_compact(capsule.sources, per_source_chars=1400)
            current_surface = getattr(bundle, target_surface.value).model_dump_json(indent=2)
            user_prompt = (
                f"Original intent: {capsule.intent}\n"
                f"Target surface: {target_surface.value}\n"
                f"User reshape instructions: {instructions.strip()}\n\n"
                f"Current {target_surface.value} JSON:\n{current_surface}\n\n"
                f"Grounded Keenable sources:\n{source_context}\n\n"
                f"Return ONLY the updated JSON object for `{target_surface.value}`."
            )
            raw = await self._llm.complete_json(
                system_prompt=build_refract_system_prompt(target_surface),
                user_prompt=user_prompt,
                tier="fast",
                max_tokens=2600,
                provider_override=provider_override,  # type: ignore[arg-type]
            )
            model_map: dict[SurfaceType, Any] = {
                SurfaceType.BRIEF: BriefSurface,
                SurfaceType.MATRIX: MatrixSurface,
                SurfaceType.TIMELINE: TimelineSurface,
                SurfaceType.AUDIO: AudioSurface,
                SurfaceType.DECK: DeckSurface,
                SurfaceType.DATASET: DatasetSurface,
            }
            updated = model_map[target_surface].model_validate(raw)
            setattr(bundle, target_surface.value, updated)
            return bundle
        except Exception as exc:
            logger.warning("LLM refraction failed (%s), applying heuristic reshape.", exc)
            return self._apply_heuristic_refraction(bundle, capsule, target_surface, instructions.strip())

    async def synthesize_drill_down(
        self,
        *,
        capsule: DataCapsule,
        question: str,
        new_sources: list[SourceDatum],
        provider_override: str | None = None,
    ) -> dict[str, Any]:
        """Answer a follow-up drill-down grounded in existing + newly fetched Keenable sources."""
        all_sources = [*capsule.sources, *new_sources]
        provider = self._llm.resolve_provider(provider_override)  # type: ignore[arg-type]
        if provider != "heuristic":
            try:
                src_text = self._format_sources_compact(all_sources, per_source_chars=1200)
                user_prompt = (
                    f"Capsule topic: {capsule.title}\n"
                    f"Original TL;DR: {capsule.tldr}\n"
                    f"Follow-up question: {question}\n\n"
                    f"Available Keenable sources:\n{src_text}"
                )
                raw = await self._llm.complete_json(
                    system_prompt=DRILL_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    tier="fast",
                    max_tokens=1500,
                    provider_override=provider_override,  # type: ignore[arg-type]
                )
                return {
                    "answer": str(raw.get("answer") or "").strip(),
                    "key_findings": [str(x) for x in raw.get("key_findings", []) if x][:5],
                    "new_metrics": [
                        MetricHighlight.model_validate(m)
                        for m in raw.get("new_metrics", [])
                        if isinstance(m, dict) and m.get("label") and m.get("value")
                    ][:3],
                }
            except Exception as exc:
                logger.warning("Drill-down LLM failed, falling back to heuristic: %s", exc)

        # Heuristic drill-down over combined sources
        keywords = {w.lower() for w in re.findall(r"[a-zA-Z0-9]{3,}", question)}
        scored_sents: list[tuple[int, str, str]] = []
        target_pool = new_sources or all_sources
        for src in target_pool:
            blob = f"{src.snippet}\n{src.fetched_excerpt}"
            for sent in _extract_sentences(blob, max_sentences=6):
                overlap = sum(1 for kw in keywords if kw in sent.lower())
                scored_sents.append((overlap, sent, src.source_id))
        scored_sents.sort(key=lambda item: item[0], reverse=True)

        top_findings: list[str] = []
        for _, sent, sid in scored_sents[:4]:
            top_findings.append(f"{sent} [{sid}]")

        if top_findings:
            answer = " ".join(top_findings[:2])
        else:
            answer = (
                f"Checked {len(target_pool)} live Keenable sources for '{question}'. "
                f"Primary signal aligns with {capsule.tldr}"
            )

        return {
            "answer": answer,
            "key_findings": top_findings or [f"Reviewed {len(target_pool)} live sources without opening webpages."],
            "new_metrics": [],
        }

    # ------------------------------------------------------------------
    # Internal formatting & normalization helpers
    # ------------------------------------------------------------------

    def _format_sources_compact(self, sources: list[SourceDatum], *, per_source_chars: int = 1800) -> str:
        blocks: list[str] = []
        for src in sources:
            body = src.fetched_excerpt or src.snippet
            meta = f"[{src.source_id}] {src.title} ({src.domain})"
            if src.published_at:
                meta += f" | published: {src.published_at}"
            if src.is_independent:
                meta += " | independent-source"
            blocks.append(f"{meta}\nURL: {src.url}\n{_truncate(body, per_source_chars)}")
        return "\n\n".join(blocks)

    def _build_synthesis_user_prompt(
        self,
        *,
        intent: str,
        agent_mode: AgentMode,
        sources: list[SourceDatum],
        desired_columns: list[str],
    ) -> str:
        formatted = self._format_sources_compact(sources, per_source_chars=2200)
        return (
            f"User intent: {intent}\n"
            f"Agent mode: {agent_mode.value}\n"
            f"Desired dataset/matrix columns (if relevant): {', '.join(desired_columns)}\n"
            f"Total Keenable sources retrieved: {len(sources)}\n\n"
            f"=== RAW KEENABLE WEB DATA ===\n{formatted}\n"
            "=== END DATA ===\n"
            "Synthesize the complete multi-modal Data Capsule JSON."
        )

    def _normalize_llm_synthesis(
        self,
        *,
        raw: dict[str, Any],
        intent: str,
        agent_mode: AgentMode,
        sources: list[SourceDatum],
        desired_columns: list[str],
    ) -> dict[str, Any]:
        """Validate LLM JSON cleanly, falling back per-surface to heuristic if any sub-block is malformed."""
        fallback = self._synthesize_heuristic(
            intent=intent,
            agent_mode=agent_mode,
            sources=sources,
            desired_columns=desired_columns,
        )
        fb_surfaces: SurfaceBundle = fallback["surfaces"]

        def _safe_parse(key: str, model_cls: Any, default_val: Any) -> Any:
            val = raw.get(key)
            if not isinstance(val, dict):
                return default_val
            try:
                return model_cls.model_validate(val)
            except Exception as exc:
                logger.debug("Falling back for surface %s: %s", key, exc)
                return default_val

        brief = _safe_parse("brief", BriefSurface, fb_surfaces.brief)
        matrix = _safe_parse("matrix", MatrixSurface, fb_surfaces.matrix)
        timeline = _safe_parse("timeline", TimelineSurface, fb_surfaces.timeline)
        audio = _safe_parse("audio", AudioSurface, fb_surfaces.audio)
        deck = _safe_parse("deck", DeckSurface, fb_surfaces.deck)
        dataset = _safe_parse("dataset", DatasetSurface, fb_surfaces.dataset)

        metrics_raw = raw.get("key_metrics")
        metrics: list[MetricHighlight] = []
        if isinstance(metrics_raw, list):
            for item in metrics_raw[:6]:
                if isinstance(item, dict) and item.get("label") and item.get("value"):
                    try:
                        metrics.append(MetricHighlight.model_validate(item))
                    except Exception as exc:
                        logger.debug("Skipping invalid metric highlight: %s", exc)
                        continue
        if not metrics:
            metrics = fallback["key_metrics"]

        return {
            "title": str(raw.get("title") or fallback["title"])[:110],
            "subtitle": str(raw.get("subtitle") or fallback["subtitle"])[:200],
            "tldr": str(raw.get("tldr") or fallback["tldr"]),
            "key_metrics": metrics,
            "surfaces": SurfaceBundle(
                brief=brief,
                matrix=matrix,
                timeline=timeline,
                audio=audio,
                deck=deck,
                dataset=dataset,
            ),
        }

    def _apply_heuristic_refraction(
        self,
        bundle: SurfaceBundle,
        capsule: DataCapsule,
        target_surface: SurfaceType,
        instructions: str,
    ) -> SurfaceBundle:
        """Apply lightweight deterministic reshaping when no LLM key is active."""
        note = f"Refracted focus: {instructions}"
        if target_surface == SurfaceType.BRIEF:
            bundle.brief.dek = f"{bundle.brief.dek} ({note})"
            bundle.brief.sections.insert(
                0,
                BriefSection(
                    heading="Custom Focus Lens",
                    summary=(
                        f"Applied custom refraction lens '{instructions}' across "
                        f"{len(capsule.sources)} cached Keenable sources without re-browsing."
                    ),
                    bullets=[
                        f"{m.label}: {m.value} — {m.detail}" for m in capsule.key_metrics[:3]
                    ],
                    signal_type="action",
                    source_ids=[s.source_id for s in capsule.sources[:2]],
                ),
            )
        elif target_surface == SurfaceType.MATRIX:
            bundle.matrix.subtitle = note
            # Re-weight criteria if user mentions price/cost/cheap or speed/performance
            low = instructions.lower()
            for crit in bundle.matrix.criteria:
                if any(w in low for w in ("cheap", "budget", "price", "cost")) and "cost" in crit.label.lower():
                    crit.weight = 95
                elif any(w in low for w in ("fast", "speed", "performance", "best")) and "signal" in crit.label.lower():
                    crit.weight = 90
        elif target_surface == SurfaceType.AUDIO:
            bundle.audio.host_style = f"Custom Brief — {_truncate(instructions, 48)}"
            if bundle.audio.chapters:
                bundle.audio.chapters[0].script = (
                    f"Focusing specifically on {instructions}. " + bundle.audio.chapters[0].script
                )
        elif target_surface == SurfaceType.DATASET:
            bundle.dataset.description = note
        elif target_surface == SurfaceType.TIMELINE:
            bundle.timeline.subtitle = note
        elif target_surface == SurfaceType.DECK:
            bundle.deck.subtitle = note
        return bundle

    # ------------------------------------------------------------------
    # Smart Deterministic Heuristic Synthesizer (Works Live with Keyless Keenable!)
    # ------------------------------------------------------------------

    def _synthesize_heuristic(
        self,
        *,
        intent: str,
        agent_mode: AgentMode,
        sources: list[SourceDatum],
        desired_columns: list[str],
    ) -> dict[str, Any]:
        clean_intent = intent.strip().rstrip("?")
        title = _truncate(clean_intent[0].upper() + clean_intent[1:] if clean_intent else "Live Web Capsule", 84)
        subtitle = (
            f"Compiled directly from {len(sources)} live Keenable data streams — "
            "zero static webpages opened."
        )

        # 1. Extract real Markdown tables if present in Keenable data!
        md_headers, md_rows = _parse_markdown_tables(sources)

        # 2. Extract high-signal sentences and metrics per source
        all_sentences: list[tuple[str, SourceDatum]] = []
        extracted_metrics: list[MetricHighlight] = []
        seen_metric_vals: set[str] = set()

        for src in sources:
            blob = "\n".join(p for p in [src.snippet, src.fetched_excerpt] if p)
            sents = _extract_sentences(blob, max_sentences=3)
            for sent in sents:
                all_sentences.append((sent, src))

            # Pull real prices/numbers with clean prose context
            clean_blob = re.sub(r"\s*-{3,}\s*", " ", strip_markdown_clean(blob))
            clean_blob = re.sub(r"\s+", " ", clean_blob).strip()
            for pattern, label_prefix in ((_PRICE_RE, "Price / Figure"), (_METRIC_RE, "Key Metric")):
                for match in pattern.finditer(clean_blob):
                    val = match.group(0).strip()
                    if val.lower() in seen_metric_vals or len(extracted_metrics) >= 5:
                        continue
                    seen_metric_vals.add(val.lower())
                    start = max(0, match.start() - 36)
                    end = min(len(clean_blob), match.end() + 56)
                    ctx = _truncate(clean_blob[start:end].strip(" ·-:,;/"), 92)
                    extracted_metrics.append(
                        MetricHighlight(
                            label=src.domain if label_prefix == "Price / Figure" else _truncate(src.title, 28),
                            value=val,
                            detail=ctx,
                            source_ids=[src.source_id],
                        )
                    )
                    break

        if not extracted_metrics:
            extracted_metrics = [
                MetricHighlight(
                    label="Live Sources",
                    value=str(len(sources)),
                    detail="Acquired directly via Keenable without rendering HTML",
                    source_ids=[s.source_id for s in sources[:2]],
                ),
                MetricHighlight(
                    label="Webpages Avoided",
                    value=f"{len(sources)} tabs",
                    detail="Zero popups, cookie banners, or publisher scripts loaded",
                ),
            ]

        # 3. TL;DR
        if all_sentences:
            tldr = " ".join(s for s, _ in all_sentences[:2])
        elif md_rows:
            sample_vals = ", ".join(list(md_rows[0][0].values())[:3])
            tldr = (
                f"Extracted {len(md_rows)} structured live records across {len(sources)} Keenable sources. "
                f"Top entry: {sample_vals}."
            )
        else:
            tldr = f"Synthesized {len(sources)} live Keenable sources for '{clean_intent}'."

        # 4. Brief Surface
        primary_sources = [s for s in sources if not s.is_independent] or sources[:3]
        independent_sources = [s for s in sources if s.is_independent]

        brief_sections: list[BriefSection] = []
        core_bullets = [
            f"{sent} [{src.source_id}]" for sent, src in all_sentences[:4]
        ]
        if not core_bullets and md_rows:
            core_bullets = [
                " · ".join(f"{k}: {v}" for k, v in list(row.items())[:4]) + f" [{sid}]"
                for row, sid in md_rows[:4]
            ]

        brief_sections.append(
            BriefSection(
                heading="Primary Live Signal",
                summary=tldr,
                bullets=core_bullets or [f"Direct data pulled from {s.domain}: {s.title}" for s in primary_sources[:3]],
                signal_type="core",
                source_ids=[s.source_id for s in primary_sources[:3]],
            )
        )

        if independent_sources:
            ind_sents = []
            for src in independent_sources:
                ind_sents.extend([(s, src.source_id) for s in _extract_sentences(src.snippet + "\n" + src.fetched_excerpt, 2)])
            brief_sections.append(
                BriefSection(
                    heading="Independent & Community Perspective",
                    summary=(
                        "Cross-referenced outside primary vendor pages to surface real-world tradeoffs, "
                        "benchmarks, and candid feedback."
                    ),
                    bullets=[f"{s} [{sid}]" for s, sid in ind_sents[:3]]
                    or [f"{src.title} ({src.domain}) [{src.source_id}]" for src in independent_sources[:3]],
                    signal_type="consensus",
                    source_ids=[s.source_id for s in independent_sources[:3]],
                )
            )

        if md_rows:
            brief_sections.append(
                BriefSection(
                    heading="Structured Data Snapshot",
                    summary=(
                        f"Detected {len(md_rows)} tabular records directly inside Keenable's clean Markdown stream — "
                        "switch to the Decision Matrix or Raw Data & API surface to sort, filter, or export CSV/JSON."
                    ),
                    bullets=[
                        " · ".join(f"{k}: {v}" for k, v in list(row.items())[:4]) + f" [{sid}]"
                        for row, sid in md_rows[:4]
                    ],
                    signal_type="change",
                    source_ids=list({sid for _, sid in md_rows[:4]}),
                )
            )

        brief = BriefSurface(
            headline=title,
            dek=_truncate(tldr, 190),
            reading_time_sec=max(35, min(180, len(all_sentences) * 18 + 30)),
            sections=brief_sections,
            contradictions=[
                "Compare primary vendor claims against independent community benchmarks in the Decision Matrix before committing."
            ]
            if independent_sources
            else [],
            noise_filtered=[
                f"Skipped rendering {len(sources)} full HTML pages, cookie consent modals, and navigation chrome.",
                "Deduplicated overlapping search snippets into a single grounded Data Capsule.",
            ],
        )

        # 5. Matrix Surface (uses real parsed Markdown tables if available, else source-level comparison!)
        criteria = [
            MatrixCriterion(
                key="cost_value",
                label="Value & Price Signal",
                weight=65,
                description="Price clarity and cost competitiveness",
            ),
            MatrixCriterion(
                key="data_depth",
                label="Spec & Evidence Depth",
                weight=70,
                description="Density of concrete numbers and details",
            ),
            MatrixCriterion(
                key="freshness",
                label="Recency & Verification",
                weight=55,
                description="How recently this source was published or captured",
            ),
        ]

        matrix_rows: list[MatrixRow] = []
        if md_rows and len(md_headers) >= 2:
            display_cols = md_headers[1:5]
            for idx, (row_dict, sid) in enumerate(md_rows[:8]):
                name = row_dict[md_headers[0]]
                attrs = {c: row_dict.get(c, "—") for c in display_cols}
                price_hit = next((v for v in row_dict.values() if _PRICE_RE.search(v)), row_dict.get(display_cols[0], ""))
                # Compute deterministic meaningful scores (lower price -> higher cost_value score)
                price_num_match = re.search(r"(\d+(?:\.\d+)?)", price_hit or "")
                cost_score = 78
                if price_num_match:
                    val_num = float(price_num_match.group(1))
                    cost_score = max(35, min(96, int(98 - min(val_num, 60) * 0.9)))
                depth_score = max(55, min(95, 62 + sum(1 for v in attrs.values() if v and v != "—") * 8))
                fresh_score = max(60, min(94, 88 - idx * 3))
                matrix_rows.append(
                    MatrixRow(
                        id=f"row-{idx + 1}",
                        name=_truncate(name, 56),
                        tagline=attrs.get(display_cols[0], ""),
                        price_or_metric=price_hit or "—",
                        attributes=attrs,
                        scores={
                            "cost_value": cost_score,
                            "data_depth": depth_score,
                            "freshness": fresh_score,
                        },
                        pros=[f"{k}: {v}" for k, v in list(attrs.items())[:2] if v != "—"],
                        cons=["Verify current availability & terms directly at checkout"],
                        verdict=f"Live table entry from [{sid}]",
                        source_ids=[sid],
                    )
                )
            matrix_columns = display_cols
        else:
            matrix_columns = ["Domain", "Key Figure", "Date / Status"]
            for idx, src in enumerate(sources[:6]):
                blob = f"{src.snippet}\n{src.fetched_excerpt}"
                price_m = _PRICE_RE.search(blob) or _METRIC_RE.search(blob)
                key_fig = price_m.group(0) if price_m else f"{src.chars_fetched or len(src.snippet)} chars"
                sents = _extract_sentences(blob, max_sentences=2)
                matrix_rows.append(
                    MatrixRow(
                        id=f"src-{idx + 1}",
                        name=_truncate(src.title or src.domain, 58),
                        tagline=src.domain,
                        price_or_metric=key_fig,
                        attributes={
                            "Domain": src.domain,
                            "Key Figure": key_fig,
                            "Date / Status": (src.published_at or src.acquired_at or "Live")[:10],
                        },
                        scores={
                            "cost_value": 82 if price_m else 64,
                            "data_depth": max(50, min(96, 58 + min(len(blob), 6000) // 160)),
                            "freshness": 90 if src.published_at else 74,
                        },
                        pros=[_truncate(sents[0], 95)] if sents else [f"Direct signal from {src.domain}"],
                        cons=["Single-source perspective — cross-check with peer rows"]
                        if not src.is_independent
                        else ["Community opinion — verify official specs"],
                        verdict="Independent source" if src.is_independent else "Primary web source",
                        source_ids=[src.source_id],
                    )
                )

        matrix = MatrixSurface(
            title=f"{title} — Decision Matrix",
            subtitle="Adjust criteria sliders below to re-rank live web options in real time.",
            columns=matrix_columns,
            criteria=criteria,
            rows=matrix_rows,
        )

        # 6. Timeline Surface
        timeline_nodes: list[TimelineNode] = []
        for src in sources:
            date_str = src.published_at or src.acquired_at
            if not date_str:
                date_hit = _DATE_IN_TEXT_RE.search(src.snippet + " " + src.fetched_excerpt)
                if date_hit:
                    date_str = date_hit.group(1)
            sents = _extract_sentences(src.snippet + "\n" + src.fetched_excerpt, max_sentences=1)
            timeline_nodes.append(
                TimelineNode(
                    date_label=(date_str[:10] if date_str and len(date_str) >= 10 else date_str or "Live Capture"),
                    iso_date=date_str[:10] if date_str and re.match(r"20\d{2}-\d{2}-\d{2}", date_str) else None,
                    title=_truncate(src.title, 76),
                    detail=sents[0] if sents else _truncate(strip_markdown_clean(src.snippet), 160),
                    significance="change" if src.is_independent else "milestone",
                    source_ids=[src.source_id],
                )
            )
        timeline_nodes.sort(key=lambda n: n.iso_date or "0000-00-00", reverse=True)
        timeline = TimelineSurface(
            title=f"{title} — Temporal Signal",
            subtitle="Ordered by publication and Keenable capture dates.",
            nodes=timeline_nodes[:6],
        )

        # 7. Audio Surface (clean spoken prose, zero markdown!)
        chapters: list[AudioChapter] = []
        intro_script = (
            f"Welcome to your Prism briefing on {clean_intent}. "
            f"We pulled live data from {len(sources)} sources via Keenable without opening a single webpage. "
            f"Here is the bottom line. {tldr}"
        )
        chapters.append(
            AudioChapter(
                index=1,
                title="Executive Overview",
                duration_sec=max(18, len(intro_script.split()) // 2),
                script=intro_script,
                source_ids=[s.source_id for s in sources[:2]],
            )
        )

        if md_rows:
            top_items_spoken = ". ".join(
                f"{row[md_headers[0]]}: "
                + ", ".join(f"{k} is {v}" for k, v in list(row.items())[1:3] if v != "—")
                for row, _ in md_rows[:4]
            )
            data_script = f"Looking at the hard numbers from the live web tables. {top_items_spoken}."
        elif all_sentences:
            data_script = " ".join(s for s, _ in all_sentences[2:5]) or tldr
        else:
            data_script = "Key highlights were extracted directly from live search and fetch streams."

        chapters.append(
            AudioChapter(
                index=2,
                title="Key Numbers & Findings",
                duration_sec=max(18, len(data_script.split()) // 2),
                script=data_script,
                source_ids=[s.source_id for s in sources[:4]],
            )
        )

        closing_script = (
            f"To wrap up: you have {len(matrix_rows)} comparable entries ready in the Decision Matrix "
            f"and a structured dataset ready to export as JSON or CSV. "
            "Ask a follow-up below anytime to drill deeper without touching a browser tab."
        )
        chapters.append(
            AudioChapter(
                index=3,
                title="Next Steps & Takeaways",
                duration_sec=max(15, len(closing_script.split()) // 2),
                script=closing_script,
                source_ids=[s.source_id for s in sources[:2]],
            )
        )

        audio = AudioSurface(
            title=f"Audio Brief: {title}",
            host_style="Zero-Noise Spoken Intelligence",
            total_duration_sec=sum(c.duration_sec for c in chapters),
            chapters=chapters,
        )

        # 8. Deck Surface (Interactive Flip-Cards + Action Checklist)
        cards: list[DeckCard] = []
        for idx, metric in enumerate(extracted_metrics[:3]):
            cards.append(
                DeckCard(
                    id=f"card-m-{idx + 1}",
                    tag="Key Figure",
                    front=f"What is the headline figure reported by {metric.label}?",
                    back=f"{metric.value} — {metric.detail}",
                    source_ids=metric.source_ids,
                )
            )
        for idx, src in enumerate(sources[:3]):
            sents = _extract_sentences(src.snippet + "\n" + src.fetched_excerpt, max_sentences=2)
            cards.append(
                DeckCard(
                    id=f"card-s-{idx + 1}",
                    tag="Independent" if src.is_independent else "Source Signal",
                    front=f"What is the main takeaway from {src.domain} ({_truncate(src.title, 48)})?",
                    back=sents[0] if sents else _truncate(strip_markdown_clean(src.snippet), 180),
                    source_ids=[src.source_id],
                )
            )

        checklist = [
            ActionItem(
                id="act-1",
                title="Tune Decision Matrix Weights",
                detail="Switch to the Matrix surface and drag the criteria sliders to match your priorities.",
                priority="high",
            ),
            ActionItem(
                id="act-2",
                title="Verify Primary Provenance",
                detail="Open the Sources drawer to inspect exact Keenable capture timestamps and excerpts.",
                priority="medium",
            ),
            ActionItem(
                id="act-3",
                title="Export or Automate via API",
                detail="Use the Data & API tab to download CSV/JSON or connect downstream scripts directly.",
                priority="low",
            ),
        ]
        deck = DeckSurface(
            title=f"{title} — Interactive Deck",
            subtitle="Flip cards to review distilled facts, or check off concrete next steps.",
            cards=cards[:6],
            checklist=checklist,
        )

        # 9. Dataset Surface
        if md_rows and md_headers:
            ds_cols = [*md_headers[:5], "Source"]
            ds_rows = [{**row, "Source": sid} for row, sid in md_rows[:12]]
        else:
            ds_cols = desired_columns if len(desired_columns) >= 3 else ["Title", "Domain", "Key Metric", "Published", "URL"]
            ds_rows = []
            for src in sources:
                blob = f"{src.snippet}\n{src.fetched_excerpt}"
                m = _PRICE_RE.search(blob) or _METRIC_RE.search(blob)
                sents = _extract_sentences(blob, max_sentences=1)
                row_map = {
                    ds_cols[0]: _truncate(src.title, 70),
                    ds_cols[1]: src.domain,
                    ds_cols[2]: m.group(0) if m else _truncate(sents[0] if sents else src.snippet, 80),
                }
                if len(ds_cols) >= 4:
                    row_map[ds_cols[3]] = (src.published_at or src.acquired_at or "Live")[:10]
                if len(ds_cols) >= 5:
                    row_map[ds_cols[4]] = src.url
                for extra_col in ds_cols[5:]:
                    row_map[extra_col] = src.source_id
                ds_rows.append(row_map)

        dataset = DatasetSurface(
            title=f"{title} — Live Web Dataset",
            description="Machine-readable structured records compiled via Keenable without scraping static DOMs.",
            columns=ds_cols,
            rows=ds_rows,
        )

        return {
            "title": title,
            "subtitle": subtitle,
            "tldr": tldr,
            "key_metrics": extracted_metrics,
            "surfaces": SurfaceBundle(
                brief=brief,
                matrix=matrix,
                timeline=timeline,
                audio=audio,
                deck=deck,
                dataset=dataset,
            ),
        }
