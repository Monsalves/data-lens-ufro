"""DEP-001 block B with synthetic STS, Bedrock and MCP."""

import asyncio
from contextlib import closing
import json
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

import httpx
from botocore.hooks import HierarchicalEmitter

import backend.main as main
from backend.api.integration_api import create_app
from backend.security.integration_security import CognitoAccessTokens
from backend.recommendations.production_inference import MANAGED_CONNECTION_ID, ManagedInference
from backend.recommendations.execution import DEFAULT_VERIFIER_MODEL_ID
from backend.recommendations.inference import OperationError, _connect_and_validate, _inference_client_config
from backend.recommendations.mcp_engine import run_mcp_recommendations
from test_assessment import ACCOUNT
from test_integration_api import KB1, REGION, SyntheticSession, TERMINAL
from test_mcp_engine import _MCP
from test_production_api import CREDENTIALS, MongoDouble, PREFIX, SETTINGS
from test_recommendations_api import SyntheticRuntime, archive, archived_fixture


MODEL = "global.anthropic.claude-sonnet-5-5"
REVIEWER = "us.amazon.nova-lite-v1:0"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/application/DataLensInference"
CALLER = f"arn:aws:sts::{ACCOUNT}:assumed-role/DataLensInference"
OPTIONS = {"confirm": True, "inference_connection_id": MANAGED_CONNECTION_ID, "model_id": MODEL}
ENV = {
    "DATA_LENS_BEDROCK_CREDENTIAL_SOURCE": "default_chain",
    "DATA_LENS_BEDROCK_INFERENCE_REGION": REGION,
    "DATA_LENS_BEDROCK_MODEL_ID": MODEL,
    "DATA_LENS_BEDROCK_ROLE_ARN": ROLE,
    "DATA_LENS_BEDROCK_ALLOWED_MODELS": f"{MODEL},{DEFAULT_VERIFIER_MODEL_ID}",
    "DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS": "1",
}


class InstanceRuntime(SyntheticRuntime):
    def __init__(self):
        super().__init__(ACCOUNT, caller_arn=f"{CALLER}/fixture")
        self.provider = "iam-role"
        self.events = HierarchicalEmitter()

    def get_credentials(self):
        return SimpleNamespace(method=self.provider)

    def client(self, service_name, **kwargs):
        client = super().client(service_name, **kwargs)
        if service_name == "bedrock-runtime":
            def emit_guard(event_name, **request):
                self.events.emit(event_name, **request)

            client.meta.events.register("before-parameter-build.bedrock-runtime", emit_guard)
        return client


class ManagedInferenceTests(TestCase):
    def test_configuration_is_explicit_and_finite(self):
        for override in ({"DATA_LENS_BEDROCK_ROLE_ARN": ""},
                         {"DATA_LENS_BEDROCK_CREDENTIAL_SOURCE": "profile"},
                         {"DATA_LENS_BEDROCK_INFERENCE_PROFILE": "fixture"},
                         {"DATA_LENS_BEDROCK_ALLOWED_MODELS": REVIEWER},
                         {"DATA_LENS_BEDROCK_ALLOWED_MODELS": f"{MODEL},fixture.unpriced"},
                         {"DATA_LENS_INFERENCE_LIMITS_JSON": '{"max_total_tokens": null}'},
                         {"DATA_LENS_INFERENCE_LIMITS_JSON": '{"max_seconds": "120"}'},
                         {"DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS": "0"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                ManagedInference.from_environment(ENV | override)
        managed = ManagedInference.from_environment(ENV | {"DATA_LENS_BEDROCK_ALLOW_SAME_PRINCIPAL_LOCAL": "1"})
        self.assertTrue(managed.config.allow_same_account_local)
        self.assertFalse(managed.config.allow_same_principal_local)

    def test_runtime_guard_rejects_disallowed_bedrock_requests(self):
        managed = ManagedInference.from_environment(ENV)
        sdk = InstanceRuntime()
        _, session = _connect_and_validate(managed.config, None, session_factory=lambda _: sdk)
        client = session.client("bedrock-runtime", config=_inference_client_config(10))
        with closing(client):
            for request, method, code in (
                ({"modelId": REVIEWER, "inferenceConfig": {"maxTokens": 512}}, "converse", "InferenceModelNotAllowed"),
                ({"modelId": MODEL}, "converse", "OutputTokenLimitExceeded"),
                ({"modelId": MODEL, "inferenceConfig": {"maxTokens": 99999}}, "converse", "OutputTokenLimitExceeded"),
                ({"modelId": MODEL, "inferenceConfig": {"maxTokens": 512}}, "converse_stream", "InferenceModelNotAllowed"),
            ):
                with self.subTest(method=method, request=request), self.assertRaises(OperationError) as caught:
                    getattr(client, method)(**request)
                self.assertEqual(caught.exception.code, code)
        self.assertEqual(sdk.invocations, [])


class ProductionInferenceApiTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sdk = InstanceRuntime()
        self.managed = ManagedInference.from_environment(ENV)
        self.store = MongoDouble()
        self.scan = self.save_report()
        sdk_patch = patch('backend.recommendations.inference.boto3.Session', side_effect=lambda **_: self.sdk)
        token_patch = patch.object(CognitoAccessTokens, "subject", return_value="alice")
        for patcher in (sdk_patch, token_patch):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save_report(self, scan_id=None, diagnostic_arn=None):
        report = archived_fixture()
        if scan_id:
            report["scan_id"] = scan_id
        if diagnostic_arn:
            payload = json.loads(archive(MongoDouble(), report))
            payload["diagnostic_identity_arn"] = diagnostic_arn
            summary = {"id": report["scan_id"], "account_id": ACCOUNT, "region": REGION, "name": payload["name"],
                       "status": report["scan_status"], "started_at": report["started_at"],
                       "finished_at": report["finished_at"], "provenance": payload["provenance"]}
            self.store.save_scan(summary, json.dumps(payload).encode())
        else:
            archive(self.store, report)
        return f"/accounts/{ACCOUNT}/scans/{report['scan_id']}"

    def app(self, runner=None):
        return create_app(production=SETTINGS, store=self.store, managed_inference=self.managed,
                          recommendation_runner=runner)

    async def open_client(self, runner=None):
        app = self.app(runner)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("192.0.2.10", 12000)),
                                       base_url=f"http://{SETTINGS.origin_host}")
        self.addAsyncCleanup(self.client.aclose)

    async def request(self, method, path, status=200, body=None):
        response = await self.client.request(method, PREFIX + path, json=body)
        self.assertEqual(response.status_code, status, f"{method} {path}: {response.text}")
        return response.json()

    async def wait_for_terminal(self, path, states):
        for _ in range(150):
            row = await self.request("GET", path)
            if row.get("status", row.get("state")) in states:
                return row
            await asyncio.sleep(.02)
        self.fail(f"Estado sin terminar en {path}")

    async def link_diagnostic(self, settings, *, rejected=False):
        diagnostic = SyntheticSession(ACCOUNT)
        with patch.object(main, "temporary_session", return_value=diagnostic):
            connection = await self.request("POST", "/connections/temporary", 201, CREDENTIALS)
            root = f"/connections/{connection['id']}"
            discovery = await self.request("POST", root + "/discoveries", 201, {})
            topology = await self.request("POST", f"{root}/discoveries/{discovery['id']}/topologies", 201,
                                          {"revision": discovery["revision"], "knowledge_base_ids": [KB1], "link_ids": []})
            diagnostic.evaluation_started.clear()
            launched = await self.request("POST", root + "/runs", 422 if rejected else 202,
                                          {"topology_id": topology["id"], "name": "Diagnóstico sintético",
                                           "recommendation": settings})
            if rejected:
                self.assertFalse(diagnostic.evaluation_started.is_set())
                return launched
            return await self.wait_for_terminal(f"{root}/runs/{launched['id']}", TERMINAL)

    async def test_startup_refuses_non_instance_credentials_or_wrong_role(self):
        self.sdk.provider = "env"
        app = self.app()
        with self.assertRaises(OperationError) as caught:
            async with app.router.lifespan_context(app):
                self.fail("Aceptó un proveedor de credenciales distinto de EC2")
        self.assertEqual(caught.exception.code, "InferenceIdentityUnavailable")
        self.assertEqual(self.sdk.calls, [])
        self.sdk.provider = "iam-role"
        self.sdk.caller_arn = f"arn:aws:sts::{ACCOUNT}:assumed-role/OtherRole/fixture"
        app = self.app()
        with self.assertRaises(OperationError) as caught:
            async with app.router.lifespan_context(app):
                self.fail("Aceptó un rol distinto del autorizado")
        self.assertEqual(caught.exception.code, "InferenceIdentityChanged")
        self.assertEqual(self.sdk.invocations, [])

    async def test_managed_catalog_default_and_same_account_distinct_principal(self):
        await self.open_client()
        base = "/inference/connections"
        connection, = await self.request("GET", base)
        self.assertEqual((connection["id"], connection["identity_arn"], connection["state"]),
                         (MANAGED_CONNECTION_ID, ROLE, "verified"))
        catalog = await self.request("GET", f"{base}/{MANAGED_CONNECTION_ID}/models")
        self.assertEqual(catalog["default_model_id"], MODEL)
        self.assertEqual([model["model_id"] for model in catalog["models"]], [MODEL, DEFAULT_VERIFIER_MODEL_ID])
        limits = await self.request("GET", "/inference/model-capabilities?model_id=" + MODEL)
        self.assertEqual(limits["max_active_runs"], 1)
        self.assertEqual(limits["effective_max_output_tokens"], self.managed.limits.max_output_tokens)
        await self.request("DELETE", f"{base}/{MANAGED_CONNECTION_ID}", 403, {})
        self.sdk.caller_arn = f"{CALLER}/renewed"
        response = json.dumps({"recommendations": [], "limitations": [], "no_recommendations_reason": "Sin hallazgos"})
        self.sdk.outputs.append(response)
        with patch('backend.recommendations.mcp_e6_adapter.run_engine', side_effect=lambda *args, **kwargs:
                   run_mcp_recommendations(*args, **kwargs, mcp_client_factory=_MCP)):
            result = await self.request("POST", self.scan + "/recommendations", body={"confirm": True})
            self.assertEqual(result["status"], "completed_empty", result.get("error"))
            call, = self.sdk.invocations
            self.assertEqual(call["modelId"], MODEL)
            self.assertLessEqual(call["inferenceConfig"]["maxTokens"], self.managed.limits.max_output_tokens)
            self.sdk.caller_arn = f"arn:aws:sts::{ACCOUNT}:assumed-role/OtherRole/fixture"
            failed = await self.request("POST", self.scan + "/recommendations", body=OPTIONS)
        self.assertEqual(failed["error"]["code"], "InferenceIdentityChanged")
        self.assertEqual(len(self.sdk.invocations), 1)

    async def test_rejects_same_diagnostic_role_unbounded_and_unauthorized_stage_models(self):
        runner = lambda *_a, **_k: self.fail("Se alcanzó el motor con una solicitud prohibida")
        await self.open_client(runner)
        with patch.object(main, "temporary_session", return_value=self.sdk):
            error = await self.request("POST", "/connections/temporary", 409, CREDENTIALS)
        self.assertEqual(error["error"]["code"], "InferenceIdentityConflict")
        same = self.save_report("scan-same-principal", diagnostic_arn=f"{CALLER}/old")
        await self.request("POST", same + "/recommendations", 409, OPTIONS)
        for suffix in ("recommendations", "recommendation-runs"):
            path = self.scan + "/" + suffix
            await self.request("POST", path, 422, OPTIONS | {"confirm": False})
            await self.request("POST", path, 404, OPTIONS | {"inference_connection_id": "other"})
            await self.request("POST", path, 422, OPTIONS | {"execution_settings": {"mode": "unbounded"}})
            for options in ({"model_id": REVIEWER},
                            {"orientation": "autonomous_optimized", "review_enabled": True},
                            {"orientation": "independent_verifier", "verifier_model_id": REVIEWER},
                            {"orientation": "evidence_first", "investigator_model_id": REVIEWER},
                            {"orientation": "evidence_first", "synthesizer_model_id": REVIEWER},
                            {"orientation": "evidence_first", "verifier_model_id": REVIEWER},
                            {"orientation": "evidence_first", "document_selector_enabled": True}):
                await self.request("POST", path, 403, OPTIONS | options)
        await self.link_diagnostic(OPTIONS | {"execution_settings": {"mode": "unbounded"}}, rejected=True)
        self.assertEqual(self.sdk.invocations, [])

    async def test_all_three_entries_share_effective_limits(self):
        calls = []

        def runner(report, config, *, execution_settings, **_):
            calls.append((execution_settings.model_dump(), config.instance_role.role_arn))
            return {"status": "completed_empty", "model_id": config.model_id, "generated_at": report["finished_at"]}

        await self.open_client(runner)
        custom = {"mode": "custom", "max_rounds": 200, "max_output_tokens": 2048, "max_total_tokens": None}
        body = OPTIONS | {"execution_settings": custom}
        sync = await self.request("POST", self.scan + "/recommendations", body=body)
        self.assertEqual(sync["requested_settings"]["max_rounds"], 200)
        self.assertIsNone(sync["requested_settings"]["max_total_tokens"])
        queued = await self.request("POST", self.scan + "/recommendation-runs", 202, body)
        await self.wait_for_terminal(f"{self.scan}/recommendation-runs/{queued['run_id']}", {"completed_empty"})
        linked = await self.link_diagnostic(body)
        self.assertIsNone(linked["recommendation_error"])
        self.assertIsNotNone(linked["recommendation_run_id"])
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls, [calls[0]] * 3)
        effective, role = calls[0]
        self.assertEqual(role, ROLE)
        self.assertEqual(effective["max_output_tokens"], 2048)
        self.assertEqual(effective["max_rounds"], self.managed.limits.max_rounds)
        self.assertEqual(effective["max_total_tokens"], self.managed.limits.max_total_tokens)
        self.assertEqual(queued["effective_limits"]["max_seconds"], self.managed.limits.max_seconds)

    async def test_cancellation_keeps_the_slot_until_the_worker_returns(self):
        entered, release = Event(), Event()
        fail = False

        def runner(report, config, **_):
            entered.set()
            if not release.wait(8) or fail:
                raise RuntimeError("Fallo sintético de inferencia")
            return {"status": "completed_empty", "model_id": config.model_id, "generated_at": report["finished_at"]}

        await self.open_client(runner)
        second = self.save_report("scan-other")
        first = await self.request("POST", self.scan + "/recommendation-runs", 202, OPTIONS)
        path = f"{self.scan}/recommendation-runs/{first['run_id']}"
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            cancelled = await self.request("POST", path + "/cancel", body={})
            self.assertEqual(cancelled["status"], "cancelling")
            for suffix in ("recommendations", "recommendation-runs"):
                error = await self.request("POST", second + "/" + suffix, 503, OPTIONS)
                self.assertEqual(error["error"]["code"], "RunCapacityReached")
            linked = await self.link_diagnostic(OPTIONS)
            self.assertEqual(linked["recommendation_error"]["code"], "RunCapacityReached")
            self.assertEqual((await self.request("GET", path))["status"], "cancelling")
        finally:
            release.set()
        await self.wait_for_terminal(path, {"cancelled"})
        fail = True
        failed = await self.request("POST", second + "/recommendations", body=OPTIONS)
        self.assertEqual(failed["status"], "failed")
        fail = False
        complete = await self.request("POST", second + "/recommendations", body=OPTIONS)
        self.assertEqual(complete["status"], "completed_empty")
