"""Evidence-First API integration using the frozen V2-INT-01 case and offline doubles."""

import asyncio
from hashlib import sha256
import json
from unittest import IsolatedAsyncioTestCase

from httpx import ASGITransport, AsyncClient

from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations, prepare_e6_input
from scripts.v2_int_01.freeze import FIXTURES
from test_assessment import REGION
from test_evidence_first import EvidenceScenarioRuntime, PUBLIC_SECTION
from test_mcp_engine import _MCP, _Session


SONNET = "us.anthropic.claude-sonnet-5-5"
NOVA = "us.amazon.nova-lite-v1:0"
ORIGIN = "http://127.0.0.1:8830"
PREFIX = "/api/v1"


def _sha_manifest() -> dict[str, str]:
    rows = (FIXTURES / "SHA256SUMS").read_text().splitlines()
    return {name: digest for digest, name in (row.split("  ", 1) for row in rows)}


class EvidenceFirstApiTests(IsolatedAsyncioTestCase):
    async def test_frozen_v2_run_is_archived_with_verified_partial_result_and_history_export(self):
        store = MemoryStore()
        report = json.loads((FIXTURES / "e6-report.json").read_bytes())
        manifest = _sha_manifest()
        frozen_hash = sha256((FIXTURES / "e6-report.json").read_bytes()).hexdigest()
        self.assertEqual(frozen_hash, manifest["e6-report.json"])

        case = prepare_e6_input(report, origin="sanitized_import", orientation="evidence_first")
        runtime = EvidenceScenarioRuntime(case)
        mcp_instances = []

        def create_mcp():
            mcp = _MCP(read_handler=lambda *_args, **_kwargs: {"document": PUBLIC_SECTION})
            mcp_instances.append(mcp)
            return mcp

        def runner(input_report, config, **kwargs):
            return run_mcp_recommendations(
                input_report, config, session_factory=lambda _settings: _Session(runtime),
                mcp_client_factory=create_mcp, **kwargs)

        app = create_app(
            store=store, recommendation_model_id=SONNET, inference_profile="qa-inferencia",
            inference_region=REGION, local_profiles=True, recommendation_runner=runner,
        )
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=ORIGIN)
        self.addAsyncCleanup(client.aclose)

        imported = await client.post(PREFIX + "/scans/import", json={
            "report": report, "name": "V2-INT-01 Evidence-First"}, headers={"Origin": ORIGIN})
        self.assertEqual(imported.status_code, 201, imported.text)
        account_id, scan_id = imported.json()["account_id"], imported.json()["id"]
        endpoint = f"{PREFIX}/accounts/{account_id}/scans/{scan_id}/recommendation-runs"

        started = await client.post(endpoint, json={
            "confirm": True, "orientation": "evidence_first",
            "investigator_model_id": SONNET, "synthesizer_model_id": SONNET,
            "verifier_model_id": NOVA, "execution_settings": {"mode": "unbounded"},
        }, headers={"Origin": ORIGIN})
        self.assertEqual(started.status_code, 202, started.text)
        run_id = started.json()["run_id"]
        self.assertEqual(started.json()["verifier_model_id"], NOVA)
        path = endpoint + "/" + run_id
        row = None
        for _ in range(200):
            response = await client.get(path)
            self.assertEqual(response.status_code, 200, response.text)
            row = response.json()
            if row["status"] not in {"queued", "running", "cancelling"}:
                break
            await asyncio.sleep(0.03)
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "partial", row.get("error"))
        self.assertEqual(len(runtime.requests), 5)
        self.assertEqual(len(mcp_instances), 1)
        self.assertEqual(len(mcp_instances[0].search_calls), 1)
        self.assertEqual(len(mcp_instances[0].read_calls), 1)

        archived = store.get_recommendation_run(account_id, scan_id, run_id)
        self.assertIsNotNone(archived)
        result = row["result"]
        ledger = archived["evidence_ledger"]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(ledger["outcome"]["accepted_recommendation_ids"], ["rec_000"])
        self.assertEqual(len(ledger["outcome"]["pending_finding_refs"]), 72)
        self.assertEqual(len(ledger["coverage"]), 73)
        self.assertEqual([item["id"] for item in result["items"]], ["rec_000"])
        self.assertEqual(result["investigator_model_id"], SONNET)
        self.assertEqual(result["synthesizer_model_id"], SONNET)
        self.assertEqual(result["verifier_model_id"], NOVA)
        self.assertEqual(result["evidence_ledger"]["input_sha256"], manifest["entrada-saneada.json"])
        self.assertEqual(ledger["models"], {"investigator": SONNET, "synthesizer": SONNET, "verifier": NOVA})

        # The original frozen input remains unchanged after the archived run and history export.
        self.assertEqual(sha256((FIXTURES / "e6-report.json").read_bytes()).hexdigest(), frozen_hash)
        self.assertEqual(json.loads(store.get_scan(account_id, scan_id))["report"], report)
        initial_payload = await client.get(path + "/initial-payload")
        self.assertEqual(initial_payload.status_code, 200, initial_payload.text)
        self.assertEqual(sha256(initial_payload.content).hexdigest(), manifest["entrada-saneada.json"])
        history_response = await client.get(path + "/technical-history")
        self.assertEqual(history_response.status_code, 200, history_response.text)
        history_html = history_response.text
        for marker in ("Registro de evidencias", "V2-INT-01", "evidence_verification", "rec_000", "SHA-256"):
            self.assertTrue(marker in history_html, f"Marcador ausente del historial: {marker}")
        self.assertNotIn("DO_NOT_EXPORT", history_html)

        listed = await client.get(endpoint)
        self.assertEqual(listed.status_code, 200, listed.text)
        history = next(item for item in listed.json() if item["run_id"] == run_id)
        self.assertEqual(history["evidence_ledger"]["outcome"]["accepted_recommendation_ids"], ["rec_000"])
        self.assertEqual(history["items"][0]["id"], "rec_000")


if __name__ == "__main__":
    import unittest
    unittest.main()
