"""Curated Post-Browser Agent Blueprints & starter intents for PRISM."""

from __future__ import annotations

from app.prism.schemas import AgentBlueprint, AgentMode, SurfaceType

AGENT_BLUEPRINTS: list[AgentBlueprint] = [
    AgentBlueprint(
        mode=AgentMode.MORPH,
        name="Morph",
        tagline="Adaptive Surface Compiler",
        replaces="Browsing 10 tabs + manually formatting notes",
        default_surface=SurfaceType.BRIEF,
        description=(
            "Express any intent. Morph pulls pure raw web data via Keenable, strips all publisher chrome, "
            "compiles the ideal interface automatically, and lets you refract that exact Data Capsule into "
            "an Editorial Brief, Weighted Matrix, Timeline, Spoken Audio Brief, Action Deck, or JSON/CSV Dataset."
        ),
        starter_prompts=[
            "Compare H100 GPU hourly cloud pricing across providers",
            "How does KV-cache compression work in modern LLM inference? Build me a study brief",
            "Plan a 3-day design & coffee itinerary in Helsinki under €450",
            "What is the real state of solid-state EV batteries entering production in 2026?",
        ],
    ),
    AgentBlueprint(
        mode=AgentMode.CONCIERGE,
        name="Concierge",
        tagline="Tabless Buyer & Decision Agent",
        replaces="25 shopping / SaaS pricing / Reddit review tabs",
        default_surface=SurfaceType.MATRIX,
        description=(
            "Runs two-sided Keenable retrieval — official pricing & specs paired with independent community "
            "verdicts — and materializes an interactive Weighted Decision Matrix where dragging sliders "
            "re-ranks options live without opening a single vendor landing page."
        ),
        starter_prompts=[
            "Best active noise-canceling headphones under $350 — specs vs Reddit reality",
            "Compare Postgres hosting providers (Neon vs Supabase vs RDS vs Crunchy) for startups",
            "Best 14-inch Linux-friendly laptops with 32GB RAM under $1,800",
            "Compare Stripe vs Adyen vs Paddle pricing and merchant-of-record tradeoffs",
        ],
    ),
    AgentBlueprint(
        mode=AgentMode.PULSE,
        name="Pulse",
        tagline="Zero-Noise Living Briefing & Delta Agent",
        replaces="Checking 15 news sites, blogs, and changelogs daily",
        default_surface=SurfaceType.BRIEF,
        description=(
            "Synthesizes real-time multi-source signals into a calm, ad-free briefing with built-in "
            "Spoken Audio playback. Pin any topic as a Living Feed to compute what actually changed "
            "between snapshots — never re-reading recycled headlines."
        ),
        starter_prompts=[
            "What actually changed in EU AI Act compliance enforcement recently?",
            "Latest frontier open-weight LLM releases, benchmarks, and license changes",
            "What happened in European cloud & sovereign AI infrastructure this month?",
            "Key breakthroughs in nuclear fusion and SMR grid deployments",
        ],
    ),
    AgentBlueprint(
        mode=AgentMode.SCHEMA,
        name="Schema",
        tagline="Web-to-Dataset & Live API Compiler",
        replaces="Manual scraping, copy-pasting tables, and brittle DOM parsers",
        default_surface=SurfaceType.DATASET,
        description=(
            "Treats the entire open web as a programmable database. Ask for any structured table, "
            "and Schema queries Keenable to emit a clean, provenance-backed dataset with instant "
            "JSON, CSV, Markdown exports and a live REST endpoint."
        ),
        starter_prompts=[
            "H100 and B200 cloud GPU hourly pricing table by provider and VRAM",
            "Top vector databases comparison: architecture, pricing model, open-source license",
            "Major LLM API pricing per million input and output tokens",
            "Nordic AI and deeptech venture funds with typical check size and HQ city",
        ],
    ),
]
