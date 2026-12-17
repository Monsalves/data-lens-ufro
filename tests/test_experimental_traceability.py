"""Comprehensive tests for experimental traceability v2, security controls, historical compatibility, and new models."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import logging
from pathlib import Path
import sys
from unittest import IsolatedAsyncioTestCase, TestCase, skip
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

import backend.main as main
from backend.assessment.e6_sanitize import sanitize_report, sanitize_report_with_audit
from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from backend.recommendations.inference import (
    ConverseResult,
    DiagnosticProvenance,
    InferenceConfig,
    describe_model_capabilities,
)
from backend.recommendations.telemetry import calculate_cost_estimate, lookup_pricing_rate
from test_assessment import ACCOUNT, REGION
from test_integration_api import ORIGIN, PREFIX, SyntheticSession, synthetic_factory
from test_recommendations_api import ACCOUNT_INFERENCE, MODEL, SyntheticRuntime, archive, archived_fixture


SCENARIOS_PATH = Path(__file__).resolve().parent / "scenarios" / "v2_controlled_scenarios.json"


def _load_scenarios() -> list[dict]:
    data = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    return list(data["scenarios"])


def _scenario_by_id(scenario_id: str) -> dict:
    return next(item for item in _load_scenarios() if item["scenario_id"] == scenario_id)



class ExperimentalTraceabilityEngineTests(TestCase):
    """Unit and engine-level verification of experimental traceability v2 without real AWS calls."""







    def test_10_recommender_behavior_unchanged_and_haiku45_sonnet55_pricing_and_capabilities(self) -> None:
        for model_id, expected_in, expected_out in (
            ("us.anthropic.claude-haiku-4-5-20251001-v1:0", 1.1, 5.5),
            ("global.anthropic.claude-haiku-4-5-20251001-v1:0", 1.0, 5.0),
            ("us.anthropic.claude-sonnet-5-5", 2.2, 11.0),
            ("global.anthropic.claude-sonnet-5-5", 2.0, 10.0),
        ):
            with self.subTest(model_id=model_id):
                caps = describe_model_capabilities(model_id)
                self.assertEqual(caps["inference_mode"], "cross_region_inference_profile")
                # Claude Haiku 4.5 rejects outputConfig.effort; Haiku 5.5 is the first Haiku that accepts it.
                self.assertEqual(caps["supports_effort"], "haiku-4-5" not in model_id)
                self.assertTrue(caps["supports_temperature"])
                self.assertTrue(caps["supports_json_schema_output_format"])

                rate = lookup_pricing_rate(model_id, "us-east-1", "cross_region_inference_profile")
                self.assertIsNotNone(rate)
                assert rate is not None
                self.assertEqual(rate["input_per_1m"], expected_in)
                self.assertEqual(rate["output_per_1m"], expected_out)

                cost = calculate_cost_estimate(
                    {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "usage_status": "measured"},
                    model_id=model_id,
                    region="us-east-1",
                    inference_mode="cross_region_inference_profile",
                )
                self.assertEqual(cost["status"], "calculated")
                self.assertEqual(cost["estimated_cost_usd"], round(expected_in + expected_out, 6))



class ExperimentalTraceabilityApiTests(IsolatedAsyncioTestCase):
    """API, storage, privacy/security redaction, historical compatibility, and production gating tests."""

    async def asyncSetUp(self) -> None:
        self.diagnostic = SyntheticSession(ACCOUNT)
        self.model = SyntheticRuntime(ACCOUNT_INFERENCE)
        self.store = MemoryStore()
        self.report = archived_fixture()
        archive(self.store, self.report)
        self.scan_id = self.report["scan_id"]
        factory = synthetic_factory(
            {
                "qa-principal": self.diagnostic,
                "qa-inferencia": self.model,
            }
        )
        patcher = patch.object(main, "create_session", side_effect=factory)
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)

    async def _make_client(self, *, local_lab: bool, operations=None) -> AsyncClient:
        app = create_app(
            operations=operations,
            store=self.store,
            recommendation_model_id=MODEL,
            inference_profile="qa-inferencia",
            inference_region=REGION,
            local_profiles=True,
            local_lab=local_lab,
        )
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=ORIGIN)
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_07_historical_experiment_compatibility_without_overwriting_db(self) -> None:
        historical_record = {
            "experiment_id": "exp_4dfb6fce70b4",
            "created_at": "2026-12-05T18:00:00Z",
            "mode": "invoke",
            "status": "completed",
            "source_type": "stored_scan",
            "scan_id": self.scan_id,
            "account_id": ACCOUNT,
            "scenario_id": None,
            "model_id": MODEL,
            "region": REGION,
            "inference_mode": "on_demand",
            "versions": {"corpus_version": "0.6", "prompt_version": "1.0", "schema_version": "0.1"},
            "usage": {"input_tokens": 512, "output_tokens": 128},
            "usage_status": "measured",
            "items": [],
            "recommendations_count": 0,
            "no_recommendations_reason": "Sin hallazgos materiales.",
            "limitations": [],
        }
        self.store.save_experiment(historical_record)
        before_snapshot = deepcopy(self.store.get_experiment("exp_4dfb6fce70b4"))

        client = await self._make_client(local_lab=True)
        detail_resp = await client.get(f"{PREFIX}/lab/experiments/exp_4dfb6fce70b4")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertFalse(detail_resp.json()["has_execution_trace"])
        self.assertFalse(detail_resp.json()["experimental_capture_enabled"])

        ana_resp = await client.get(f"{PREFIX}/lab/experiments/exp_4dfb6fce70b4/analysis-export")
        self.assertEqual(ana_resp.status_code, 200, ana_resp.text)
        bundle = ana_resp.json()
        self.assertEqual(bundle["export_version"], "archived-experiment-v1")
        self.assertTrue(bundle["historical"])
        self.assertEqual(bundle["experiment"]["experiment_id"], "exp_4dfb6fce70b4")
        self.assertEqual(bundle["experiment"]["status"], "completed")
        self.assertEqual(bundle["experiment"]["versions"]["corpus_version"], "0.6")

        # Storage record must remain untouched (no overwrite)
        after_snapshot = self.store.get_experiment("exp_4dfb6fce70b4")
        self.assertEqual(after_snapshot, before_snapshot)

    async def test_10b_lab_catalog_includes_haiku45_and_sonnet55_preserving_default_model_first(self) -> None:
        app = create_app(store=self.store, local_profiles=True, local_lab=True)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=ORIGIN) as client:
            cat_resp = await client.get(f"{PREFIX}/lab/catalog")
            self.assertEqual(cat_resp.status_code, 200)
            models_list = cat_resp.json()["models"]
            self.assertGreater(len(models_list), 0)
            # First default model must remain untouched
            self.assertEqual(models_list[0]["model_id"], "us.anthropic.claude-sonnet-4-20250514-v1:0")

            by_id = {m["model_id"]: m for m in models_list}
            for mid in (
                "us.anthropic.claude-haiku-4-5-20251001-v1:0",
                "global.anthropic.claude-haiku-4-5-20251001-v1:0",
                "us.anthropic.claude-sonnet-5-5",
                "global.anthropic.claude-sonnet-5-5",
            ):
                self.assertIn(mid, by_id)
                self.assertTrue(by_id[mid]["has_pricing"])
                self.assertEqual(by_id[mid]["capabilities"]["supports_effort"], "haiku-4-5" not in mid)
                self.assertIn("us-east-1", by_id[mid]["pricing_by_region"])


if __name__ == "__main__":
    import unittest

    unittest.main()
