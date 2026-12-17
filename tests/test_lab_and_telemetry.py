"""Independent tests for R10-R15: provenance, V2 reuse, local lab, telemetry, pricing, export, and Converse compatibility."""

from __future__ import annotations

import csv
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase, skip
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

import backend.main as main
from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from backend.recommendations.evidence_adapter import adapt_e6_report, is_skipped_by_config
from backend.recommendations.inference import (
    ConverseResult,
    DiagnosticProvenance,
    InferenceConfig,
    OperationError,
    _inference_client_config,
    check_model_availability,
    invoke_converse,
    is_pseudonymized_account_ref,
    validate_diagnostic_provenance,
)
from backend.recommendations.telemetry import (
    EXPORT_CSV_COLUMNS,
    AttemptTelemetry,
    ExperimentLimits,
    aggregate_attempt_telemetry,
    calculate_cost_estimate,
    check_estimated_budget,
    estimate_pre_invocation_cost,
    export_experiments_csv,
    export_experiments_json,
    load_pricing_catalog,
    sanitize_experiment_for_export,
)
from test_assessment import ACCOUNT, REGION
from test_e6_evidence import fixture_scan
from test_integration_api import ACCOUNT_B, ORIGIN, PREFIX, SyntheticSession, synthetic_factory
from test_recommendations_api import (
    ACCOUNT_INFERENCE,
    MODEL,
    SyntheticRuntime,
    _extract_case,
    _valid_response_for_prompt,
    archive,
    archived_fixture,
)


SCENARIOS_PATH = Path(__file__).resolve().parent / "scenarios" / "v2_controlled_scenarios.json"
ARTIFACTS_DIR = Path(__file__).resolve().parent.parent / "recommendations" / "artifacts"


class _FakeSTSClient:
    def __init__(self, account_id: str, arn: str) -> None:
        self._account_id = account_id
        self._arn = arn

    def get_caller_identity(self) -> dict[str, str]:
        return {"Account": self._account_id, "Arn": self._arn}


class _FakeBedrockControlClient:
    def get_foundation_model(self, modelIdentifier: str) -> dict[str, object]:
        return {
            "modelDetails": {
                "modelId": modelIdentifier,
                "modelLifecycle": {"status": "ACTIVE"},
                "inferenceTypesSupported": ["ON_DEMAND"],
            }
        }

    def get_inference_profile(self, inferenceProfileIdentifier: str) -> dict[str, object]:
        return {
            "inferenceProfileId": inferenceProfileIdentifier,
            "status": "ACTIVE",
            "type": "SYSTEM_DEFINED",
        }


class _FakeBedrockRuntimeClient:
    def __init__(self, responses: list[dict[str, object]] | None = None) -> None:
        self.requests: list[dict[str, object]] = []
        self._responses = list(responses or [])

    def converse(self, **kwargs: object) -> dict[str, object]:
        self.requests.append(kwargs)
        if self._responses:
            return self._responses.pop(0)
        return {
            "stopReason": "end_turn",
            "usage": {"inputTokens": 120, "outputTokens": 40, "totalTokens": 160},
            "output": {"message": {"role": "assistant", "content": [{"text": "{}"}]}},
        }


class _FakeAwsSession:
    def __init__(
        self,
        *,
        region: str,
        account_id: str,
        arn: str,
        runtime: _FakeBedrockRuntimeClient | None = None,
    ) -> None:
        self.region_name = region
        self._sts = _FakeSTSClient(account_id, arn)
        self._control = _FakeBedrockControlClient()
        self._runtime = runtime or _FakeBedrockRuntimeClient()

    def get_available_regions(self, service: str, partition_name: str = "aws") -> list[str]:
        return ["us-east-1", "us-west-2", "eu-west-1"]

    def client(self, service: str, **_kwargs: object) -> object:
        if service == "sts":
            return self._sts
        if service == "bedrock":
            return self._control
        if service == "bedrock-runtime":
            return self._runtime
        raise AssertionError(f"Servicio inesperado en prueba: {service}")


def _load_scenarios() -> list[dict]:
    data = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    return list(data["scenarios"])


def _build_valid_llm_json(report: dict) -> str:
    prepared = prepare_recommendation_case(report)
    case = prepared.built_prompt.case_payload
    knowledge = case["knowledge"][0]
    fact = next(
        f
        for f in case["facts"]
        if f["measurement_id"] in knowledge["measurement_ids"]
        and any(s in knowledge["scope_refs"] for s in f["scope_refs"])
        and f["evidence_refs"]
    )
    rec_type = (
        "EVIDENCE_CHECK"
        if fact["status"] in ("NOT_MEASURED", "PARTIALLY_MEASURED")
        else "CONDITIONAL_IMPROVEMENT"
    )
    return json.dumps(
        {
            "recommendations": [
                {
                    "type": rec_type,
                    "title": "Revisar configuración observada",
                    "finding_refs": [fact["finding_ref"]],
                    "evidence_refs": fact["evidence_refs"][:1],
                    "knowledge_ids": [knowledge["id"]],
                    "rationale": "La evidencia observada respalda revisar este control.",
                    "action": "Aplicar la práctica recomendada sobre el recurso evaluado.",
                    "alternatives": [
                        {
                            "action": "Mantener control compensatorio",
                            "condition": "Si aplica restricción operacional",
                            "tradeoff": "Mayor seguimiento manual",
                        }
                    ],
                    "prerequisites": ["Validar alcance de consumers"],
                    "tradeoffs": ["Ajuste operativo controlado"],
                    "missing_context": [],
                    "priority": "MEDIUM",
                    "evidence_confidence": "LIMITED" if rec_type == "EVIDENCE_CHECK" else "HIGH",
                    "validation_steps": ["Confirmar estado en el próximo diagnóstico"],
                }
            ],
            "limitations": [],
            "no_recommendations_reason": "",
        },
        ensure_ascii=False,
    )


class R10IdentityCliAndProvenanceTests(TestCase):
    """R10: CLI provenance propagation, same-account local distinct identity, and pseudonymized E6 rejection."""


    def test_same_account_local_allows_distinct_identity_and_blocks_same_or_readonly_role(self) -> None:
        acct = "111122223333"
        diag_arn = f"arn:aws:sts::{acct}:assumed-role/DataLensReadOnlyRole/diag-1"
        other_diag_arn = f"arn:aws:sts::{acct}:assumed-role/TeamAuditRole/diag-1"
        cfg_same_allowed = InferenceConfig(
            profile="local-tester",
            region="us-east-1",
            model_id="us.anthropic.claude-sonnet-4-20250514-v1:0",
            allow_same_account_local=True,
        )

        # 1) Same account + allow_same_account_local=True + distinct principal -> ALLOWED
        distinct_runtime = _FakeBedrockRuntimeClient()
        distinct_session = _FakeAwsSession(
            region="us-east-1",
            account_id=acct,
            arn=f"arn:aws:iam::{acct}:user/local-llm-tester",
            runtime=distinct_runtime,
        )
        res = invoke_converse(
            cfg_same_allowed,
            evaluated_account=acct,
            system_prompt="sys",
            user_prompt="usr",
            diagnostic_identity_arn=diag_arn,
            session_factory=lambda _s: distinct_session,
        )
        self.assertEqual(res.stop_reason, "end_turn")
        self.assertEqual(len(distinct_runtime.requests), 1)

        # 2) Same account + same canonical principal (different STS session name) -> BLOCKED
        same_role_session = _FakeAwsSession(
            region="us-east-1",
            account_id=acct,
            arn=f"arn:aws:sts::{acct}:assumed-role/TeamAuditRole/diag-2",
        )
        with self.assertRaises(OperationError) as ctx_conflict:
            invoke_converse(
                cfg_same_allowed,
                evaluated_account=acct,
                system_prompt="sys",
                user_prompt="usr",
                diagnostic_identity_arn=other_diag_arn,
                session_factory=lambda _s: same_role_session,
            )
        self.assertEqual(ctx_conflict.exception.code, "InferenceIdentityConflict")
        self.assertEqual(ctx_conflict.exception.status, 409)

        # 3) Inference using DataLensReadOnlyRole -> BLOCKED even with allow_same_account_local=True
        readonly_session = _FakeAwsSession(
            region="us-east-1",
            account_id=acct,
            arn=f"arn:aws:sts::{acct}:assumed-role/DataLensReadOnlyRole/other-session",
        )
        with self.assertRaises(OperationError) as ctx_readonly:
            invoke_converse(
                cfg_same_allowed,
                evaluated_account=acct,
                system_prompt="sys",
                user_prompt="usr",
                diagnostic_identity_arn=other_diag_arn,
                session_factory=lambda _s: readonly_session,
            )
        self.assertEqual(ctx_readonly.exception.code, "InferenceDiagnosticRoleForbidden")
        self.assertEqual(ctx_readonly.exception.status, 403)





class R13TelemetryPricingAndLimitsTests(TestCase):
    """R13: attempt accumulation, unknown metrics, Bedrock pricing catalog, and ExperimentLimits."""



    def test_pricing_calculation_with_cache_and_not_calculated_for_unlisted(self) -> None:
        catalog = load_pricing_catalog()
        self.assertEqual(catalog["pricing_version"], "1.0")
        self.assertEqual(catalog["currency"], "USD")

        estimate = calculate_cost_estimate(
            {
                "input_tokens": 1_000_000,
                "output_tokens": 100_000,
                "cache_read_input_tokens": 500_000,
                "cache_write_input_tokens": 200_000,
                "usage_status": "measured",
            },
            model_id="us.anthropic.claude-sonnet-4-20250514-v1:0",
            region="us-east-1",
            inference_mode="cross_region_inference_profile",
        )
        self.assertEqual(estimate["status"], "calculated")
        self.assertEqual(estimate["currency"], "USD")
        self.assertEqual(estimate["effective_date"], catalog["effective_date"])
        self.assertEqual(estimate["source_url"], catalog["source_url"])
        self.assertIn("no garantiza", estimate["disclaimer"])
        # 3.0 + 1.5 + 0.15 + 0.75 = 5.4
        self.assertEqual(estimate["input_cost_usd"], 3.0)
        self.assertEqual(estimate["output_cost_usd"], 1.5)
        self.assertEqual(estimate["cache_read_cost_usd"], 0.15)
        self.assertEqual(estimate["cache_write_cost_usd"], 0.75)
        self.assertEqual(estimate["estimated_cost_usd"], 5.4)

        unlisted = calculate_cost_estimate(
            {"input_tokens": 1000, "output_tokens": 200, "usage_status": "measured"},
            model_id="custom.unlisted-model-v1:0",
            region="sa-east-1",
            inference_mode="on_demand",
        )
        self.assertEqual(unlisted["status"], "not_calculated")
        self.assertIsNone(unlisted["estimated_cost_usd"])
        self.assertEqual(unlisted["currency"], "USD")
        self.assertTrue(unlisted["disclaimer"])



class R15CompatibilityOmissionAndMinimizationTests(TestCase):
    """R15: Converse parameter compatibility, skipped_by_config handling, and payload minimization."""

    def test_converse_effort_rejected_on_unsupported_model_and_omits_temperature_on_supported(self) -> None:
        acct_eval = "111122223333"
        acct_inf = "444455556666"

        for unsupported_model in ("amazon.nova-lite-v1:0", "anthropic.claude-3-5-haiku-20241022-v1:0"):
            with self.subTest(model=unsupported_model):
                runtime = _FakeBedrockRuntimeClient()
                session = _FakeAwsSession(
                    region="us-east-1",
                    account_id=acct_inf,
                    arn=f"arn:aws:iam::{acct_inf}:user/inf",
                    runtime=runtime,
                )
                cfg = InferenceConfig(
                    profile="inf",
                    region="us-east-1",
                    model_id=unsupported_model,
                    effort="high",
                )
                with self.assertRaises(OperationError) as ctx:
                    invoke_converse(
                        cfg,
                        evaluated_account=acct_eval,
                        system_prompt="sys",
                        user_prompt="usr",
                        session_factory=lambda _s: session,
                    )
                self.assertEqual(ctx.exception.code, "IncompatibleInferenceParameter")
                self.assertEqual(ctx.exception.status, 422)
                self.assertEqual(runtime.requests, [])

        # Compatible model with both effort and temperature -> omits temperature from inferenceConfig
        runtime_ok = _FakeBedrockRuntimeClient()
        session_ok = _FakeAwsSession(
            region="us-east-1",
            account_id=acct_inf,
            arn=f"arn:aws:iam::{acct_inf}:user/inf",
            runtime=runtime_ok,
        )
        cfg_ok = InferenceConfig(
            profile="inf",
            region="us-east-1",
            # Documented effort-capable model (Sonnet 4 rejects outputConfig.effort).
            model_id="us.anthropic.claude-sonnet-5-5",
            effort="high",
            temperature=0.7,
        )
        invoke_converse(
            cfg_ok,
            evaluated_account=acct_eval,
            system_prompt="sys",
            user_prompt="usr",
            session_factory=lambda _s: session_ok,
        )
        self.assertEqual(len(runtime_ok.requests), 1)
        sent = runtime_ok.requests[0]
        self.assertEqual(sent["outputConfig"]["effort"], "high")
        self.assertNotIn("temperature", sent["inferenceConfig"])

    def test_skipped_by_config_queries_are_not_treated_as_access_denied_or_confirmed_gaps(self) -> None:
        report, _ = fixture_scan("MANAGED")
        cum_m = next(m for m in report["measurements"] if m["measurement_id"] == "CUM-01")
        cum_m["status"] = "NOT_MEASURED"
        cum_m["reason_codes"] = ["SKIPPED_BY_CONFIG"]
        for idx, unit in enumerate(cum_m["units"]):
            unit["status"] = "NOT_MEASURED"
            unit["reason_codes"] = ["SKIPPED_BY_CONFIG"] if idx == 0 else ["OPT_IN_NOT_ENABLED"]
            for ind in unit.get("indicators") or []:
                ind["status"] = "NOT_MEASURED"
                ind["value"] = None
                ind["numerator"] = None
                ind["denominator"] = None
                ind["reason_codes"] = ["OPT_IN_NOT_ENABLED"]

        adapted = adapt_e6_report(report)
        cum_facts = [f for f in adapted.payload["facts"] if f["measurement_id"] == "CUM-01"]
        self.assertTrue(cum_facts)
        for cum_fact in cum_facts:
            self.assertEqual(cum_fact.get("omission_reason"), "skipped_by_config")
        self.assertIn("SKIPPED_BY_CONFIG", cum_facts[0]["reason_codes"])

        # Contrast: ACCESS_DENIED on CUM-01 is NOT treated as skipped_by_config
        denied_report = deepcopy(report)
        denied_cum = next(m for m in denied_report["measurements"] if m["measurement_id"] == "CUM-01")
        denied_cum["reason_codes"] = ["ACCESS_DENIED"]
        for unit in denied_cum["units"]:
            unit["reason_codes"] = ["ACCESS_DENIED"]
            for ind in unit.get("indicators") or []:
                ind["reason_codes"] = ["ACCESS_DENIED"]
        adapted_denied = adapt_e6_report(denied_report)
        for f in adapted_denied.payload["facts"]:
            if f["measurement_id"] == "CUM-01":
                self.assertNotIn("omission_reason", f)

    def test_payload_minimization_omits_redundant_empty_fields_preserving_refs_and_significant_nulls(self) -> None:
        report, _ = fixture_scan("MANAGED")
        report["resources"][0]["region"] = None
        first_unit = report["measurements"][0]["units"][0]
        first_unit["coverage"] = {}
        first_unit["observed_at"] = None
        first_unit["indicators"][0]["unit"] = None
        first_unit["indicators"][0]["coverage"] = {}
        first_unit["indicators"][0]["observed_at"] = None
        first_unit["indicators"][0]["numerator"] = None
        first_unit["indicators"][0]["denominator"] = None
        first_unit["indicators"][0]["value"] = None
        report["evidence"][0]["error_code"] = None
        report["evidence"][0]["queried_at"] = None
        report["evidence"][0]["pagination_complete"] = None
        report["evidence"][0]["sample_size"] = None
        report["evidence"][0]["coverage"] = {}

        adapted = adapt_e6_report(report)
        res0 = adapted.payload["resources"][0]
        self.assertNotIn("region", res0)
        self.assertTrue(res0["resource_ref"].startswith("R-"))

        fact0 = adapted.payload["facts"][0]
        self.assertNotIn("coverage", fact0)
        self.assertNotIn("observed_at", fact0)
        self.assertTrue(fact0["finding_ref"].startswith("F-"))
        self.assertTrue(fact0["unit_ref"].startswith("U-"))

        ind0 = fact0["values"]["indicators"][0]
        self.assertNotIn("unit", ind0)
        self.assertNotIn("coverage", ind0)
        self.assertNotIn("observed_at", ind0)
        # Significant nulls are preserved
        self.assertIn("numerator", ind0)
        self.assertIsNone(ind0["numerator"])
        self.assertIn("denominator", ind0)
        self.assertIsNone(ind0["denominator"])
        self.assertIn("value", ind0)
        self.assertIsNone(ind0["value"])

        ev0 = adapted.payload["evidence"][0]
        self.assertTrue(ev0["evidence_ref"].startswith("E-"))
        for omitted_key in ("error_code", "queried_at", "pagination_complete", "sample_size", "coverage"):
            self.assertNotIn(omitted_key, ev0)




class RegressionFixesTests(TestCase):
    """Targeted regression tests for Findings 1-4 (budget, rejected telemetry, provenance, omitted queries)."""






    def test_hallazgo_3_provenance_categories_arn_coherence_and_same_account_operator_declared(self) -> None:
        acct = "111122223333"
        other_acct = "999988887777"

        for src in ("live_connection", "stored_scan", "synthetic_scenario"):
            prov = DiagnosticProvenance(acct if src != "synthetic_scenario" else None, None, src, True)
            self.assertEqual(prov.provenance_category, "synthetic" if src == "synthetic_scenario" else "verified")

        prov_op = DiagnosticProvenance(
            acct,
            f"arn:aws:sts::{acct}:assumed-role/DataLensReadOnlyRole/diag-1",
            "operator_declared",
            True,
        )
        self.assertEqual(prov_op.provenance_category, "operator_declared")

        prov_hist = DiagnosticProvenance(None, None, "unverified_historical", False)
        self.assertEqual(prov_hist.provenance_category, "historical_unverified")

        imported = DiagnosticProvenance(None, None, "historical_import", False)
        with self.assertRaises(OperationError) as ctx_import_default:
            validate_diagnostic_provenance(imported, None, None)
        self.assertEqual(ctx_import_default.exception.code, "DiagnosticProvenanceUnverified")
        self.assertEqual(validate_diagnostic_provenance(
            imported, "900000000000", None, allow_unverified_import=True), (None, None))
        self.assertEqual(imported.provenance_category, "historical_unverified")

        # ARN with different account from evaluated_account -> DiagnosticProvenanceInconsistent
        with self.assertRaises(OperationError) as ctx_mismatch:
            validate_diagnostic_provenance(
                DiagnosticProvenance(
                    evaluated_account=acct,
                    diagnostic_identity_arn=f"arn:aws:sts::{other_acct}:assumed-role/DataLensReadOnlyRole/diag-1",
                    provenance_source="stored_scan",
                    verified=True,
                ),
                acct,
                None,
            )
        self.assertEqual(ctx_mismatch.exception.code, "DiagnosticProvenanceInconsistent")
        self.assertIn(ctx_mismatch.exception.status, {409, 422})

        # Malformed ARN -> 422 DiagnosticProvenanceInconsistent
        with self.assertRaises(OperationError) as ctx_malformed:
            validate_diagnostic_provenance(
                DiagnosticProvenance(
                    evaluated_account=acct,
                    diagnostic_identity_arn="not-an-arn",
                    provenance_source="stored_scan",
                    verified=True,
                ),
                acct,
                None,
            )
        self.assertEqual(ctx_malformed.exception.code, "DiagnosticProvenanceInconsistent")
        self.assertEqual(ctx_malformed.exception.status, 422)

        # Same account with two distinct identities and operator_declared provenance succeeds
        runtime = _FakeBedrockRuntimeClient()
        session = _FakeAwsSession(
            region="us-east-1",
            account_id=acct,
            arn=f"arn:aws:iam::{acct}:user/local-llm-tester",
            runtime=runtime,
        )
        cfg_same = InferenceConfig(
            profile="local-tester",
            region="us-east-1",
            model_id="us.anthropic.claude-sonnet-4-20250514-v1:0",
            allow_same_account_local=True,
        )
        res = invoke_converse(
            cfg_same,
            evaluated_account=acct,
            system_prompt="sys",
            user_prompt="usr",
            diagnostic_identity_arn=prov_op.diagnostic_identity_arn,
            provenance=prov_op,
            session_factory=lambda _s: session,
        )
        self.assertEqual(res.stop_reason, "end_turn")
        self.assertEqual(len(runtime.requests), 1)

    def test_hallazgo_4_probe_opt_in_omitted_operations_and_not_authorized_vs_access_denied(self) -> None:
        from backend.assessment.aws_reader import Reader
        from backend.assessment.e6_model import Probe, Scan

        # 1) Probe.api with opt_in=False registers omitted_operations without inventing AWS calls
        fake_session = _FakeAwsSession(
            region=REGION,
            account_id=ACCOUNT,
            arn=f"arn:aws:sts::{ACCOUNT}:assumed-role/DataLensReadOnlyRole/diag",
        )
        reader = Reader(fake_session, main.CLIENT_CONFIG)
        reader.opt_in = False
        scan = Scan({"region": REGION, "identity": {"account_id": ACCOUNT}, "scan_id": "scan-optin"}, {"CUM-01"}, 30, reader)
        kb_ref = scan.resource(
            "knowledge_base",
            "bedrock-agent",
            "KB12345678",
            arn=f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/KB12345678",
            region=REGION,
            account=ACCOUNT,
        )
        probe = Probe(scan, [kb_ref])
        value, issue = probe.api("macie2", "get_macie_session", region=REGION)
        self.assertIsNone(value)
        self.assertEqual(issue, "NOT_AUTHORIZED")
        self.assertEqual(reader.evidence, [])
        probe.add("macie_available", None, issue=issue)
        probe.unit("CUM-01", {"macie": None})
        scan_result = scan.result()
        self.assertIn(
            {
                "service": "macie2",
                "operation": "get_macie_session",
                "region": REGION,
                "reason": "OPT_IN_DISABLED",
                "executed": False,
            },
            scan_result.get("omitted_operations") or [],
        )
        self.assertEqual([ev for ev in scan_result["evidence"] if ev.get("service") == "macie2"], [])

        # 2) Full E6 scan with opt_in=False does not invent macie2 evidence and projects skipped_by_config
        report_optin_off, session_off = fixture_scan("MANAGED", opt_in=False)
        self.assertEqual([c for c in session_off.calls if c[0] == "macie2"], [])
        self.assertEqual([ev for ev in report_optin_off["evidence"] if ev.get("service") == "macie2"], [])
        self.assertTrue(
            any(
                op.get("service") == "macie2"
                and op.get("operation") == "get_macie_session"
                and op.get("reason") == "OPT_IN_DISABLED"
                and op.get("executed") is False
                for op in (report_optin_off.get("omitted_operations") or [])
            )
        )

        cum_meas = next(m for m in report_optin_off["measurements"] if m["measurement_id"] == "CUM-01")
        not_auth_units = [u for u in cum_meas["units"] if "NOT_AUTHORIZED" in (u.get("reason_codes") or [])]
        self.assertTrue(not_auth_units)
        for u in not_auth_units:
            self.assertTrue(is_skipped_by_config(u))

        # Make all CUM-01 units NOT_AUTHORIZED (opt-in disabled) vs ACCESS_DENIED
        optin_only_report = deepcopy(report_optin_off)
        cum_opt = next(m for m in optin_only_report["measurements"] if m["measurement_id"] == "CUM-01")
        cum_opt["units"] = deepcopy(not_auth_units)
        adapted_opt = adapt_e6_report(optin_only_report)
        cum_facts_opt = [f for f in adapted_opt.payload["facts"] if f["measurement_id"] == "CUM-01"]
        self.assertTrue(cum_facts_opt)
        self.assertEqual(cum_facts_opt[0].get("omission_reason"), "skipped_by_config")
        self.assertIn(
            {"service": "macie2", "operation": "get_macie_session", "reason": "OPT_IN_DISABLED", "executed": False},
            adapted_opt.payload.get("omitted_operations") or [],
        )

        # Historical compatibility: NOT_AUTHORIZED without omitted_operations is still recognized as skipped_by_config
        hist_report = deepcopy(optin_only_report)
        hist_report.pop("omitted_operations", None)
        hist_cum = next(m for m in hist_report["measurements"] if m["measurement_id"] == "CUM-01")
        self.assertTrue(is_skipped_by_config(hist_cum["units"][0]))
        adapted_hist = adapt_e6_report(hist_report)
        self.assertEqual(
            next(f for f in adapted_hist.payload["facts"] if f["measurement_id"] == "CUM-01").get("omission_reason"),
            "skipped_by_config",
        )

        # Contrast: ACCESS_DENIED (AWS rejection) is NOT skipped_by_config
        denied_report = deepcopy(optin_only_report)
        denied_report.pop("omitted_operations", None)
        denied_cum = next(m for m in denied_report["measurements"] if m["measurement_id"] == "CUM-01")
        for u in denied_cum["units"]:
            u["reason_codes"] = ["ACCESS_DENIED"]
            for ind in u.get("indicators") or []:
                ind["reason_codes"] = ["ACCESS_DENIED"]
        self.assertFalse(is_skipped_by_config(denied_cum["units"][0]))
        adapted_denied = adapt_e6_report(denied_report)
        self.assertNotIn(
            "omission_reason",
            next(f for f in adapted_denied.payload["facts"] if f["measurement_id"] == "CUM-01"),
        )


class TemporaryInferenceSessionTests(IsolatedAsyncioTestCase):
    """Tests for in-memory temporary AWS credentials exclusive for Bedrock inference in the local lab."""

    async def test_temporary_session_lifecycle_same_account_preflight_invoke_purge_and_no_leakage(self) -> None:
        secret_ak = "ASIAIOSFODNN7EXAMPLE"
        secret_sk = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
        secret_tok = "IQoJb3JpZ2luX2VjEtempSessionTokenSecretValue1234567890"
        acct_same = "111122223333"
        inf_arn = f"arn:aws:sts::{acct_same}:assumed-role/BedrockInferenceRole/temp-sess"
        diag_arn = f"arn:aws:sts::{acct_same}:assumed-role/DataLensReadOnlyRole/diag-sess"
        readonly_arn = f"arn:aws:sts::{acct_same}:assumed-role/DataLensReadOnlyRole/forbidden"

        expected_text = json.dumps(
            {
                "recommendations": [],
                "no_recommendations_reason": "Prueba controlada de sesion temporal sin oportunidades materiales.",
                "limitations": [],
            },
            ensure_ascii=False,
        )
        store = MemoryStore()

        class _TempOps:
            def __init__(self) -> None:
                self.seen_temp_creds: list[Any] = []

            def local_profiles(self) -> list[str]:
                return []

            def recommend_converse(
                self,
                inference,
                evaluated_account,
                model_id,
                system_prompt,
                user_prompt,
                *,
                diagnostic_identity_arn=None,
                output_schema=None,
                provenance=None,
                temporary_credentials=None,
            ):
                self.seen_temp_creds.append(temporary_credentials)
                return ConverseResult(
                    text=expected_text,
                    input_tokens=420,
                    output_tokens=180,
                    total_tokens=600,
                    stop_reason="end_turn",
                    model_id=model_id,
                    latency_ms=42,
                    region=inference.region,
                    inference_mode="cross_region_inference_profile",
                )

        ops = _TempOps()
        app = create_app(operations=ops, store=store, local_lab=True, local_profiles=True)
        transport = ASGITransport(app=app, client=("127.0.0.1", 50000))
        headers = {"Content-Type": "application/json"}

        # 1) DataLensReadOnlyRole is rejected immediately on temporary session verification
        readonly_session = _FakeAwsSession(
            region="us-east-1",
            account_id=acct_same,
            arn=readonly_arn,
        )
        with patch('backend.main.temporary_session', return_value=readonly_session):
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8830") as client:
                r_bad = await client.post(
                    "/api/v1/lab/inference-sessions/temporary",
                    json={
                        "access_key_id": secret_ak,
                        "secret_access_key": secret_sk,
                        "session_token": secret_tok,
                        "region": "us-east-1",
                    },
                )
                self.assertEqual(r_bad.status_code, 403)
                self.assertEqual(r_bad.json()["error"]["code"], "InferenceDiagnosticRoleForbidden")

        # 2) Valid independent temporary inference identity verifies via STS and stays in memory only
        inf_session = _FakeAwsSession(
            region="us-east-1",
            account_id=acct_same,
            arn=inf_arn,
            runtime=_FakeBedrockRuntimeClient(
                responses=[
                    {
                        "output": {"message": {"role": "assistant", "content": [{"text": expected_text}]}},
                        "stopReason": "end_turn",
                        "usage": {"inputTokens": 420, "outputTokens": 180, "totalTokens": 600},
                    }
                ]
            ),
        )
        with patch('backend.main.temporary_session', return_value=inf_session):
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8830") as client:
                r_create = await client.post(
                    "/api/v1/lab/inference-sessions/temporary",
                    json={
                        "access_key_id": secret_ak,
                        "secret_access_key": secret_sk,
                        "session_token": secret_tok,
                        "region": "us-east-1",
                        "alias": "Sesion Bedrock Temporal",
                    },
                )
                self.assertEqual(r_create.status_code, 201, r_create.text)
                created = r_create.json()
                sess_id = created["id"]
                self.assertEqual(created["account_id"], acct_same)
                self.assertEqual(created["identity_arn"], inf_arn)
                self.assertNotIn(secret_ak, json.dumps(created))
                self.assertNotIn(secret_sk, json.dumps(created))
                self.assertNotIn(secret_tok, json.dumps(created))

                # Must NOT be persisted in store connections
                self.assertEqual(store.list_connections(), [])

                # 3) Preflight in same account with distinct diagnostic principal succeeds
                r_pre = await client.post(
                    "/api/v1/lab/preflight",
                    json={
                        "inference": {
                            "credential_source": "temporary",
                            "temporary_session_id": sess_id,
                            "region": "us-east-1",
                            "model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
                            "allow_same_account_local": True,
                        },
                        "evaluated_account_id": acct_same,
                        "diagnostic_identity_arn": diag_arn,
                    },
                )
                self.assertEqual(r_pre.status_code, 200, r_pre.text)
                self.assertTrue(r_pre.json()["available"])

                # Same account with SAME principal must be blocked (409)
                r_same = await client.post(
                    "/api/v1/lab/preflight",
                    json={
                        "inference": {
                            "credential_source": "temporary",
                            "temporary_session_id": sess_id,
                            "region": "us-east-1",
                            "model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
                            "allow_same_account_local": True,
                        },
                        "evaluated_account_id": acct_same,
                        "diagnostic_identity_arn": inf_arn,
                    },
                )
                self.assertEqual(r_same.status_code, 409)
                self.assertEqual(r_same.json()["error"]["code"], "InferenceIdentityConflict")

                # 4) Corpus invoke is no longer registered. The verified temporary identity
                # remains available for preflight and is not used for any inference call.
                r_inv = await client.post(
                    "/api/v1/lab/invoke",
                    json={
                        "source_type": "synthetic_scenario",
                        "scenario_id": "V2-07-INGESTION-FAILURES-NO-ALARMS",
                        "inference": {
                            "credential_source": "temporary",
                            "temporary_session_id": sess_id,
                            "region": "us-east-1",
                            "model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
                            "allow_same_account_local": True,
                        },
                        "evaluated_account_id": acct_same,
                        "diagnostic_identity_arn": diag_arn,
                        "confirm": True,
                    },
                )
                self.assertEqual(r_inv.status_code, 404, r_inv.text)
                self.assertEqual(ops.seen_temp_creds, [])

                # 5) Disconnect deletes credentials immediately from memory.
                r_del = await client.request(
                    "DELETE",
                    f"/api/v1/lab/inference-sessions/temporary/{sess_id}",
                    headers=headers,
                    content="{}",
                )
                self.assertEqual(r_del.status_code, 200)
                self.assertTrue(r_del.json()["deleted"])

                r_after = await client.post(
                    "/api/v1/lab/preflight",
                    json={
                        "inference": {
                            "credential_source": "temporary",
                            "temporary_session_id": sess_id,
                            "region": "us-east-1",
                            "model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
                        },
                    },
                )
                self.assertEqual(r_after.status_code, 401)
                self.assertEqual(r_after.json()["error"]["code"], "InferenceCredentialsUnavailable")

        # 6) Auto-purge when temporary credentials expire on preflight
        class _ExpiredSts:
            def get_caller_identity(self):
                from botocore.exceptions import ClientError

                raise ClientError(
                    {"Error": {"Code": "ExpiredTokenException", "Message": "Token expired"}},
                    "GetCallerIdentity",
                )

        expired_sts = _ExpiredSts()
        expired_session = _FakeAwsSession(region="us-east-1", account_id=acct_same, arn=inf_arn)
        expired_session.client = lambda service, **_kw: expired_sts

        with patch('backend.main.temporary_session', return_value=inf_session):
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8830") as client:
                r_create2 = await client.post(
                    "/api/v1/lab/inference-sessions/temporary",
                    json={
                        "access_key_id": secret_ak,
                        "secret_access_key": secret_sk,
                        "session_token": secret_tok,
                        "region": "us-east-1",
                    },
                )
                sess2_id = r_create2.json()["id"]

        with patch('backend.main.temporary_session', return_value=expired_session):
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8830") as client:
                r_exp = await client.post(
                    "/api/v1/lab/preflight",
                    json={
                        "inference": {
                            "credential_source": "temporary",
                            "temporary_session_id": sess2_id,
                            "region": "us-east-1",
                            "model_id": "us.anthropic.claude-sonnet-4-20250514-v1:0",
                        },
                    },
                )
                self.assertEqual(r_exp.status_code, 200)
                self.assertEqual(r_exp.json()["error_code"], "InferenceCredentialsUnavailable")
                # Session must have been automatically purged from memory
                r_list = await client.get("/api/v1/lab/inference-sessions/temporary")
                self.assertEqual(r_list.json(), [])

    async def test_discover_available_models_via_temporary_session(self) -> None:
        acct = "111122223333"
        inf_arn = f"arn:aws:sts::{acct}:assumed-role/BedrockInferenceRole/discover"

        class _DiscoveryBedrockClient:
            def list_inference_profiles(self, **_kw):
                return {
                    "inferenceProfileSummaries": [
                        {
                            "inferenceProfileId": "us.anthropic.claude-sonnet-4-20250514-v1:0",
                            "inferenceProfileName": "US Anthropic Claude Sonnet 4",
                            "status": "ACTIVE",
                            "type": "SYSTEM_DEFINED",
                        },
                        {
                            "inferenceProfileId": "us.inactive.model-v1:0",
                            "inferenceProfileName": "Inactive",
                            "status": "INACTIVE",
                            "type": "SYSTEM_DEFINED",
                        },
                    ]
                }

            def list_foundation_models(self, **_kw):
                return {
                    "modelSummaries": [
                        {
                            "modelId": "amazon.nova-lite-v1:0",
                            "modelName": "Nova Lite",
                            "providerName": "Amazon",
                            "inferenceTypesSupported": ["ON_DEMAND"],
                            "modelLifecycle": {"status": "ACTIVE"},
                        },
                        {
                            "modelId": "amazon.legacy-v0:0",
                            "modelName": "Legacy",
                            "providerName": "Amazon",
                            "inferenceTypesSupported": ["ON_DEMAND"],
                            "modelLifecycle": {"status": "LEGACY"},
                        },
                    ]
                }

        session = _FakeAwsSession(region="us-east-1", account_id=acct, arn=inf_arn)
        orig_client = session.client
        session.client = lambda service, **kw: _DiscoveryBedrockClient() if service == "bedrock" else orig_client(service, **kw)

        app = create_app(store=MemoryStore(), local_lab=True, local_profiles=True)
        transport = ASGITransport(app=app, client=("127.0.0.1", 50000))
        with patch('backend.main.temporary_session', return_value=session):
            async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8830") as client:
                r_create = await client.post(
                    "/api/v1/lab/inference-sessions/temporary",
                    json={
                        "access_key_id": "ASIAIOSFODNN7EXAMPLE",
                        "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                        "session_token": "IQoJb3JpZ2luX2VjEtempToken",
                        "region": "us-east-1",
                    },
                )
                self.assertEqual(r_create.status_code, 201)
                sess_id = r_create.json()["id"]

                r_disc = await client.post(
                    "/api/v1/lab/models/discover",
                    json={
                        "credential_source": "temporary",
                        "temporary_session_id": sess_id,
                        "region": "us-east-1",
                    },
                )
                self.assertEqual(r_disc.status_code, 200, r_disc.text)
                body = r_disc.json()
                self.assertEqual(body["count"], 2)
                ids = [m["model_id"] for m in body["models"]]
                self.assertEqual(ids, ["us.anthropic.claude-sonnet-4-20250514-v1:0", "amazon.nova-lite-v1:0"])
                self.assertTrue(body["models"][0]["has_pricing"])
                # Claude Sonnet 4 does not document outputConfig.effort.
                self.assertFalse(body["models"][0]["capabilities"]["supports_effort"])
                self.assertFalse(body["models"][1]["capabilities"]["supports_effort"])

                # Model discovery remains available; corpus dry-run was removed.
                r_dry = await client.post(
                    "/api/v1/lab/dry-run",
                    json={
                        "source_type": "synthetic_scenario",
                        "scenario_id": "V2-07-INGESTION-FAILURES-NO-ALARMS",
                        "save_experiment": True,
                    },
                )
                self.assertEqual(r_dry.status_code, 404)


if __name__ == "__main__":
    import unittest

    unittest.main()
