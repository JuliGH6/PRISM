"""Tests for PRISM Post-Browser Web Agent Engine, Markdown table extraction, SSE, and Living Feeds."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient
from app.config import Settings
from app.main import create_app
from app.prism.storage import PrismStore

MOCK_KEENABLE_GPU_SEARCH = {
    "query": "H100 GPU hourly pricing",
    "mode": "realtime",
    "results": [
        {
            "title": "H100 Cloud Price Comparison 2026",
            "url": "https://gpu.fly/gpu/h100",
            "published_at": "2026-11-27T23:18:00Z",
            "snippet": (
                "Prices updated Nov 27, 2026. Per GPU, per hour.\n\n"
                "| GPU Variant | Memory | Provider | Hourly Price |\n"
                "| --- | --- | --- | --- |\n"
                "| H100 PCIe | 80 GB | OVHcloud | $2.99/hr |\n"
                "| H100 SXM5 | 80 GB | Lambda Labs | $3.29/hr |\n"
                "| H100 SXM5 | 80 GB | CoreWeave | $4.25/hr |"
            ),
        },
        {
            "title": "Real-world H100 cluster reliability discussion",
            "url": "https://reddit.com/r/MachineLearning/comments/h100_bench",
            "published_at": "2026-11-20T10:00:00Z",
            "snippet": (
                "Independent engineers report Lambda Labs and Verda have fast provisioning, "
                "while spot capacity on smaller clouds can preempt long training runs."
            ),
        },
    ],
}

MOCK_KEENABLE_GPU_FETCH = {
    "results": [
        {
            "url": "https://gpu.fly/gpu/h100",
            "title": "H100 Cloud Price Comparison 2026",
            "content": (
                "H100 cloud GPU hourly rates dropped 22% over the past 6 months. "
                "OVHcloud starts at $2.99/hr on-demand for H100 PCIe 80 GB."
            ),
            "total_chars": 140,
            "truncated": False,
        }
    ]
}


@pytest.mark.asyncio
async def test_prism_full_lifecycle_stream_refract_drill_exports_and_feeds(tmp_path) -> None:
    db_file = str(tmp_path / "prism_test.db")
    settings = Settings(
        database_path=db_file,
        keenable_api_key="",
        anthropic_api_key="",
        verda_inference_api_key="",
        llm_provider="heuristic",
    )

    with respx.mock(assert_all_called=False) as mock:
        mock.post("https://api.keenable.ai/v1/search/public").mock(
            return_value=httpx.Response(200, json=MOCK_KEENABLE_GPU_SEARCH)
        )
        mock.post("https://api.keenable.ai/v1/fetch/public").mock(
            return_value=httpx.Response(200, json=MOCK_KEENABLE_GPU_FETCH)
        )

        http_client = httpx.AsyncClient()
        keenable = KeenableClient(settings, http_client=http_client)
        llm = LLMClient(settings, http_client=http_client)
        prism_store = PrismStore(db_file)
        app = create_app(
            settings=settings,
            keenable_client=keenable,
            llm_client=llm,
            prism_store=prism_store,
        )

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 0. Health & status
                h_resp = await client.get("/health")
                assert h_resp.status_code == 200
                s_resp = await client.get("/api/v1/status")
                assert s_resp.status_code == 200
                assert s_resp.json()["app_name"] == "PRISM"

                # 1. Blueprints endpoint
                bp_resp = await client.get("/api/v1/prism/blueprints")
                assert bp_resp.status_code == 200
                blueprints = bp_resp.json()
                assert {b["mode"] for b in blueprints} == {"morph", "concierge", "pulse", "schema"}

                # 2. Live SSE stream synthesis
                sse_resp = await client.post(
                    "/api/v1/prism/stream",
                    json={
                        "intent": "Compare H100 GPU hourly cloud pricing across providers",
                        "agent_mode": "concierge",
                        "deep_fetch": True,
                    },
                )
                assert sse_resp.status_code == 200
                sse_text = sse_resp.text
                assert "event: started" in sse_text
                assert "event: plan_ready" in sse_text
                assert "event: sources_acquired" in sse_text
                assert "event: capsule_ready" in sse_text

                # 3. Synchronous run (Schema mode) and verify Markdown table extraction
                run_resp = await client.post(
                    "/api/v1/prism/run",
                    json={
                        "intent": "H100 GPU hourly pricing table",
                        "agent_mode": "schema",
                        "deep_fetch": True,
                    },
                )
                assert run_resp.status_code == 200
                capsule = run_resp.json()
                capsule_id = capsule["capsule_id"]
                assert capsule["recommended_surface"] == "dataset"
                assert len(capsule["sources"]) >= 2
                matrix_rows = capsule["surfaces"]["matrix"]["rows"]
                assert len(matrix_rows) == 3
                assert any("$2.99/hr" in r["price_or_metric"] for r in matrix_rows)
                ds_rows = capsule["surfaces"]["dataset"]["rows"]
                assert len(ds_rows) == 3

                # 4. Refract into Audio Brief with custom lens (zero re-browsing)
                refract_resp = await client.post(
                    f"/api/v1/prism/capsules/{capsule_id}/refract",
                    json={
                        "target_surface": "audio",
                        "instructions": "Focus on cheapest on-demand option",
                    },
                )
                assert refract_resp.status_code == 200
                refracted = refract_resp.json()
                assert refracted["active_surface"] == "audio"
                assert "cheapest on-demand" in refracted["surfaces"]["audio"]["chapters"][0]["script"].lower()

                # 5. Follow-up Drill-Down
                drill_resp = await client.post(
                    f"/api/v1/prism/capsules/{capsule_id}/drill",
                    json={"question": "What do independent engineers say about reliability?"},
                )
                assert drill_resp.status_code == 200
                drilled = drill_resp.json()
                assert len(drilled["follow_ups"]) == 1
                assert drilled["follow_ups"][0]["answer"]

                # 6. Web-as-an-API JSON, CSV, and Markdown exports
                json_exp = await client.get(f"/api/v1/prism/capsules/{capsule_id}/data.json")
                assert json_exp.status_code == 200
                assert json_exp.json()["row_count"] == 3

                csv_exp = await client.get(f"/api/v1/prism/capsules/{capsule_id}/data.csv")
                assert csv_exp.status_code == 200
                assert "OVHcloud" in csv_exp.text
                assert "$2.99/hr" in csv_exp.text

                md_exp = await client.get(f"/api/v1/prism/capsules/{capsule_id}/brief.md")
                assert md_exp.status_code == 200
                assert "# " in md_exp.text

                # 7. Living Pulse Feed creation + delta refresh
                feed_resp = await client.post(
                    "/api/v1/prism/feeds",
                    json={
                        "name": "H100 Spot & On-Demand Watch",
                        "intent": "H100 GPU hourly cloud pricing changes",
                    },
                )
                assert feed_resp.status_code == 200
                feed_id = feed_resp.json()["feed_id"]

                refresh1 = await client.post(f"/api/v1/prism/feeds/{feed_id}/refresh")
                assert refresh1.status_code == 200
                assert refresh1.json()["feed"]["last_delta"]["new_sources_count"] == 2

                # Second refresh with same sources -> 0 new URLs (zero noise)
                refresh2 = await client.post(f"/api/v1/prism/feeds/{feed_id}/refresh")
                assert refresh2.status_code == 200
                assert refresh2.json()["feed"]["last_delta"]["new_sources_count"] == 0

                # 8. List & delete capsule
                list_resp = await client.get("/api/v1/prism/capsules")
                assert list_resp.status_code == 200
                assert len(list_resp.json()) >= 2

                del_resp = await client.delete(f"/api/v1/prism/capsules/{capsule_id}")
                assert del_resp.status_code == 200
                assert del_resp.json()["deleted"] is True

        await http_client.aclose()
