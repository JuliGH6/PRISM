"""Pydantic v2 models for PRISM — Post-Browser Web Agent Platform."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class AgentMode(StrEnum):
    """Specialized post-browser agent archetypes."""

    MORPH = "morph"  # Adaptive interface compiler (auto-picks & refracts surfaces)
    CONCIERGE = "concierge"  # Tabless buyer/decision agent (specs + independent verdicts)
    PULSE = "pulse"  # Zero-noise living briefing & delta tracker
    SCHEMA = "schema"  # Web-to-dataset / API compiler


class SurfaceType(StrEnum):
    """Ephemeral consumption modalities synthesized from a Data Capsule."""

    BRIEF = "brief"
    MATRIX = "matrix"
    TIMELINE = "timeline"
    AUDIO = "audio"
    DECK = "deck"
    DATASET = "dataset"


class PrismRequest(BaseModel):
    """User intent submitted to a Post-Browser Agent (no URLs required)."""

    intent: str = Field(..., min_length=3, max_length=1200)
    agent_mode: AgentMode = AgentMode.MORPH
    preferred_surface: SurfaceType | None = None
    custom_columns: list[str] = Field(
        default_factory=list,
        description="Optional desired schema columns for Schema/Matrix modes.",
    )
    time_range: Literal["any", "week", "month", "year"] = "any"
    max_sources: int = Field(default=6, ge=2, le=12)
    deep_fetch: bool = Field(
        default=True,
        description="Whether to run Keenable Fetch on the highest-signal sources.",
    )
    llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = None


class RefractRequest(BaseModel):
    """Refract an existing Data Capsule into another modality or tailored layout."""

    target_surface: SurfaceType
    instructions: str | None = Field(default=None, max_length=600)
    llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = None


class DrillDownRequest(BaseModel):
    """Ask a follow-up question or reshape/expand an existing Data Capsule."""

    question: str = Field(..., min_length=2, max_length=800)
    fetch_more_data: bool = True
    llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = None


class SourceDatum(BaseModel):
    """A raw, stripped web source acquired via Keenable Search/Fetch."""

    source_id: str  # e.g. "S1", "S2"
    title: str
    url: str
    domain: str
    published_at: str | None = None
    acquired_at: str | None = None
    snippet: str = ""
    fetched_excerpt: str = ""
    chars_fetched: int = 0
    is_independent: bool = False
    query_used: str = ""


class MetricHighlight(BaseModel):
    """High-signal quantitative fact distilled from raw web data."""

    label: str
    value: str
    detail: str = ""
    source_ids: list[str] = Field(default_factory=list)


class BriefSection(BaseModel):
    """Editorial briefing section."""

    heading: str
    summary: str
    bullets: list[str] = Field(default_factory=list)
    signal_type: Literal["core", "change", "consensus", "caveat", "action"] = "core"
    source_ids: list[str] = Field(default_factory=list)


class BriefSurface(BaseModel):
    """Distraction-free editorial intelligence briefing."""

    headline: str
    dek: str
    reading_time_sec: int = 90
    sections: list[BriefSection] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    noise_filtered: list[str] = Field(default_factory=list)


class MatrixCriterion(BaseModel):
    """Interactive scoring axis for the Weighted Decision Matrix."""

    key: str
    label: str
    weight: int = Field(default=50, ge=0, le=100)
    description: str = ""


class MatrixRow(BaseModel):
    """Single option/entity row in a comparison matrix."""

    id: str
    name: str
    tagline: str = ""
    price_or_metric: str = ""
    attributes: dict[str, str] = Field(default_factory=dict)
    scores: dict[str, int] = Field(
        default_factory=dict,
        description="0-100 score per MatrixCriterion.key for live client-side re-ranking.",
    )
    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)
    verdict: str = ""
    source_ids: list[str] = Field(default_factory=list)


class MatrixSurface(BaseModel):
    """Interactive sortable comparison matrix with live weight sliders."""

    title: str
    subtitle: str = ""
    columns: list[str] = Field(default_factory=list)
    criteria: list[MatrixCriterion] = Field(default_factory=list)
    rows: list[MatrixRow] = Field(default_factory=list)


class TimelineNode(BaseModel):
    """Chronological event or temporal snapshot."""

    date_label: str
    iso_date: str | None = None
    title: str
    detail: str
    significance: Literal["milestone", "change", "data_point", "warning"] = "data_point"
    source_ids: list[str] = Field(default_factory=list)


class TimelineSurface(BaseModel):
    """Chronological evolution view."""

    title: str
    subtitle: str = ""
    nodes: list[TimelineNode] = Field(default_factory=list)


class AudioChapter(BaseModel):
    """Spoken briefing chapter ready for Web Speech API or TTS."""

    index: int
    title: str
    duration_sec: int
    script: str
    source_ids: list[str] = Field(default_factory=list)


class AudioSurface(BaseModel):
    """Eyes-free spoken briefing surface."""

    title: str
    host_style: str = "Concise Editorial Briefing"
    total_duration_sec: int = 90
    chapters: list[AudioChapter] = Field(default_factory=list)


class DeckCard(BaseModel):
    """Interactive flip-card or Q&A drill item."""

    id: str
    tag: str
    front: str
    back: str
    source_ids: list[str] = Field(default_factory=list)


class ActionItem(BaseModel):
    """Concrete next step distilled from web intelligence."""

    id: str
    title: str
    detail: str
    priority: Literal["high", "medium", "low"] = "medium"


class DeckSurface(BaseModel):
    """Interactive study cards + actionable checklist."""

    title: str
    subtitle: str = ""
    cards: list[DeckCard] = Field(default_factory=list)
    checklist: list[ActionItem] = Field(default_factory=list)


class DatasetSurface(BaseModel):
    """Structured web-to-API dataset ready for JSON/CSV/SQL consumption."""

    title: str
    description: str = ""
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)


class SurfaceBundle(BaseModel):
    """All synthesized consumption views attached to a single Data Capsule."""

    brief: BriefSurface
    matrix: MatrixSurface
    timeline: TimelineSurface
    audio: AudioSurface
    deck: DeckSurface
    dataset: DatasetSurface


class FollowUpNote(BaseModel):
    """Recorded follow-up / drill-down interaction on a Data Capsule."""

    question: str
    answer: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    added_source_ids: list[str] = Field(default_factory=list)
    key_findings: list[str] = Field(default_factory=list)


class TelemetryStats(BaseModel):
    """Quantifies the efficiency of consuming raw web data without a browser."""

    keenable_queries: int = 0
    keenable_fetches: int = 0
    total_latency_ms: int = 0
    search_latency_ms: int = 0
    fetch_latency_ms: int = 0
    synthesis_latency_ms: int = 0
    sources_synthesized: int = 0
    webpages_avoided: int = 0
    estimated_html_kb_skipped: int = 0
    pure_signal_kb: float = 0.0
    llm_provider: str = "heuristic"
    llm_model: str = "heuristic-v1"
    keenable_mode: str = "keyless"


class DataCapsule(BaseModel):
    """Immutable, provenance-backed web data capsule refractable into any interface."""

    capsule_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    intent: str
    agent_mode: AgentMode
    recommended_surface: SurfaceType
    active_surface: SurfaceType
    title: str
    subtitle: str
    tldr: str
    queries_executed: list[str] = Field(default_factory=list)
    key_metrics: list[MetricHighlight] = Field(default_factory=list)
    sources: list[SourceDatum] = Field(default_factory=list)
    surfaces: SurfaceBundle
    follow_ups: list[FollowUpNote] = Field(default_factory=list)
    telemetry: TelemetryStats = Field(default_factory=TelemetryStats)


class CapsuleListItem(BaseModel):
    """Lightweight summary for the Capsule Library drawer."""

    capsule_id: str
    created_at: datetime
    intent: str
    agent_mode: AgentMode
    recommended_surface: SurfaceType
    title: str
    tldr: str
    source_count: int
    total_latency_ms: int


class CreateFeedRequest(BaseModel):
    """Create a Pulse Living Feed that monitors a topic without checking websites."""

    name: str = Field(..., min_length=2, max_length=120)
    intent: str = Field(..., min_length=3, max_length=600)
    agent_mode: AgentMode = AgentMode.PULSE
    time_range: Literal["week", "month", "year"] = "month"


class FeedDelta(BaseModel):
    """What actually changed between two runs of a Living Feed."""

    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    previous_capsule_id: str | None = None
    latest_capsule_id: str
    new_sources_count: int = 0
    new_highlights: list[str] = Field(default_factory=list)
    summary: str = ""


class LivingFeed(BaseModel):
    """Saved zero-noise living topic backed by Keenable."""

    feed_id: str
    name: str
    intent: str
    agent_mode: AgentMode = AgentMode.PULSE
    time_range: Literal["week", "month", "year"] = "month"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_checked_at: datetime | None = None
    latest_capsule_id: str | None = None
    last_delta: FeedDelta | None = None


class AgentBlueprint(BaseModel):
    """Curated post-browser agent concept & starter prompts."""

    mode: AgentMode
    name: str
    tagline: str
    replaces: str
    default_surface: SurfaceType
    description: str
    starter_prompts: list[str]
