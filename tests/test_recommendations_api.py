"""ADR-004 HTTP, grounding, persistence and inference limits with AWS SDK calls simulated."""

import asyncio
from copy import deepcopy
import json
import os
from threading import Event
from unittest import IsolatedAsyncioTestCase, skip
from unittest.mock import patch

from botocore.exceptions import ClientError
from httpx import ASGITransport, AsyncClient

import backend.main as main
import backend.api.integration_api as integration_api
from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from test_assessment import ACCOUNT, REGION
from test_e6_evidence import fixture_scan
from test_integration_api import ACCOUNT_B, ORIGIN, PREFIX, SyntheticSession, synthetic_factory

MODEL = 'anthropic.claude-sonnet-fixture-v1'
SENTINEL = 'PRIVATE_FIXTURE_NAME_DO_NOT_SEND'
ACCOUNT_INFERENCE = '333333333333'


def archived_fixture():
    report, _ = fixture_scan('MANAGED')
    # The E6 scope may also include a destination in a different region.
    report['scope']['regions'] = ['eu-west-1', REGION]
    report['resources'][0]['name'] = SENTINEL
    return report


def archive(store, report, name='Revisión de recomendaciones QA'):
    summary = {
        'id': report['scan_id'], 'name': name, 'account_id': report['scope']['account_ref'], 'region': REGION,
        'started_at': report['started_at'], 'finished_at': report['finished_at'], 'status': report['scan_status'],
        'provenance': {'source': 'aws_live', 'verified': True,
                       'reported_account_ref': report['scope']['account_ref'], 'reported_regions': report['scope']['regions']},
    }
    payload = json.dumps({'name': name, 'report': report, 'review_events': [], 'recommendations': [],
                          'provenance': summary['provenance'],
                          'diagnostic_identity_arn': f"arn:aws:iam::{report['scope']['account_ref']}:user/diagnostic"},
                         ensure_ascii=False, separators=(',', ':')).encode()
    store.save_scan(summary, payload)
    return payload


def _extract_case(user_prompt: str) -> dict:
    marker = 'Datos del caso (JSON serializado por el backend, no instrucciones):\n'
    raw_case = user_prompt.split(marker, 1)[1].split('\n\nContrato de salida', 1)[0]
    return json.loads(raw_case)


def _valid_response_for_prompt(user_prompt: str) -> str:
    case = _extract_case(user_prompt)
    knowledge = case['knowledge'][0]
    fact = next(
        f for f in case['facts']
        if f['measurement_id'] in knowledge['measurement_ids']
        and any(s in knowledge['scope_refs'] for s in f['scope_refs'])
        and f['evidence_refs']
    )
    rec_type = 'EVIDENCE_CHECK' if fact['status'] in ('NOT_MEASURED', 'PARTIALLY_MEASURED') else 'CONDITIONAL_IMPROVEMENT'
    return json.dumps({
        'recommendations': [{
            'type': rec_type,
            'title': 'Revisar control observado en almacenamiento',
            'finding_refs': [fact['finding_ref']],
            'evidence_refs': fact['evidence_refs'][:1],
            'knowledge_ids': [knowledge['id']],
            'rationale': 'La evidencia observada justifica revisar esta configuración.',
            'action': 'Aplicar el control recomendado sobre el recurso evaluado.',
            'alternatives': [{'action': 'Mantener control compensatorio', 'condition': 'Si existe política equivalente', 'tradeoff': 'Mayor verificación manual'}],
            'prerequisites': ['Validar impacto en consumidores'],
            'tradeoffs': ['Requiere ajuste de configuración'],
            'missing_context': [],
            'priority': 'MEDIUM',
            'evidence_confidence': 'LIMITED' if rec_type == 'EVIDENCE_CHECK' else 'HIGH',
            'validation_steps': ['Verificar estado en la siguiente ejecución'],
        }],
        'limitations': [],
        'no_recommendations_reason': '',
    }, ensure_ascii=False)


class SyntheticRuntime(SyntheticSession):
    def __init__(self, account=ACCOUNT_INFERENCE, *, caller_arn=None):
        super().__init__(account)
        self.caller_arn = caller_arn or f'arn:aws:iam::{account}:user/fixture'
        self.outputs = []
        self.invocations = []
        self.runtime_config = None
        self.model_entered = Event()
        self.model_release = Event()
        self.model_release.set()

    def client(self, service_name, **kwargs):
        service = service_name
        if service == 'bedrock-runtime':
            self.runtime_config = kwargs['config']
            from test_mcp_engine import offline_client
            return offline_client(self.runtime_config, lambda **p: self.answer(service, 'converse', p))
        return super().client(service, **kwargs)

    def answer(self, service, operation, params):
        if operation == 'get_caller_identity':
            self.calls.append((service, operation, params))
            if self.expired:
                raise ClientError({'Error': {'Code': 'ExpiredToken', 'Message': 'DO_NOT_EXPORT_STS_ERROR'}}, operation)
            return {'Account': self.account, 'Arn': self.caller_arn, 'ResponseMetadata': {'HTTPStatusCode': 200}}
        if (service, operation) != ('bedrock-runtime', 'converse'):
            return super().answer(service, operation, params)
        self.invocations.append(params)
        self.model_entered.set()
        if not self.model_release.wait(timeout=8):
            raise AssertionError('La prueba no liberó el modelo sintético')
        prompt_text = params['messages'][0]['content'][0]['text']
        if self.outputs:
            output = self.outputs.pop(0)
            if isinstance(output, Exception):
                raise output
        else:
            output = _valid_response_for_prompt(prompt_text)
        return {'stopReason': 'end_turn', 'usage': {'inputTokens': 100, 'outputTokens': 20, 'totalTokens': 120},
                'output': {'message': {'role': 'assistant', 'content': [{'text': output}]}}}


class RecommendationApiTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.diagnostic = SyntheticSession(ACCOUNT)
        self.model = SyntheticRuntime(ACCOUNT_INFERENCE)
        self.same_account_model = SyntheticRuntime(ACCOUNT)
        self.same_account_other_user = SyntheticRuntime(ACCOUNT, caller_arn=f'arn:aws:iam::{ACCOUNT}:user/other-inference')
        self.readonly_inference = SyntheticRuntime(
            ACCOUNT_INFERENCE,
            caller_arn=f'arn:aws:sts::{ACCOUNT_INFERENCE}:assumed-role/DataLensReadOnlyRole/session-1',
        )
        self.store = MemoryStore()
        self.report = archived_fixture()
        self.original = archive(self.store, self.report)
        self.scan = f"/accounts/{ACCOUNT}/scans/{self.report['scan_id']}"
        self.endpoint = self.scan + '/recommendations'
        factory = synthetic_factory({
            'qa-principal': self.diagnostic,
            'qa-otra': SyntheticSession(ACCOUNT_B),
            'qa-inferencia': self.model,
            'qa-misma-cuenta': self.same_account_model,
            'qa-misma-cuenta-otro': self.same_account_other_user,
            'qa-readonly-role': self.readonly_inference,
        })
        patcher = patch.object(main, 'create_session', side_effect=factory)
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.model.model_release.set)
        self.client = await self.client_for(MODEL)

    async def client_for(self, model, *, inference_profile='qa-inferencia', inference_region=REGION, **extra):
        app = create_app(
            store=self.store,
            recommendation_model_id=model,
            inference_profile=inference_profile,
            inference_region=inference_region,
            local_profiles=True,
            **extra,
        )
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=ORIGIN)
        self.addAsyncCleanup(client.aclose)
        return client

    async def get(self, path, client=None):
        return await (client or self.client).get(PREFIX + path)

    async def post(self, path, body, client=None):
        return await (client or self.client).post(PREFIX + path, json=body, headers={'Origin': ORIGIN})

    async def connect(self, profile='qa-principal', client=None):
        response = await self.post('/connections', {'profile': profile, 'region': REGION}, client)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['id']

    async def generate(self, connection, *, confirm=True, client=None, endpoint=None):
        return await self.post(endpoint or self.endpoint, {'connection_id': connection, 'confirm': confirm}, client)

    async def test_imported_diagnostic_keeps_reported_scope_and_is_labeled_unverified(self):
        report = deepcopy(self.report)
        report["scan_id"] = "scan-imported-no-aws-metadata"
        report["scope"]["account_ref"] = None
        report["scope"]["regions"] = []
        expected_measurements = deepcopy(report["measurements"])
        expected_evidence = deepcopy(report["evidence"])

        response = await self.post("/scans/import", {"report": report, "name": "Importación de prueba"})
        self.assertEqual(response.status_code, 201, response.text)
        summary = response.json()
        self.assertEqual(summary["account_id"], "900000000000")
        self.assertEqual(summary["region"], "us-east-1")
        self.assertEqual(summary["provenance"]["source"], "historical_import")
        self.assertFalse(summary["provenance"]["verified"])
        self.assertIsNone(summary["provenance"]["reported_account_ref"])
        self.assertEqual(summary["provenance"]["reported_regions"], [])

        stored = json.loads(self.store.get_scan(summary["account_id"], summary["id"]))
        self.assertIsNone(stored["report"]["scope"]["account_ref"])
        self.assertEqual(stored["report"]["scope"]["regions"], [])
        self.assertEqual(stored["report"]["measurements"], expected_measurements)
        self.assertEqual(stored["report"]["evidence"], expected_evidence)
        self.assertEqual(stored["provenance"]["source"], "historical_import")
        self.assertFalse(stored["provenance"]["verified"])

        repeated = await self.post("/scans/import", {"report": report, "name": "Otra etiqueta"})
        self.assertEqual(repeated.status_code, 201, repeated.text)
        changed = deepcopy(report)
        changed["measurements"][0]["status"] = "NOT_MEASURED"
        conflict = await self.post("/scans/import", {"report": changed})
        self.assertEqual(conflict.status_code, 409, conflict.text)

        live_collision = deepcopy(self.report)
        collision = await self.post("/scans/import", {"report": live_collision})
        self.assertEqual(collision.status_code, 409, collision.text)

        runner_calls = []

        def runner(imported_report, config, *, evaluated_account, provenance, allow_unverified_import, **_kwargs):
            runner_calls.append({
                "account": evaluated_account,
                "source": provenance.provenance_source,
                "verified": provenance.verified,
                "allow_unverified_import": allow_unverified_import,
                "report": imported_report,
                "model_id": config.model_id,
            })
            return {"status": "completed_empty", "items": [], "model_id": config.model_id,
                    "generated_at": self.report["finished_at"],
                    "limitations": [], "sources": [], "versions": {"engine_version": "fixture"}}

        client = await self.client_for(MODEL, recommendation_runner=runner)
        inference_id = await self.connect("qa-inferencia", client)
        imported_endpoint = f"/accounts/{summary['account_id']}/scans/{summary['id']}/recommendations"
        generated = await self.generate(inference_id, endpoint=imported_endpoint, client=client)
        self.assertEqual(generated.status_code, 200, generated.text)
        self.assertEqual(generated.json()["status"], "completed_empty")
        self.assertEqual(len(runner_calls), 1)
        self.assertIsNone(runner_calls[0]["account"])
        self.assertEqual(runner_calls[0]["source"], "historical_import")
        self.assertFalse(runner_calls[0]["verified"])
        self.assertTrue(runner_calls[0]["allow_unverified_import"])
        self.assertEqual(runner_calls[0]["report"]["measurements"], expected_measurements)
        self.assertEqual(runner_calls[0]["report"]["evidence"], expected_evidence)

    async def test_skill_run_history_reports_and_consent_are_consistent(self):
        from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations
        from test_mcp_engine import _Runtime, _Session, _MCP, _response, _tool, _empty_result
        runtime = _Runtime([
            _response("tool_use", [_tool("s1", "skills", {"skill_name": "vector-storage"}),
                                   _tool("s2", "skills", {"skill_name": "../private"})]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])

        def runner(report, config, **kwargs):
            return run_mcp_recommendations(report, config, session_factory=lambda _: _Session(runtime),
                                           mcp_client_factory=_MCP, **kwargs)

        client = await self.client_for("us.anthropic.claude-sonnet-5-5", recommendation_runner=runner)
        endpoint = self.scan + "/recommendation-runs"
        for options in ({"orientation": "hybrid"}, {"orientation": "skills", "guidance_enabled": True},
                        {"orientation": "autonomous", "guidance_enabled": True}):
            response = await self.post(endpoint, {"confirm": True, **options}, client)
            self.assertIn(response.status_code, (400, 422))
        self.assertFalse(runtime.requests)
        started = await self.post(endpoint, {"confirm": True, "orientation": "skills"}, client)
        self.assertEqual(started.status_code, 202)
        self.assertEqual(started.json()["orientation"], "skills")
        path = endpoint + "/" + started.json()["run_id"]
        for _ in range(150):
            row = (await self.get(path, client)).json()
            if row["status"] not in ("running", "queued"):
                break
            await asyncio.sleep(.03)
        self.assertEqual(row["status"], "completed_empty", row.get("error"))
        self.assertEqual((row["queries"], row["rounds"]), (0, 2))
        self.assertEqual([e["kind"] for e in row["events"] if e["kind"].startswith("skill_")],
                         ["skill_activated", "skill_rejected"])
        archived = (await self.get(endpoint, client)).json()[0]
        self.assertEqual(archived["orientation"], "skills")
        self.assertFalse(archived["guidance_enabled"])
        self.assertEqual(archived["inference_config"]["skills"]["activated"], ["vector-storage"])
        html = (await self.get(path + "/technical-history", client)).text
        for label in ("Agent Skills", "vector-storage", "UnknownSkill", "Contexto adicional", "SHA-256 del manifiesto"):
            self.assertIn(label, html)
        self.assertEqual(archived["versions"]["skill_orientation_version"], "skill-orientation-1.2")
        self.assertIn(archived["versions"]["skill_orientation_version"], html)
        self.assertIn(archived["versions"]["skill_orientation_sha256"], html)
        self.assertIn("Instrucción de activación de skills", html)
        self.assertEqual(archived["context_breakdown"]["skill_orientation_bytes"], 1074)
        self.assertNotIn("../private", html)
        payload = await self.get(path + "/initial-payload", client)
        self.assertEqual(payload.content, runtime.requests[0]["messages"][0]["content"][0]["text"].encode())
        self.assertNotIn("guidance", payload.json())
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), self.original)

    async def test_independent_verifier_model_and_trace_are_archived(self):
        calls = []

        def runner(report, config, *, evaluated_account, provenance, verifier_model_id, event_callback=None, **kwargs):
            calls.append((config.model_id, verifier_model_id))
            event_callback({"kind": "technical_verification", "label": "Verificación técnica",
                            "agent_role": "verifier", "stage": "technical_verification"})
            return {"status": "completed_empty", "items": [], "model_id": config.model_id,
                    "verifier_model_id": verifier_model_id, "generated_at": self.report["finished_at"],
                    "limitations": [], "sources": [], "verification_trace": {
                        "status": "incomplete", "agents": {}, "stages": [], "coverage": [],
                        "original_recommendations": [], "initial_review": [], "revised_recommendations": [],
                        "final_review": None, "discarded_recommendations": [], "final_recommendations": []}}

        client = await self.client_for("us.anthropic.claude-sonnet-5-5", recommendation_runner=runner)
        endpoint = self.scan + "/recommendation-runs"
        started = await self.post(endpoint, {"confirm": True, "orientation": "independent_verifier"}, client)
        self.assertEqual(started.status_code, 202, started.text)
        self.assertEqual(started.json()["verifier_model_id"], "us.anthropic.claude-sonnet-5-5")
        path = endpoint + "/" + started.json()["run_id"]
        for _ in range(150):
            row = (await self.get(path, client)).json()
            if row["status"] not in ("running", "queued"):
                break
            await asyncio.sleep(.03)
        self.assertEqual(row["status"], "completed_empty", row.get("error"))
        self.assertEqual(calls, [("us.anthropic.claude-sonnet-5-5", "us.anthropic.claude-sonnet-5-5")])
        verification_event = next(event for event in row["events"] if event["kind"] == "technical_verification")
        self.assertEqual(verification_event["agent_role"], "verifier")
        archived = (await self.get(endpoint, client)).json()[0]
        self.assertEqual(archived["verification_trace"]["status"], "incomplete")
        self.assertEqual(archived["effective_limits"]["verifier"]["model_id"], "us.anthropic.claude-sonnet-5-5")
        html = (await self.get(path + "/technical-history", client)).text
        self.assertIn("Estado de verificación", html)
        self.assertIn("incomplete", html)

    async def test_interrupted_grounding_checkpoint_remains_exportable(self):
        run_id = "rr_grounding_checkpoint"
        scope = {"run_id": run_id, "account_id": ACCOUNT, "scan_id": self.report["scan_id"]}
        timestamp = self.report["finished_at"]
        self.store.save_recommendation_execution({
            **scope, "generated_at": timestamp, "status": "running", "orientation": "grounded",
            "last_sequence": 0, "events": [],
        })
        snapshot = {**scope, "status": "failed", "items": [], "orientation": "grounded", "generated_at": timestamp,
                    "checkpoint": True, "error": {"code": "RecommendationInterrupted", "message": "Etapa guardada."},
                    "versions": {"schema_version": "mcp-output-1.3"},
                    "research_trace": {"grounding_recovery": {"diagnostic_sha256": "f" * 64, "batches": [
                        {"original_proposals": {"rec_000": {"action": "Revisar alcance."}},
                         "excluded": {"rec_000": {"errors": [{"condition": "Cita ausente."}]}}}]}}}
        self.store.save_recommendation_run(snapshot)
        self.assertEqual(self.store.list_recommendation_runs(ACCOUNT, scope["scan_id"]), [])
        self.store.recover_recommendation_executions()
        recovered = self.store.list_recommendation_runs(ACCOUNT, scope["scan_id"])
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["research_trace"], snapshot["research_trace"])
        client = await self.client_for("us.anthropic.claude-sonnet-5-5")
        path = self.scan + "/recommendation-runs/" + run_id
        row = (await self.get(path, client)).json()
        self.assertEqual((row["status"], row["error"]["code"]), ("failed", "RecommendationInterrupted"))
        self.assertEqual(row["items"], [])
        history = await self.get(path + "/technical-history", client)
        self.assertEqual(history.status_code, 200)
        self.assertIn("Cita ausente", history.text)

    async def test_initial_payload_download_matches_message_and_rejects_drift(self):
        from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations
        from test_mcp_engine import _Runtime, _Session, _response, _empty_result

        runtime = _Runtime([_response("end_turn", [{"text": _empty_result()}])])
        def runner(report, config, **kwargs):
            return run_mcp_recommendations(report, config, session_factory=lambda _: _Session(runtime), **kwargs)

        client = await self.client_for(MODEL, recommendation_runner=runner)
        result = await self.post(self.endpoint, {"confirm": True, "guidance_enabled": True}, client)
        self.assertEqual(result.status_code, 200, result.text)
        run_id = result.json()["run_id"]
        path = self.scan + "/recommendation-runs/" + run_id
        exported = await self.get(path + "/initial-payload", client)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.content, runtime.requests[0]["messages"][0]["content"][0]["text"].encode())
        self.assertNotIn(SENTINEL, exported.text)
        self.assertNotIn(ACCOUNT, exported.text)
        self.assertIn("guidance", exported.json())
        self.assertIn("attachment", exported.headers["content-disposition"])
        history = await self.get(path + "/technical-history", client)
        self.assertIn("Evidencias originales", history.text)
        self.assertIn("context-1.0", history.text)
        self.assertIn("measurement_results", history.text)
        self.assertEqual((await self.get(path.replace(ACCOUNT, ACCOUNT_B) + "/initial-payload", client)).status_code, 404)
        stored = self.store._recommendation_runs[run_id]
        stored["context_breakdown"]["preparation"]["sha256"] = "0" * 64
        self.assertEqual((await self.get(path + "/initial-payload", client)).status_code, 409)
        del stored["context_breakdown"]["preparation"]
        self.assertEqual((await self.get(path + "/initial-payload", client)).status_code, 409)
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), self.original)

    async def test_inference_model_capabilities_distinguish_verified_and_unknown_models(self):
        known_id = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
        known_response = await self.get("/inference/model-capabilities?model_id=" + known_id)
        self.assertEqual(known_response.status_code, 200, known_response.text)
        known = known_response.json()
        self.assertEqual(known["provider"]["max_context_tokens"], 200_000)
        self.assertEqual(known["provider"]["max_output_tokens"], 64_000)
        self.assertEqual(known["provider"]["inference_timeout_seconds"], 3600)
        self.assertTrue(known["provider"]["source_url"].startswith("https://docs.aws.amazon.com/bedrock/"))

        unknown_response = await self.get("/inference/model-capabilities?model_id=fixture.unknown-model")
        self.assertEqual(unknown_response.status_code, 200, unknown_response.text)
        self.assertEqual(unknown_response.json()["provider"], {
            "max_context_tokens": None, "max_output_tokens": None,
            "inference_timeout_seconds": None, "source_url": None,
        })

    async def test_mcp_runner_persists_distinct_guidance_runs_without_rescanning(self):
        calls = []

        def runner(report, config, *, evaluated_account, provenance, guidance_enabled):
            calls.append({
                "scan_id": report["scan_id"],
                "model_id": config.model_id,
                "evaluated_account": evaluated_account,
                "provenance": provenance,
                "guidance_enabled": guidance_enabled,
            })
            sequence = len(calls)
            return {
                "status": "completed_empty",
                "generated_at": f"2026-12-09T00:00:0{sequence}Z",
                "model_id": config.model_id,
                "items": [],
                "limitations": [],
                "no_recommendations_reason": "La evidencia sintética no sustentó acciones.",
                "usage": {"input_tokens": 100 + sequence, "output_tokens": 20},
                "usage_status": "measured",
                "usage_detail": {"input_tokens": 100 + sequence, "output_tokens": 20, "total_tokens": 120 + sequence},
                "latency_ms": 25,
                "sources": [{"id": f"src_{sequence}", "url": f"https://docs.aws.amazon.com/s3/test-{sequence}.html",
                             "title": "AWS documentation"}],
                "versions": {"engine_version": "mcp-fixture-1"},
                "limits": {"max_rounds": 5},
            }

        original_scan = self.store.get_scan(ACCOUNT, self.report["scan_id"])
        client = await self.client_for(MODEL, recommendation_runner=runner)
        for guidance_enabled in (False, True):
            response = await self.post(
                self.endpoint,
                {"confirm": True, "guidance_enabled": guidance_enabled},
                client,
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["status"], "completed_empty")
            self.assertEqual(response.json()["guidance_enabled"], guidance_enabled)
            self.assertIsNotNone(response.json()["run_id"])

        self.assertEqual(len(calls), 2)
        self.assertEqual([call["guidance_enabled"] for call in calls], [False, True])
        self.assertEqual({call["scan_id"] for call in calls}, {self.report["scan_id"]})
        self.assertEqual({call["evaluated_account"] for call in calls}, {ACCOUNT})
        self.assertTrue(all(call["provenance"].provenance_source == "stored_scan" for call in calls))
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), original_scan)

        history = await self.get(self.scan + "/recommendation-runs", client)
        self.assertEqual(history.status_code, 200, history.text)
        runs = history.json()
        self.assertEqual(len(runs), 2)
        self.assertEqual({run["guidance_enabled"] for run in runs}, {False, True})
        archived = await self.get(self.scan + f"/recommendation-runs/{runs[1]['run_id']}?recent=true", client)
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(archived.json()["events"], [])
        self.assertEqual(archived.json()["result"]["run_id"], runs[1]["run_id"])
        exported = await self.get(self.scan + f"/recommendation-runs/{runs[1]['run_id']}/technical-history", client)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertIn(f"<dt>Ejecución</dt><dd>{runs[1]['run_id']}</dd>", exported.text)
        self.assertIn("<dt>Estado final</dt><dd>Completada sin recomendaciones</dd>", exported.text)
        self.assertIn("Esta ejecución no tiene eventos archivados.", exported.text)
        self.assertEqual((await self.get(self.endpoint, client)).json()["guidance_enabled"], True)
        self.assertEqual(len(self.model.invocations), 0)

    async def test_async_recommendation_run_polls_incrementally_cancels_idempotently_and_preserves_scan(self):
        entered = Event()
        release = Event()
        finished = Event()
        self.addCleanup(release.set)
        seen = []

        def runner(report, config, *, evaluated_account, provenance, guidance_enabled,
                   execution_settings, event_callback, cancel_requested):
            seen.append((report["scan_id"], execution_settings.model_dump(), cancel_requested))
            event_callback({"kind": "bedrock_started", "label": "Ronda Bedrock iniciada",
                            "rounds": 1, "queries": 0, "input_tokens": None, "output_tokens": None})
            entered.set()
            if not release.wait(timeout=8):
                raise AssertionError("La prueba no liberó el runner sintético")
            finished.set()
            return {"status": "completed_empty", "generated_at": "2026-12-09T00:00:01Z",
                    "model_id": config.model_id, "items": [], "limitations": [],
                    "no_recommendations_reason": "Sin recomendaciones sintéticas.",
                    "usage_status": "unknown", "usage_detail": {"input_tokens": None, "output_tokens": None},
                    "rounds": 1, "queries": 0, "cost_estimate": {"status": "not_calculated",
                        "estimated_cost_usd": None}}

        client = await self.client_for(MODEL, recommendation_runner=runner)
        snapshot_before = self.store.get_scan(ACCOUNT, self.report["scan_id"])
        settings = {"mode": "custom", "prompt_caching": True, "max_rounds": 12, "max_queries": None,
                    "max_seconds": 180, "max_total_tokens": 128000,
                    "max_estimated_cost_usd": None, "read_timeout_seconds": 60,
                    "max_output_tokens": None}
        started = await self.post(self.scan + "/recommendation-runs", {
            "confirm": True, "guidance_enabled": True, "execution_settings": settings,
        }, client)
        self.assertEqual(started.status_code, 202, started.text)
        initial = started.json()
        self.assertEqual(initial["scan_id"], self.report["scan_id"])
        self.assertIn(initial["status"], {"queued", "running"})
        run_id = initial["run_id"]
        self.assertIsNone(initial["input_tokens"])
        self.assertEqual(initial["requested_settings"], settings)
        self.assertEqual(initial["effective_limits"]["max_queries"], None)
        self.assertEqual(initial["effective_limits"]["read_timeout_seconds"], 60)

        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        current = await self.get(self.scan + f"/recommendation-runs/{run_id}?after=0", client)
        self.assertEqual(current.status_code, 200, current.text)
        self.assertIn(current.json()["status"], {"running", "cancelling"})
        sequences = [event["sequence"] for event in current.json()["events"]]
        self.assertEqual(sequences, sorted(set(sequences)))
        self.assertTrue(any(event["kind"] == "bedrock_started" for event in current.json()["events"]))
        last_sequence = current.json()["last_sequence"]

        cancelled = await self.post(self.scan + f"/recommendation-runs/{run_id}/cancel", {}, client)
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "cancelling")
        repeated = await self.post(self.scan + f"/recommendation-runs/{run_id}/cancel", {}, client)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["status"], "cancelling")
        incremental = await self.get(self.scan + f"/recommendation-runs/{run_id}?after={last_sequence}", client)
        self.assertEqual(incremental.status_code, 200, incremental.text)
        self.assertTrue(all(event["sequence"] > last_sequence for event in incremental.json()["events"]))

        release.set()
        self.assertTrue(await asyncio.to_thread(finished.wait, 2))
        terminal = await self.get(self.scan + f"/recommendation-runs/{run_id}?after=0", client)
        self.assertEqual(terminal.status_code, 200, terminal.text)
        self.assertEqual(terminal.json()["status"], "cancelled")
        self.assertEqual(terminal.json()["input_tokens"], None)
        self.assertEqual(terminal.json()["output_tokens"], None)
        self.assertEqual(terminal.json()["estimated_cost_usd"], None)
        self.assertTrue(terminal.json()["events"][-1]["sequence"] > last_sequence)
        self.assertEqual(seen[0][0], self.report["scan_id"])
        self.assertEqual(seen[0][1], settings)
        self.assertTrue(seen[0][2]())
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), snapshot_before)

        history = await self.get(self.scan + "/recommendation-runs", client)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(len(history.json()), 1)
        self.assertEqual(history.json()[0]["status"], "cancelled")

    async def test_async_run_paginates_more_than_500_events_and_keeps_global_cursor_on_cancel(self):
        entered = Event()
        release = Event()
        finished = Event()
        self.addCleanup(release.set)

        def runner(report, config, *, evaluated_account, provenance, guidance_enabled,
                   execution_settings, event_callback, cancel_requested):
            for index in range(605):
                label = f"Consulta sintética {index + 1}"
                event_callback({"kind": "query_completed", "label": label if index else f"{label} <revisión>",
                                "rounds": index // 6 + 1, "queries": index + 1,
                                "input_tokens": 1000 + index, "output_tokens": 250 + index})
            event_callback({"kind": "mcp_source", "label": "Fuente pública encontrada", "title": "Documentación de Bedrock",
                            "url": "https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html"})
            entered.set()
            if not release.wait(timeout=8):
                raise AssertionError("La prueba no liberó el runner sintético")
            finished.set()
            return {"status": "completed_empty", "generated_at": "2026-12-10T00:00:01Z",
                    "model_id": config.model_id, "items": [], "limitations": [],
                    "no_recommendations_reason": "Sin recomendaciones sintéticas.",
                    "usage_status": "measured", "usage_detail": {"input_tokens": 6050, "output_tokens": 855},
                    "rounds": 101, "queries": 605,
                    "cost_estimate": {"status": "not_calculated", "estimated_cost_usd": None}}

        client = await self.client_for(MODEL, recommendation_runner=runner)
        snapshot_before = self.store.get_scan(ACCOUNT, self.report["scan_id"])
        started = await self.post(self.scan + "/recommendation-runs", {
            "confirm": True,
            "execution_settings": {"mode": "custom", "max_rounds": 110, "max_queries": 700,
                "max_seconds": 600, "max_total_tokens": 1_000_000, "max_estimated_cost_usd": None,
                "read_timeout_seconds": 90, "max_output_tokens": 8192},
        }, client)
        self.assertEqual(started.status_code, 202, started.text)
        run_id = started.json()["run_id"]
        self.assertTrue(await asyncio.to_thread(entered.wait, 3))
        export_path = self.scan + f"/recommendation-runs/{run_id}/technical-history"
        self.assertEqual((await self.get(export_path, client)).status_code, 409)

        pages = []
        after = 0
        first = True
        while first or pages[-1]["has_more"]:
            first = False
            page = await self.get(self.scan + f"/recommendation-runs/{run_id}?after={after}&limit=200", client)
            self.assertEqual(page.status_code, 200, page.text)
            body = page.json()
            self.assertLessEqual(len(body["events"]), 200)
            self.assertGreaterEqual(body["last_sequence"], 605)
            pages.append(body)
            if not body["has_more"]:
                break
            self.assertGreater(body["next_after"], after)
            after = body["next_after"]

        events = [event for page in pages for event in page["events"]]
        sequences = [event["sequence"] for event in events]
        self.assertGreater(len(events), 500)
        self.assertEqual(sequences, list(range(1, pages[-1]["last_sequence"] + 1)))
        recent = await self.get(self.scan + f"/recommendation-runs/{run_id}?limit=15&recent=true", client)
        self.assertEqual(recent.status_code, 200, recent.text)
        self.assertEqual([event["sequence"] for event in recent.json()["events"]], sequences[-15:])

        cancel = await self.post(self.scan + f"/recommendation-runs/{run_id}/cancel", {}, client)
        self.assertEqual(cancel.status_code, 200, cancel.text)
        self.assertEqual(cancel.json()["status"], "cancelling")
        release.set()
        self.assertTrue(await asyncio.to_thread(finished.wait, 3))
        path = self.scan + f"/recommendation-runs/{run_id}?after={sequences[-1]}&limit=200"
        for _ in range(20):
            terminal = await self.get(path, client)
            if terminal.json().get("status") != "cancelling":
                break
            await asyncio.sleep(.05)
        self.assertEqual(terminal.status_code, 200, terminal.text)
        self.assertEqual(terminal.json()["status"], "cancelled")
        self.assertGreater(terminal.json()["last_sequence"], sequences[-1])
        self.assertEqual(terminal.json()["events"][-1]["kind"], "cancelled")
        self.assertEqual(terminal.json()["rounds"], 101)
        self.assertEqual(terminal.json()["queries"], 605)
        self.assertEqual(terminal.json()["input_tokens"], 6050)
        self.assertEqual(terminal.json()["output_tokens"], 855)
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), snapshot_before)

        exported = await self.get(export_path, client)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertIn("text/html", exported.headers["content-type"])
        self.assertEqual(exported.headers["content-disposition"], f'attachment; filename="historial-tecnico-{run_id}.html"')
        self.assertIn("<dt>Estado final</dt><dd>Cancelada</dd>", exported.text)
        self.assertIn("<dt>Rondas Bedrock</dt><dd>101</dd>", exported.text)
        self.assertIn("<dt>Consultas MCP</dt><dd>605</dd>", exported.text)
        self.assertIn("<dt>Tokens de entrada</dt><dd>6050</dd>", exported.text)
        self.assertIn("<dt>Tokens de salida</dt><dd>855</dd>", exported.text)
        self.assertIn("Consulta sintética 1 &lt;revisión&gt;", exported.text)
        self.assertIn("Consulta sintética 605", exported.text)
        self.assertIn('<a href="https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html">', exported.text)
        self.assertEqual(exported.text.count("<tr data-sequence="), terminal.json()["last_sequence"])
        self.assertEqual((await self.get(export_path.replace(ACCOUNT, ACCOUNT_B, 1), client)).status_code, 404)

    async def test_async_run_rejects_only_documented_provider_output_ceiling(self):
        with patch('backend.recommendations.execution.public_model_limits', return_value={
            "max_context_tokens": 100_000, "max_output_tokens": 1024,
            "inference_timeout_seconds": 30, "source_url": "https://provider.example/fixture",
        }):
            client = await self.client_for(MODEL, recommendation_runner=lambda *_args, **_kwargs: self.fail(
                "No debe iniciar el runner para una salida superior al máximo del proveedor"))
            response = await self.post(self.scan + "/recommendation-runs", {
                "confirm": True, "execution_settings": {"mode": "custom", "max_rounds": 12,
                    "max_queries": 18, "max_seconds": 180, "max_total_tokens": 128000,
                    "max_estimated_cost_usd": None, "read_timeout_seconds": 600,
                    "max_output_tokens": 1025},
            }, client)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual((await self.get(self.scan + "/recommendation-runs", client)).json(), [])

    async def test_async_run_rejects_invalid_settings_without_creating_a_run(self):
        client = await self.client_for(MODEL, recommendation_runner=lambda *_args, **_kwargs: self.fail(
            "No debe iniciarse inferencia con límites inválidos"))
        for settings in (
            {"mode": "custom", "max_rounds": 0},
            {"mode": "custom", "max_output_tokens": 0},
            {"mode": "custom", "unexpected": 1},
        ):
            response = await self.post(self.scan + "/recommendation-runs", {
                "confirm": True, "execution_settings": settings,
            }, client)
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual((await self.get(self.scan + "/recommendation-runs", client)).json(), [])

    async def test_async_run_can_be_cancelled_before_worker_starts_and_stays_terminal(self):
        class DeferredExecutor:
            instances = []

            def __init__(self, **_kwargs):
                self.job = None
                self.instances.append(self)

            def submit(self, function, *args):
                self.job = (function, args)

            def shutdown(self, **_kwargs):
                pass

        runner_calls = []
        client = await self.client_for(MODEL, recommendation_runner=lambda *args, **kwargs: runner_calls.append(
            (args, kwargs)))
        with patch.object(integration_api, "ThreadPoolExecutor", DeferredExecutor):
            started = await self.post(self.scan + "/recommendation-runs", {"confirm": True}, client)
            self.assertEqual(started.status_code, 202, started.text)
            run_id = started.json()["run_id"]
            executor, = DeferredExecutor.instances
            self.assertIsNotNone(executor.job)

            cancelling = await self.post(self.scan + f"/recommendation-runs/{run_id}/cancel", {}, client)
            self.assertEqual(cancelling.status_code, 200, cancelling.text)
            self.assertEqual(cancelling.json()["status"], "cancelling")

            function, args = executor.job
            function(*args)
            terminal = await self.get(self.scan + f"/recommendation-runs/{run_id}?after=0", client)
            self.assertEqual(terminal.status_code, 200, terminal.text)
            self.assertEqual(terminal.json()["status"], "cancelled")
            self.assertEqual(terminal.json()["events"][-1]["kind"], "cancelled")
            again = await self.post(self.scan + f"/recommendation-runs/{run_id}/cancel", {}, client)
            self.assertEqual(again.status_code, 200, again.text)
            self.assertEqual(again.json()["status"], "cancelled")
        self.assertEqual(runner_calls, [])

    async def test_hito_iv_inference_connections_keep_identity_and_archived_provenance(self):
        diagnostic_arn = f"arn:aws:iam::{ACCOUNT}:role/DiagnosticRole"
        self.report = deepcopy(self.report)
        self.report["scan_id"] = "scan-hito-iv-provenance"
        self.scan = f"/accounts/{ACCOUNT}/scans/{self.report['scan_id']}"
        self.endpoint = self.scan + "/recommendations"
        summary = {"id": self.report["scan_id"], "name": "Revisión IV sintética",
                   "account_id": ACCOUNT, "region": REGION, "started_at": self.report["started_at"],
                   "finished_at": self.report["finished_at"], "status": self.report["scan_status"]}
        self.original = json.dumps({"name": summary["name"], "report": self.report, "review_events": [],
            "diagnostic_identity_arn": diagnostic_arn, "recommendations": []},
            ensure_ascii=False, separators=(",", ":")).encode()
        self.store.save_scan(summary, self.original)

        secrets = {"access_key_id": "IV_SYNTHETIC_ACCESS", "secret_access_key": "IV_SYNTHETIC_PRIVATE",
                   "session_token": "IV_SYNTHETIC_SESSION"}
        verified = []
        listed = []
        runner_calls = []

        def verifier(**kwargs):
            verified.append(kwargs)
            return {"account_id": ACCOUNT_INFERENCE, "arn": f"arn:aws:iam::{ACCOUNT_INFERENCE}:role/InferenceRole",
                    "principal": f"arn:aws:iam::{ACCOUNT_INFERENCE}:role/InferenceRole"}

        def model_lister(**kwargs):
            listed.append(kwargs)
            return {"identity_arn": f"arn:aws:iam::{ACCOUNT_INFERENCE}:role/OtherRole", "region": REGION,
                    "count": 0, "models": [], "warnings": []}

        def runner(report, config, *, evaluated_account, provenance, guidance_enabled=False, **kwargs):
            runner_calls.append((report, config, evaluated_account, provenance, guidance_enabled, kwargs))
            if len(runner_calls) == 2:
                return {"status": "failed", "generated_at": "2026-12-09T00:00:02Z", "model_id": config.model_id,
                        "items": [], "error": {"code": "InferenceUnavailable", "message": "Fallo sintético."},
                        "usage_status": "unknown"}
            return {"status": "completed_empty", "generated_at": "2026-12-09T00:00:01Z", "model_id": config.model_id,
                    "items": [], "usage": {"input_tokens": 12, "output_tokens": 4},
                    "usage_status": "measured", "guidance_enabled": guidance_enabled}

        client = await self.client_for(MODEL, recommendation_runner=runner, inference_verifier=verifier,
                                       inference_model_lister=model_lister)
        temp = await self.post("/inference/connections", {"credential_source": "temporary", "region": REGION,
            **secrets, "alias": "temporal sintética"}, client)
        self.assertEqual(temp.status_code, 201, temp.text)
        temp_connection = temp.json()
        self.assertEqual(temp_connection["state"], "verified")
        self.assertEqual(verified[0]["temporary_credentials"].access_key_id, secrets["access_key_id"])
        for secret in secrets.values():
            self.assertNotIn(secret, temp.text)
        mismatch = await self.get(f"/inference/connections/{temp_connection['id']}/models", client)
        self.assertEqual((mismatch.status_code, mismatch.json()["error"]["code"]),
                         (409, "InferenceIdentityChanged"))
        entries = (await self.get("/inference/connections", client)).json()
        self.assertEqual(next(row for row in entries if row["id"] == temp_connection["id"])["state"], "expired")
        self.assertEqual(len(listed), 1)
        expired = await self.get(f"/inference/connections/{temp_connection['id']}/models", client)
        self.assertEqual((expired.status_code, expired.json()["error"]["code"]),
                         (401, "InferenceCredentialsUnavailable"))
        self.assertEqual(len(listed), 1)

        inference_arn = f"arn:aws:iam::{ACCOUNT_INFERENCE}:role/InferenceRole"
        profile = await self.post("/inference/connections", {"credential_source": "profile", "profile": "qa-inferencia",
            "region": REGION, "alias": "inferencias QA"}, client)
        self.assertEqual(profile.status_code, 201, profile.text)
        conn = profile.json()
        self.assertEqual(conn["identity_arn"], inference_arn)
        models = {"identity_arn": inference_arn, "region": REGION, "count": 1,
                  "models": [{"model_id": MODEL}], "warnings": []}
        # A matching model-list identity is returned with its advertised model list.
        client2 = await self.client_for(MODEL, recommendation_runner=runner, inference_verifier=verifier,
                                        inference_model_lister=lambda **kwargs: models)
        # Connection metadata is app-local, so register the profile in this app as well.
        profile2 = await self.post("/inference/connections", {"credential_source": "profile", "profile": "qa-inferencia",
            "region": REGION}, client2)
        self.assertEqual((await self.get(f"/inference/connections/{profile2.json()['id']}/models", client2)).json(), models)

        before = await self.get(self.scan, client)
        self.assertNotIn(diagnostic_arn, before.text)
        self.assertNotIn("diagnostic_identity_arn", before.text)
        original_bytes = self.store.get_scan(ACCOUNT, self.report["scan_id"])
        for guidance_enabled in (False, True):
            generated = await self.post(self.endpoint, {"confirm": True, "inference_connection_id": profile2.json()["id"],
                "model_id": MODEL, "guidance_enabled": guidance_enabled}, client2)
            self.assertEqual(generated.status_code, 200, generated.text)
            if guidance_enabled:
                self.assertEqual(generated.json()["status"], "failed")
                self.assertEqual(generated.json()["error"]["code"], "InferenceUnavailable")
            else:
                self.assertEqual(generated.json()["status"], "completed_empty")
        self.assertEqual(len(runner_calls), 2)
        for call, enabled in zip(runner_calls, (False, True)):
            report, config, evaluated_account, provenance, guidance, kwargs = call
            self.assertEqual((report["scan_id"], evaluated_account, config.model_id, guidance),
                             (self.report["scan_id"], ACCOUNT, MODEL, enabled))
            self.assertEqual(provenance.diagnostic_identity_arn, diagnostic_arn)
            self.assertEqual(provenance.provenance_source, "stored_scan")
            self.assertEqual(kwargs["expected_inference_principal"], inference_arn)
        runs = await self.get(self.scan + "/recommendation-runs", client2)
        self.assertEqual([run["guidance_enabled"] for run in runs.json()], [True, False])
        self.assertEqual((await self.get(self.endpoint, client2)).json()["status"], "failed")
        self.assertEqual(self.store.get_scan(ACCOUNT, self.report["scan_id"]), original_bytes)
        deleted = await client2.request("DELETE", PREFIX + f"/inference/connections/{profile2.json()['id']}",
                                        json={}, headers={"Origin": ORIGIN})
        self.assertEqual(deleted.json(), {"deleted": True, "id": profile2.json()["id"]})

    async def test_hito_iv_profile_connections_require_local_loopback(self):
        verified = []

        def verifier(**kwargs):
            verified.append(kwargs)
            return {"account_id": ACCOUNT_INFERENCE, "arn": f"arn:aws:iam::{ACCOUNT_INFERENCE}:role/InferenceRole"}

        app = create_app(store=self.store, inference_verifier=verifier, local_profiles=True)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        remote = AsyncClient(transport=ASGITransport(app=app, client=("198.51.100.2", 1234)), base_url=ORIGIN)
        self.addAsyncCleanup(remote.aclose)
        denied = await remote.post(PREFIX + "/inference/connections", json={"credential_source": "profile",
            "profile": "qa-inferencia", "region": REGION}, headers={"Origin": ORIGIN})
        self.assertEqual((denied.status_code, denied.json()["error"]["code"]), (403, "LocalInferenceOnly"))
        self.assertEqual(verified, [])

        disabled_app = create_app(store=self.store, inference_verifier=verifier, local_profiles=False)
        disabled_lifespan = disabled_app.router.lifespan_context(disabled_app)
        await disabled_lifespan.__aenter__()
        self.addAsyncCleanup(disabled_lifespan.__aexit__, None, None, None)
        local = AsyncClient(transport=ASGITransport(app=disabled_app), base_url=ORIGIN)
        self.addAsyncCleanup(local.aclose)
        refused = await local.post(PREFIX + "/inference/connections", json={"credential_source": "profile",
            "profile": "qa-inferencia", "region": REGION}, headers={"Origin": ORIGIN})
        self.assertEqual((refused.status_code, refused.json()["error"]["code"]), (403, "LocalProfilesDisabled"))
        self.assertEqual(verified, [])

    async def test_historical_stored_recommendations_remain_readable(self):
        legacy_report = deepcopy(self.report)
        legacy_report['scan_id'] = 'scan-legacy-recs'
        archive(self.store, legacy_report)
        self.store.save_recommendations(ACCOUNT, 'scan-legacy-recs', {
            'status': 'completed',
            'model_id': 'legacy.model',
            'generated_at': '2026-12-02T10:00:00+00:00',
            'usage': {'input_tokens': 42, 'output_tokens': 23},
            'items': [{
                'id': 'REC-1',
                'finding': 'Hallazgo histórico',
                'action': 'Revisar etiqueta',
                'reason': 'Evidencia previa',
                'priority': 'low',
                'origin': 'ai',
                'measurement_refs': ['RES-01-M01'],
                'unit_refs': ['u-1'],
                'resource_refs': ['r-1'],
                'evidence_refs': ['e-1'],
                'practices': [{'id': 'MP-001', 'title': 'Etiquetado', 'url': 'https://docs.aws.amazon.com/tag-editor/latest/userguide/tagging.html'}],
            }],
        })
        response = await self.get(f"/accounts/{ACCOUNT}/scans/scan-legacy-recs/recommendations")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['status'], 'completed')
        self.assertIsNone(data['orientation'])
        self.assertIsNone(data['guidance_enabled'])
        self.assertIsNone(data['items'][0]['type'])
        self.assertEqual(data['items'][0]['priority'], 'low')

    async def test_technical_history_exports_research_trace_context_breakdown_and_keeps_legacy_compatibility(self):
        finished = Event()
        doc_url = "https://docs.aws.amazon.com/s3/latest/userguide/bucket-encryption.html"
        query_text = "Amazon S3 default encryption SSE-KMS bucket key"
        rejected_marker = "synthetic-private-marker"

        def runner(report, config, *, evaluated_account, provenance, guidance_enabled,
                   execution_settings, event_callback, cancel_requested):
            event_callback({
                "kind": "bedrock_started",
                "label": "Ronda Bedrock iniciada",
                "rounds": 1,
                "queries": 0,
            })
            event_callback({
                "kind": "bedrock_finished",
                "label": "Ronda Bedrock finalizada",
                "rounds": 1,
                "queries": 0,
                "input_tokens": 1200,
                "output_tokens": 180,
                "usage_status": "measured",
                "round_input_tokens": 1200,
                "round_output_tokens": 180,
                "duration_ms": 640,
            })
            event_callback({
                "kind": "mcp_search",
                "label": "Búsqueda de documentación pública",
                "rounds": 1,
                "queries": 1,
                "query": query_text,
                "measurement_id": "SEG-01-06",
                "finding_ref": "F-001",
                "search_params": {"limit": 6, "topics": ["reference_documentation"]},
                "duration_ms": 215,
                "results_count": 2,
            })
            event_callback({
                "kind": "mcp_tool_rejected",
                "label": "Ajusta los parámetros a los admitidos por la herramienta documental.",
                "rounds": 1,
                "queries": 1,
                "query": rejected_marker,
                "search_params": {"topics": [rejected_marker]},
                "read_params": {"source_id": rejected_marker},
            })
            event_callback({
                "kind": "mcp_source",
                "label": "Fuente pública encontrada",
                "rounds": 1,
                "queries": 1,
                "source_id": "src_s3_kms",
                "title": "Amazon S3 Bucket Encryption",
                "url": doc_url,
                "measurement_id": "SEG-01-06",
                "finding_ref": "F-001",
            })
            event_callback({
                "kind": "mcp_read",
                "label": "Lectura de documentación pública",
                "rounds": 1,
                "queries": 2,
                "source_id": "src_s3_kms",
                "title": "Amazon S3 Bucket Encryption",
                "url": doc_url,
                "read_params": {"start_index": 0, "max_length": 15000, "returned_length": 12800},
                "duration_ms": 310,
            })
            finished.set()
            return {
                "status": "completed",
                "generated_at": "2026-12-10T12:00:00Z",
                "model_id": config.model_id,
                "guidance_enabled": guidance_enabled,
                "items": [{
                    "id": "rec_000",
                    "origin": "ai",
                    "type": "SUPPORTED_OPPORTUNITY",
                    "action": "Configurar SSE-KMS con Bucket Key.",
                    "finding": "Cifrado por defecto observado.",
                    "reason": "Reduce llamadas a KMS manteniendo control de claves.",
                    "priority": "medium",
                    "measurement_refs": ["SEG-01-06"],
                    "unit_refs": ["u-1"],
                    "resource_refs": ["r-1"],
                    "evidence_refs": ["e-1"],
                    "practices": [{"id": "src_s3_kms", "title": "Amazon S3 Bucket Encryption", "url": doc_url}],
                }],
                "limitations": [],
                "no_recommendations_reason": "",
                "usage": {"input_tokens": 2500, "output_tokens": 520},
                "usage_status": "measured",
                "usage_detail": {"input_tokens": 2500, "output_tokens": 520, "total_tokens": 3020},
                "rounds": 2,
                "queries": 2,
                "latency_ms": 1450,
                "versions": {
                    "engine_version": "mcp-2.0",
                    "prompt_version": "mcp-prompt-2.0",
                    "schema_version": "mcp-output-1.0",
                    "guidance_version": "measurement-guidance-1.0",
                },
                "attempts": [
                    {
                        "attempt_number": 1,
                        "input_tokens": 1200,
                        "output_tokens": 180,
                        "total_tokens": 1380,
                        "usage_status": "measured",
                        "latency_ms": 640,
                        "stop_reason": "tool_use",
                    },
                    {
                        "attempt_number": 2,
                        "input_tokens": 1300,
                        "output_tokens": 340,
                        "total_tokens": 1640,
                        "usage_status": "measured",
                        "latency_ms": 810,
                        "stop_reason": "end_turn",
                    },
                ],
                "context_breakdown": {
                    "estimation_method": "utf8_bytes_div_4",
                    "is_estimated": True,
                    "sanitized_diagnostic_bytes": 4800,
                    "sanitized_diagnostic_estimated_tokens": 1200,
                    "system_prompt_bytes": 2400,
                    "system_prompt_estimated_tokens": 600,
                    "tool_schemas_bytes": 1600,
                    "tool_schemas_estimated_tokens": 400,
                    "guidance_bytes": 0,
                    "guidance_estimated_tokens": 0,
                    "document_results_bytes": 13200,
                    "document_results_estimated_tokens": 3300,
                    "accumulated_history_bytes": 18400,
                    "accumulated_history_estimated_tokens": 4600,
                    "scope": "last_bedrock_request",
                    "request_body_bytes": 22500,
                    "request_body_estimated_tokens": 5625,
                },
                "sources": [
                    {"id": "src_s3_kms", "title": "Amazon S3 Bucket Encryption", "url": doc_url},
                    {"id": "src_s3_extra", "title": "Amazon S3 Extra Doc", "url": "https://docs.aws.amazon.com/s3/latest/userguide/extra.html"},
                ],
                "research_trace": {
                    "rejections": [{"round": 1, "tool": "document_search", "code": "MCPArgumentsRejected"}],
                    "searches": [{
                        "query": query_text,
                        "measurement_id": "SEG-01-06",
                        "finding_ref": "F-001",
                        "params": {"limit": 6, "topics": ["reference_documentation"]},
                        "duration_ms": 215,
                        "results_count": 2,
                        "returned_source_ids": ["src_s3_kms", "src_s3_extra"],
                    }],
                    "reads": [{
                        "source_id": "src_s3_kms",
                        "url": doc_url,
                        "title": "Amazon S3 Bucket Encryption",
                        "start_index": 0,
                        "requested_max_length": 15000,
                        "returned_length": 12800,
                        "duration_ms": 310,
                    }],
                    "retrieved_source_ids": ["src_s3_kms", "src_s3_extra"],
                    "read_source_ids": ["src_s3_kms"],
                    "used_source_ids": ["src_s3_kms"],
                },
                "cost_estimate": {"status": "calculated", "estimated_cost_usd": 0.0153},
            }

        client = await self.client_for(MODEL, recommendation_runner=runner)
        started = await self.post(self.scan + "/recommendation-runs", {"confirm": True}, client)
        self.assertEqual(started.status_code, 202, started.text)
        run_id = started.json()["run_id"]
        self.assertTrue(await asyncio.to_thread(finished.wait, 3))
        for _ in range(20):
            polled = await self.get(self.scan + f"/recommendation-runs/{run_id}?after=0", client)
            if polled.json()["status"] == "completed":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(polled.status_code, 200, polled.text)
        archived_result = polled.json()["result"]
        self.assertEqual(archived_result["versions"]["engine_version"], "mcp-2.0")
        self.assertEqual(archived_result["versions"]["prompt_version"], "mcp-prompt-2.0")
        self.assertTrue(archived_result["context_breakdown"]["is_estimated"])
        self.assertEqual(archived_result["research_trace"]["used_source_ids"], ["src_s3_kms"])
        self.assertEqual(len(archived_result["attempts"]), 2)

        exported = await self.get(self.scan + f"/recommendation-runs/{run_id}/technical-history", client)
        self.assertEqual(exported.status_code, 200, exported.text)
        html = exported.text
        self.assertIn("mcp-2.0", html)
        self.assertIn("mcp-prompt-2.0", html)
        self.assertIn(f"Consulta: {query_text}", html)
        self.assertIn("Parámetros búsqueda:", html)
        self.assertIn("reference_documentation", html)
        self.assertIn("Parámetros lectura:", html)
        self.assertIn("12800", html)
        self.assertIn("Duración: 215 ms", html)
        self.assertIn("Duración: 310 ms", html)
        self.assertIn("Desglose del contexto (estimado vs. tokens medidos)", html)
        self.assertIn("utf8_bytes_div_4", html)
        self.assertIn("tokens reales medidos por Bedrock", html)
        self.assertIn("Las filas que incluyen otras partidas se solapan", html)
        self.assertIn("22500", html)
        self.assertIn("MCPArgumentsRejected", html)
        self.assertNotIn(rejected_marker, html)
        self.assertIn("Detalle por ronda Bedrock", html)
        self.assertIn("Trazabilidad documental", html)
        self.assertIn("Recuperada, Leída, Utilizada", html)
        self.assertIn("Lecturas documentales", html)

        # Compatibility with legacy archived runs that do not have research_trace/context_breakdown/attempts.
        def legacy_runner(report, config, *, evaluated_account, provenance, guidance_enabled):
            return {
                "status": "completed_empty",
                "generated_at": "2026-12-09T00:00:00Z",
                "model_id": config.model_id,
                "items": [],
                "limitations": [],
                "no_recommendations_reason": "Ejecución histórica sin campos v2.",
                "usage": {"input_tokens": 50, "output_tokens": 10},
                "usage_status": "measured",
                "usage_detail": {"input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
            }

        legacy_client = await self.client_for(MODEL, recommendation_runner=legacy_runner)
        legacy_resp = await self.post(self.endpoint, {"confirm": True}, legacy_client)
        self.assertEqual(legacy_resp.status_code, 200, legacy_resp.text)
        legacy_run_id = legacy_resp.json()["run_id"]
        legacy_export = await self.get(self.scan + f"/recommendation-runs/{legacy_run_id}/technical-history", legacy_client)
        self.assertEqual(legacy_export.status_code, 200, legacy_export.text)
        self.assertNotIn("Desglose del contexto", legacy_export.text)
        self.assertNotIn("Trazabilidad documental", legacy_export.text)
        self.assertNotIn("Detalle por ronda Bedrock", legacy_export.text)

    async def test_technical_history_escapes_xss_in_queries_params_titles_and_versions(self):
        from backend.reporting.recommendation_history import render_recommendation_history
        import backend.api.integration_schemas as schemas

        xss_query = 'Amazon S3 <script>alert("q")</script> encryption'
        xss_title = 'Guide "<script>alert(1)</script>" <tag>'
        xss_version = 'mcp-2.0"<script>alert("v")</script>'
        run = schemas.RecommendationRun(
            run_id="rr_xss_test",
            account_id=ACCOUNT,
            scan_id=self.report["scan_id"],
            status="completed",
            generated_at="2026-12-10T00:00:00Z",
            model_id=MODEL,
            guidance_enabled=False,
            requested_settings={"mode": "default"},
            effective_limits={"mode": "default"},
            last_sequence=2,
            elapsed_seconds=1.25,
            rounds=1,
            queries=2,
            input_tokens=100,
            output_tokens=20,
            usage_status="measured",
            events=[
                schemas.RecommendationEvent(
                    sequence=1,
                    kind="mcp_search",
                    label='Búsqueda <script>alert("l")</script>',
                    elapsed_seconds=0.5,
                    query=xss_query,
                    search_params={"topics": ['<script>alert("sp")</script>'], "limit": 5},
                ),
                schemas.RecommendationEvent(
                    sequence=2,
                    kind="mcp_read",
                    label="Lectura pública",
                    elapsed_seconds=1.0,
                    source_id="src_xss",
                    title=xss_title,
                    url="https://docs.aws.amazon.com/s3/latest/userguide/Welcome.html",
                    read_params={"note": '<script>alert("rp")</script>', "start_index": 0},
                ),
            ],
            result=schemas.Recommendations(
                enabled=True,
                run_id="rr_xss_test",
                status="completed_empty",
                generated_at="2026-12-10T00:00:00Z",
                model_id=MODEL,
                versions={
                    "engine_version": xss_version,
                    "prompt_version": 'v2"<img src=x>',
                    "schema_version": "s2",
                    "guidance_version": "g2",
                },
                sources=[{
                    "id": "src_xss",
                    "title": xss_title,
                    "url": "https://docs.aws.amazon.com/s3/latest/userguide/Welcome.html",
                }],
                research_trace={
                    "retrieved_source_ids": ["src_xss", 42],
                    "read_source_ids": ["src_xss"],
                    "used_source_ids": [],
                    "reads": [{
                        "source_id": "src_xss",
                        "title": xss_title,
                        "url": "https://docs.aws.amazon.com/s3/latest/userguide/Welcome.html",
                        "start_index": 0,
                        "requested_max_length": 5000,
                        "returned_length": 1000,
                        "duration_ms": 120,
                    }],
                },
            ),
        )

        html = "".join(render_recommendation_history(run, lambda _after: run))
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img src=x>", html)
        self.assertIn("&lt;script&gt;alert(&quot;q&quot;)&lt;/script&gt;", html)
        self.assertIn("&lt;script&gt;alert(&quot;v&quot;)&lt;/script&gt;", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("&lt;script&gt;alert(\\&quot;sp\\&quot;)&lt;/script&gt;", html)
        self.assertIn("&lt;script&gt;alert(\\&quot;rp\\&quot;)&lt;/script&gt;", html)
        self.assertIn("<td>42</td>", html)

        # Defense-in-depth: mcp_query_blocked events strip query and search_params in recommendation_event.
        import threading
        finished = threading.Event()

        def blocked_runner(report, config, *, evaluated_account, provenance, guidance_enabled, event_callback=None, **_kw):
            if event_callback:
                event_callback({
                    "kind": "mcp_query_blocked",
                    "label": "Consulta MCP bloqueada por protección de privacidad",
                    "query": "secret-leaked-query",
                    "search_params": {"topics": ["general"]},
                    "measurement_id": "SEG-04",
                })
            finished.set()
            return {
                "status": "failed",
                "generated_at": "2026-12-10T00:00:00Z",
                "model_id": config.model_id,
                "items": [],
                "error": {"code": "SensitiveDataLeakBlocked", "message": "Bloqueado."},
                "usage_status": "unknown",
            }

        client = await self.client_for(MODEL, recommendation_runner=blocked_runner)
        started = await self.post(self.scan + "/recommendation-runs", {"confirm": True}, client)
        self.assertEqual(started.status_code, 202, started.text)
        run_id = started.json()["run_id"]
        self.assertTrue(await asyncio.to_thread(finished.wait, 3))
        polled = await self.get(self.scan + f"/recommendation-runs/{run_id}?after=0", client)
        self.assertEqual(polled.status_code, 200, polled.text)
        blocked_events = [e for e in polled.json()["events"] if e["kind"] == "mcp_query_blocked"]
        self.assertEqual(len(blocked_events), 1)
        self.assertIsNone(blocked_events[0].get("query"))
        self.assertIsNone(blocked_events[0].get("search_params"))
        self.assertNotIn("secret-leaked-query", polled.text)



