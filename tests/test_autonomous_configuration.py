"""Offline integration from the frontend request builder through Bedrock Converse."""

import asyncio
from hashlib import sha256
import json
import shutil
import subprocess
from unittest import IsolatedAsyncioTestCase

from httpx import ASGITransport, AsyncClient

from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from backend.recommendations.autonomous import EVIDENCE_PROMPT, PROMPT, REPAIR_PROMPT, REVIEW_PROMPT
from backend.recommendations.autonomous_settings import DEFAULTS, ORIENTATION
from backend.recommendations.mcp_e6_adapter import prepare_e6_input, run_mcp_recommendations
from scripts.v2_int_01.freeze import FIXTURES
from strands.tools.mcp.mcp_agent_tool import MCPAgentTool
from mcp.types import Tool
from test_mcp_engine import ACCOUNT_INFERENCE, SOURCE_ID, SOURCE_URL, _MCP, _Runtime, _Session, _response, _tool
from test_strands_grounded import _passage_id

ORIGIN = "http://127.0.0.1:8830"
SONNET = "global.anthropic.claude-sonnet-5-5"
NOVA = DEFAULTS["verifier_model_id"]
HAIKU_45 = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
REGION = "us-east-1"
DOC_TEXT = "A documented control applies when the service configuration uses the matching condition."
DOC_ID = "src_doc_" + sha256(SOURCE_URL.encode()).hexdigest()[:16]
DOC_PASSAGE = "psg_" + sha256(json.dumps([DOC_ID, "search", None, DOC_TEXT], separators=(",", ":")).encode()).hexdigest()[:24]
KNOWLEDGE_PASSAGE = _passage_id(SOURCE_ID, "search", "Public documentation context.")


class Documentation(_MCP):
    def list_tools_sync(self):
        schemas = {"search_documentation": {"search_phrase": {}}, "read_documentation": {"url": {}}}
        return [MCPAgentTool(Tool(name=name, inputSchema={"type": "object", "properties": properties}), self)
                for name, properties in schemas.items()]

    async def call_tool_async(self, *, name, arguments, tool_use_id, **kwargs):
        self.search_calls.append(arguments)
        return {"toolUseId": tool_use_id, "status": "success", "content": [], "structuredContent": {
            "search_results": [{"url": SOURCE_URL, "title": "Amazon S3 user guide", "snippet": DOC_TEXT}]}}


def output(items):
    return _response("end_turn", [{"text": json.dumps({
        "recommendations": items, "limitations": [], "no_recommendations_reason": "" if items else "Evidencia insuficiente.",
    })}])


class AutonomousConfigurationTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.report = json.loads((FIXTURES / "e6-report.json").read_bytes())
        case = prepare_e6_input(self.report, origin="sanitized_import", orientation=ORIENTATION)
        self.observation = next({"finding_ref": fact["finding_ref"], "indicator_key": indicator["key"]}
                                for fact in case.full_diagnostic["facts"]
                                for indicator in (fact.get("values") or {}).get("indicators", [])
                                if indicator.get("evidence_refs") and "value" in indicator)
        self.knowledge, self.documentation = _MCP(), Documentation()
        self.runtime = _Runtime([])
        self.session = _Session(self.runtime)
        self.store = MemoryStore()

        def run(report, config, **kwargs):
            return run_mcp_recommendations(report, config, session_factory=lambda _: self.session,
                mcp_client_factory=lambda: self.knowledge, documentation_client_factory=lambda: self.documentation,
                **kwargs)

        def verifier(**kwargs):
            arn = f"arn:aws:iam::{ACCOUNT_INFERENCE}:user/mcp-fixture"
            return {"account_id": ACCOUNT_INFERENCE, "arn": arn, "principal": arn}

        app = create_app(store=self.store, recommendation_model_id=SONNET, inference_profile="qa-inferencia",
                         inference_region=REGION, local_profiles=True, recommendation_runner=run,
                         inference_verifier=verifier)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN, headers={"Origin": ORIGIN})
        self.addAsyncCleanup(self.client.aclose)
        imported = await self.client.post("/api/v1/scans/import", json={"report": self.report, "name": "V2-INT-01"})
        self.assertEqual(imported.status_code, 201, imported.text)
        self.account, self.scan = imported.json()["account_id"], imported.json()["id"]
        self.endpoint = f"/api/v1/accounts/{self.account}/scans/{self.scan}/recommendation-runs"
        response = await self.client.post("/api/v1/inference/connections", json={
            "credential_source": "profile", "profile": "qa-inferencia", "region": REGION})
        self.assertEqual(response.status_code, 201, response.text)
        self.connection = response.json()["id"]

    def proposal(self, passages, **updates):
        return {"action": "Revisar la configuración observada.", "finding": "La configuración requiere una comprobación.",
                "reason": "La documentación describe las condiciones de aplicación.", "priority": "medium",
                "type": "EVIDENCE_CHECK", "grounding": {"observations": [self.observation],
                "technical_claims": [{"statement": "Comprobar el control en la documentación.",
                                      "passage_ids": passages}], "associations": []}, **updates}

    async def start(self, config):
        response = await self.client.post(self.endpoint, json=config)
        self.assertEqual(response.status_code, 202, response.text)
        started = response.json()
        path = self.endpoint + "/" + started["run_id"]
        for _ in range(200):
            poll = await self.client.get(path)
            self.assertEqual(poll.status_code, 200, poll.text)
            current = poll.json()
            if current["status"] not in {"queued", "running", "cancelling"}:
                return started, current, path
            await asyncio.sleep(0.025)
        self.fail(current)

    async def test_frontend_through_both_mcp_and_bedrock_and_history(self):
        if not shutil.which("node"):
            self.skipTest("Node.js is required to run the frontend request builder")
        script = """
            import {DEFAULT_RECOMMENDATION, DEFAULT_EXECUTION, recommendationRequest}
                from './frontend-v4/src/recommendationSettings.ts';
            import {dataLens} from './frontend-v4/src/services.ts';
            const options={...DEFAULT_RECOMMENDATION,inference_connection_id:process.argv[1],
                reasoning_effort:'high',documentation_mcp:'both',review_enabled:true,
                verifier_model_id:DEFAULT_RECOMMENDATION.model_id,verifier_effort:'low'};
            const config={...DEFAULT_EXECUTION,mode:'custom',limits:{
                max_rounds:7,max_queries:4,max_seconds:200,read_timeout_seconds:35,
                max_total_tokens:240000,max_output_tokens:3072,max_estimated_cost_usd:0.8}};
            globalThis.fetch=async (url,init)=>{
                console.log(init.body);
                return Response.json({});
            };
            await dataLens.generateRecommendations('123456789012','scan_fixture',recommendationRequest(options,config));
        """
        result = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", script, self.connection],
                                capture_output=True, text=True, check=True)
        request = json.loads(result.stdout)
        name = self.report["resources"][0]["name"]
        action = "Revisar la configuración de R-001."
        answer = output([self.proposal([KNOWLEDGE_PASSAGE, DOC_PASSAGE, DOC_PASSAGE], action=action)])
        original = answer["output"]["message"]["content"][0]["text"]
        self.runtime.responses = [
            _response("tool_use", [_tool("knowledge", "document_search", {"query": "AWS S3 encryption guidance"}),
                                    _tool("docs", "documentation_search", {"search_phrase": "AWS S3 encryption guide"})]),
            answer,
            _response("end_turn", [{"text": json.dumps({"reviews": [{
                "id": "rec_000", "status": "questioned", "reason": "Debe verificarse la condición técnica."}]})}]),
        ]
        started, done, path = await self.start(request)
        self.assertEqual(done["status"], "completed", done["result"])
        configured = done["result"]
        self.assertEqual(configured["items"][0]["action"], f"Revisar la configuración de {name}.")
        self.assertNotIn(name, json.dumps(self.runtime.requests))
        self.assertNotIn(name, json.dumps([self.knowledge.search_calls, self.documentation.search_calls]))
        self.assertIn(action, json.dumps(self.runtime.requests[-1], ensure_ascii=False))
        archive = self.store.get_recommendation_run(self.account, self.scan, done["run_id"])
        self.assertEqual(archive["items"][0]["action"], action)
        self.assertEqual(archive["original_model_responses"], [original])
        self.assertEqual(started["requested_settings"], request["execution_settings"])
        self.assertEqual(started["requested_configuration"], configured["requested_configuration"])
        self.assertEqual({key: configured["effective_limits"][key] for key in request["execution_settings"] if key != "mode"},
                         {key: value for key, value in request["execution_settings"].items() if key != "mode"})
        self.assertEqual(configured["effective_configuration"]["documentation_mcp"], "both")
        self.assertEqual(configured["versions"]["prompt_version"], "autonomous-prompt-2.0")
        self.assertEqual([r["modelId"] for r in self.runtime.requests], [SONNET] * 3)
        for model_request in self.runtime.requests[:2]:
            self.assertEqual([block["text"] for block in model_request["system"] if "text" in block],
                             [PROMPT, EVIDENCE_PROMPT])
        self.assertEqual(self.runtime.requests[-1]["system"], [{"text": REVIEW_PROMPT}])
        self.assertEqual([r["additionalModelRequestFields"] for r in self.runtime.requests], [
            {"thinking": {"type": "adaptive"}, "output_config": {"effort": effort}} for effort in ["high", "high", "low"]])
        self.assertTrue(all(r["inferenceConfig"]["maxTokens"] == 3072 for r in self.runtime.requests))
        self.assertEqual([c.read_timeout for c in self.session.runtime_configs], [35, 35])
        self.assertEqual([len(self.knowledge.search_calls), len(self.documentation.search_calls)], [1, 1])
        self.assertTrue(configured["inference_config"]["cache_points"][0])
        self.assertNotIn("toolConfig", self.runtime.requests[-1])
        self.assertNotIn("cachePoint", json.dumps(self.runtime.requests[-1]))
        self.assertEqual({row["server"] for row in configured["research_trace"]["passages"]}, {"knowledge", "documentation"})
        self.assertEqual({row["origin"] for row in configured["research_trace"]["passages"]}, {"search"})
        self.assertEqual({p["id"] for p in configured["items"][0]["practices"]}, {SOURCE_ID, DOC_ID})
        self.assertEqual(configured["items"][0]["verification_status"], "questioned")
        self.assertTrue(any(event["stage"] == "technical_verification" for event in done["events"]))
        self.assertEqual(json.loads(self.store.get_scan(self.account, self.scan))["report"], self.report)
        history = await self.client.get(path + "/technical-history")
        self.assertEqual(history.status_code, 200, history.text)
        for marker in ("Configuración solicitada", "Configuración efectiva", "Revisión técnica independiente", "questioned"):
            self.assertIn(marker, history.text)

    async def test_defaults_and_unbounded_without_reviewer(self):
        self.runtime.responses = [output([]), output([])]
        _, bounded, _ = await self.start({"orientation": ORIENTATION, "confirm": True,
                                          "execution_settings": {"mode": "default"}})
        self.assertEqual(bounded["status"], "completed_empty", bounded["result"])
        self.assertEqual(bounded["effective_configuration"]["model_id"], SONNET)
        self.assertEqual(bounded["effective_configuration"]["reasoning_effort"], "high")
        self.assertEqual(bounded["effective_configuration"]["documentation_mcp"], "documentation")
        self.assertFalse(bounded["effective_configuration"]["review_enabled"])
        self.assertEqual(self.runtime.requests[0]["modelId"], SONNET)
        self.assertEqual(self.runtime.requests[0]["additionalModelRequestFields"]["output_config"]["effort"], "high")
        self.assertTrue(bounded["effective_configuration"]["prompt_caching"])
        _, unbounded, _ = await self.start({"orientation": ORIENTATION, "confirm": True,
            "inference_connection_id": self.connection, "model_id": HAIKU_45,
            "execution_settings": {"mode": "unbounded", "prompt_caching": False}})
        self.assertEqual(unbounded["status"], "completed_empty", unbounded["result"])
        request = self.runtime.requests[-1]
        self.assertNotIn("additionalModelRequestFields", request)
        self.assertNotIn("cachePoint", json.dumps(request))
        self.assertIsNone(unbounded["effective_limits"]["max_estimated_cost_usd"])
        self.assertIsNone(unbounded["effective_limits"]["max_rounds"])
        self.assertEqual(request["inferenceConfig"]["maxTokens"], 64000)
        self.assertEqual(self.session.runtime_configs[-1].read_timeout, 3600)
        rejected = await self.client.post(self.endpoint, json={"orientation": ORIENTATION, "confirm": True,
            "inference_connection_id": self.connection, "model_id": HAIKU_45, "reasoning_effort": "medium"})
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(len(self.runtime.requests), 2)

    async def test_nova_review_failure_keeps_valid_work_and_excludes_unknown_reference(self):
        invalid = self.proposal(["psg_nonexistent"])
        self.runtime.responses = [
            _response("tool_use", [_tool("knowledge", "document_search", {"query": "AWS S3 encryption guidance"})]),
            output([self.proposal([KNOWLEDGE_PASSAGE]), invalid]),
            _response("max_tokens", [{"text": "{}"}]),
            _response("max_tokens", [{"text": "{}"}]),
        ]
        _, done, _ = await self.start({"orientation": ORIENTATION, "confirm": True, "documentation_mcp": "knowledge",
                                              "review_enabled": True})
        result = done["result"]
        self.assertEqual(done["status"], "partial", result)
        self.assertEqual([item["verification_status"] for item in result["items"]], ["unverified"])
        self.assertEqual([block["text"] for block in self.runtime.requests[2]["system"] if "text" in block],
                         [REPAIR_PROMPT, EVIDENCE_PROMPT])
        self.assertEqual(self.runtime.requests[-1]["modelId"], NOVA)
        self.assertNotIn("additionalModelRequestFields", self.runtime.requests[-1])
        self.assertIn("rec_001", result["research_trace"]["grounding_recovery"]["batches"][0]["excluded"])

    async def test_cost_limit_prevents_bedrock_and_missing_mcp_does_not_fall_back(self):
        self.documentation.list_tools_sync = lambda: []
        _, missing, _ = await self.start({"orientation": ORIENTATION, "confirm": True, "documentation_mcp": "both"})
        self.assertEqual(missing["result"]["error"]["code"], "MCPPreflightFailed")
        _, limited, _ = await self.start({"orientation": ORIENTATION, "confirm": True, "documentation_mcp": "knowledge",
            "execution_settings": {"mode": "custom", "max_estimated_cost_usd": 0.001, "max_output_tokens": 8192}})
        self.assertEqual(limited["result"]["error"]["code"], "RecommendationCostLimit")
        self.assertEqual(self.runtime.requests, [])
