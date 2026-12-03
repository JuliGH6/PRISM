# PRISM — Post-Browser Data-Driven AI Agent Platform

> *"What if there were no browsers and no static webpages — only raw, sub-200ms web data from Keenable that an agent compiles into whatever interface or medium fits your exact intent?"*

---

## 1. The Thesis: From Static Webpages to Ephemeral Data Capsules

Today's web forces every human through **publisher-dictated static webpages**: 2–5 MB of HTML/JS/CSS, cookie modals, ad trackers, SEO filler, pagination, and 15 open tabs just to make one decision.

With **Keenable** (`/v1/search`, `/v1/fetch`, `/v1/time-machine`), the entire web becomes a **programmable live & historical data layer**. Instead of "browsing pages," PRISM pulls pure grounded signal into a **Data Capsule** (`[S1..Sn]`) and **refracts** it into whatever ephemeral surface fits the moment:

```
User Intent  ──▶  Agent Planner  ──▶  Parallel Keenable Search + Fetch (pure Markdown, 0 HTML bloat)
                                                       │
                                                       ▼
                                         Immutable Data Capsule [S1..Sn]
                                                       │
               ┌───────────────┬──────────────┬────────┴────────┬──────────────┬───────────────┐
               ▼               ▼              ▼                 ▼              ▼               ▼
       Editorial Brief   Weighted Matrix   Timeline       Audio Briefing   Action Deck    Live Data/API
```

---

## 2. Built-In Post-Browser Agents

| Agent | What Static-Web Workflow It Replaces | Default Surface |
| :--- | :--- | :--- |
| **Morph** *(Adaptive Surface Compiler)* | Opening 10 tabs, reading bloated articles, and manually formatting notes. Auto-picks the ideal surface and lets you instantly refract the same cached Data Capsule across all 6 views or apply a custom reshape lens without re-browsing. | Adaptive (`brief`, `matrix`, `timeline`, `audio`, `deck`, `dataset`) |
| **Concierge** *(Tabless Buyer & Decision Agent)* | Juggling 25 product pages, SaaS pricing tables, and Reddit review threads. Runs two-sided Keenable retrieval (official specs + independent community verdicts) and lets you drag criteria sliders to re-rank options live. | Weighted Decision Matrix |
| **Pulse** *(Zero-Noise Living Briefing & Delta Agent)* | Checking 15 news sites, blogs, and changelogs daily. Compiles a calm digest + eyes-free spoken Audio Briefing (Web Speech API) and supports saved **Living Feeds** that diff new Keenable captures against your previous check. | Editorial Brief + Audio Brief + Living Feeds |
| **Schema** *(Web-to-Dataset & Live API Compiler)* | Manual web scraping, copy-pasting HTML tables, and fragile DOM selectors. Emits a typed, provenance-backed dataset with CSV/JSON/Markdown exports and a live REST endpoint. | Live Dataset & REST API |

---

## 3. Quickstart

Works out of the box with **zero API keys** (automatically uses Keenable keyless `/public` endpoints + a structured Markdown/table parser). Add `KEENABLE_API_KEY`, `ANTHROPIC_API_KEY`, or `VERDA_INFERENCE_API_KEY` in `.env` (see `.env.example`) for keyed rate limits, Time Machine, and LLM-powered synthesis.

```bash
# Install dependencies
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Start PRISM web workspace & API (serves UI at http://localhost:8000)
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Or consume the live web directly from your terminal (zero browser!)
.venv/bin/python scripts/prism_cli.py "Compare H100 GPU hourly cloud pricing across providers" --mode schema --format csv
.venv/bin/python scripts/prism_cli.py "Latest open-weight LLM releases" --mode pulse --format audio

# Lint & tests
.venv/bin/ruff check backend scripts
.venv/bin/pytest -v
```

---

## 4. API Reference

- `GET /health` & `GET /api/v1/status` — Engine readiness & active Keenable/LLM providers
- `GET /api/v1/prism/blueprints` — Curated post-browser agent archetypes & starter intents
- `POST /api/v1/prism/stream` — Live SSE stream (`started` → `plan_ready` → `sources_acquired` → `deep_fetched` → `capsule_ready`)
- `POST /api/v1/prism/run` — Synchronous `DataCapsule` compilation
- `POST /api/v1/prism/capsules/{id}/refract` — Reshape an existing capsule into another surface/lens with zero re-browsing
- `POST /api/v1/prism/capsules/{id}/drill` — Follow-up drill-down pulling fresh Keenable data into the capsule
- `GET /api/v1/prism/capsules/{id}/data.json`, `.csv`, `/brief.md` — Web-as-an-API exports
- `POST/GET/DELETE /api/v1/prism/feeds` & `POST /api/v1/prism/feeds/{id}/refresh` — Living Pulse Feeds with real snapshot deltas
