"""Evidence-First hardening: stage limits, MCP availability, truncation and partial persistence.

Every test uses offline doubles. No Bedrock call is made and no credential is read. Requests sent to the simulated
Bedrock runtime are inspected, not only the final answers.
"""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient
from mcp.types import Tool
from strands.tools.mcp import MCPAgentTool

from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from backend.recommendations.diagnostic_evidence import DiagnosticEvidence, compact_diagnostic
from backend.recommendations.evidence_documentation import (
    DEFAULT_DOCUMENTATION_STDIO, DocumentationKnowledge, make_evidence_knowledge, resolve_documentation_stdio,
)
from backend.recommendations.evidence_first import EvidenceFirstRun
from backend.recommendations.evidence_preflight import (
    STAGE_POLICY, check_mcp_servers, preflight_plan, require_mcp_servers, require_plan, stage_output_tokens,
    stage_plan,
)
from backend.recommendations.execution import ExecutionSettings
from backend.recommendations.inference import DiagnosticProvenance, InferenceConfig, OperationError
from backend.recommendations.mcp_e6_adapter import prepare_e6_input, run_mcp_recommendations
from backend.recommendations.mcp_grounding import Grounding
from scripts.v2_int_01.freeze import FIXTURES
from test_assessment import REGION
from test_evidence_first import EvidenceScenarioRuntime, PUBLIC_SECTION
from test_mcp_engine import SOURCE_ID, _MCP, _Runtime, _Session, _response, _tool

SONNET = "us.anthropic.claude-sonnet-5-5"
HAIKU_55 = "global.anthropic.claude-haiku-5-5"
HAIKU_45 = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
NOVA = "us.amazon.nova-lite-v1:0"
ORIGIN = "http://127.0.0.1:8830"
PREFIX = "/api/v1"
OK_JSON = _response("end_turn", [{"text": '{"status":"ok"}'}], tokens=1000, output_tokens=200)
SCHEMA = {"type": "object", "properties": {"status": {"type": "string"}}, "required": ["status"],
          "additionalProperties": False}


def _report():
    return json.loads((FIXTURES / "e6-report.json").read_text())


def build_run(model_id=SONNET, settings=None, **kwargs):
    run = EvidenceFirstRun(InferenceConfig(profile="fixture", region="us-east-1", model_id=model_id),
                           settings or ExecutionSettings(mode="unbounded"), None, None, "evidence_first", "none",
                           **kwargs)
    case = prepare_e6_input(_report(), origin="sanitized_import", orientation="grounded")
    run.case = case
    run.local_evidence = DiagnosticEvidence(case.full_diagnostic)
    run.diagnostic_index = compact_diagnostic(case.payload)
    run.grounding = Grounding(run.local_evidence, run.passages)
    run.research["grounding_recovery"] = {"diagnostic_sha256": "known", "batches": []}
    run.inference["local_evidence_calls"] = []
    return run


class ResearchRuntime(_Runtime):
    """Scripted research: the scripted rounds first, then a valid final JSON answer."""

    def __init__(self, responses, finding):
        super().__init__(responses)
        self.finding = finding

    def converse(self, **request):
        if self.responses:
            return super().converse(**request)
        self.requests.append(request)
        result = request["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
        basis = {"source_ids": [SOURCE_ID], "passage_ids": [result["passage_id"]], "gaps": []}
        answer = {"research_status": "partial",
                  "families": [{"family": "responsibility_metadata", "finding_refs": [self.finding],
                                "questions": ["¿Qué permite el servicio?"], "conditions": [], "exceptions": [],
                                "contradictions": [], "status": "investigated", **basis}],
                  "findings": [{"finding_ref": self.finding, "status": "investigated", **basis}],
                  "limitations": []}
        return _response("end_turn", [{"text": json.dumps(answer)}])


def research_rounds():
    return [_response("tool_use", [_tool("s", "document_search", {"query": "Amazon S3 documentation"})]),
            _response("tool_use", [_tool("r", "document_read", {"source_id": SOURCE_ID, "max_length": 4000})])]


def investigate(run, runtime, mcp=None):
    mcp = mcp or _MCP(read_handler=lambda *_a, **_k: {"document": PUBLIC_SECTION})
    with run.stack:
        run.prepare_ledger()
        return run.investigate(_Session(runtime), lambda: mcp)


class StagePolicyTests(TestCase):
    def test_an_explicit_user_ceiling_prevails_in_both_directions(self):
        self.assertEqual(stage_output_tokens("evidence_research", 32000, 128000), (32000, "user"))
        self.assertEqual(stage_output_tokens("evidence_research", 6000, 128000), (6000, "user"))
        self.assertEqual(stage_output_tokens("evidence_synthesis", 200000, 64000), (64000, "provider"))

    def test_without_a_user_value_each_stage_uses_its_policy_and_the_provider_may_lower_it(self):
        self.assertEqual(stage_output_tokens("evidence_research", None, 128000), (32768, "stage_default"))
        self.assertEqual(stage_output_tokens("evidence_verification", None, 128000), (4096, "stage_default"))
        self.assertEqual(stage_output_tokens("evidence_research", None, 10000), (10000, "provider"))

    def test_the_plan_reports_requested_versus_effective_per_stage(self):
        models = {"investigator_model_id": SONNET, "synthesizer_model_id": HAIKU_55, "verifier_model_id": NOVA}
        plan = {row["stage"]: row for row in stage_plan(ExecutionSettings(mode="custom", max_output_tokens=20000),
                                                        models)}
        self.assertEqual(plan["evidence_research"]["requested_max_output_tokens"], 20000)
        self.assertEqual(plan["evidence_research"]["effective_max_output_tokens"], 20000)
        self.assertEqual(plan["evidence_verification"]["effective_max_output_tokens"], 10000)  # Nova ceiling
        self.assertEqual(plan["evidence_verification"]["max_output_source"], "provider")
        self.assertEqual(plan["evidence_synthesis"]["effort"], "medium")
        self.assertIsNone(plan["evidence_verification"]["effort"])
        self.assertNotIn("evidence_document_selection", plan)

    def test_limits_that_cannot_complete_the_flow_block_before_any_inference(self):
        models = {"investigator_model_id": SONNET, "synthesizer_model_id": SONNET, "verifier_model_id": SONNET}
        report = preflight_plan(ExecutionSettings(), models, region="us-east-1")  # default preset
        codes = {row["code"] for row in report["issues"] if row["severity"] == "error"}
        self.assertIn("ReadTimeoutTooLow", codes)
        with self.assertRaises(OperationError) as error:
            require_plan(report)
        self.assertEqual(error.exception.code, "EvidenceConfigurationBlocked")
        self.assertEqual(error.exception.status, 422)
        ok = preflight_plan(ExecutionSettings(mode="custom", max_rounds=40, max_queries=30, max_seconds=1800,
                                              max_estimated_cost_usd=1.0, read_timeout_seconds=180), models,
                            region="us-east-1")
        self.assertTrue(ok["ok"], ok["issues"])

    def test_missing_pricing_blocks_a_cost_capped_run_and_caching_support_is_checked(self):
        models = {"investigator_model_id": "us.anthropic.claude-sonnet-unknown", "synthesizer_model_id": SONNET,
                  "verifier_model_id": SONNET}
        settings = ExecutionSettings(mode="custom", max_estimated_cost_usd=1.0, read_timeout_seconds=120)
        self.assertIn("PricingUnavailable",
                      {row["code"] for row in preflight_plan(settings, models, region="us-east-1")["issues"]})
        cached = ExecutionSettings(mode="unbounded", prompt_caching=True)
        nova = {**models, "investigator_model_id": NOVA}
        self.assertIn("CachingToolsUnsupported",
                      {row["code"] for row in preflight_plan(cached, nova, region="us-east-1")["issues"]})
        haiku = {**models, "investigator_model_id": HAIKU_55}
        self.assertTrue(preflight_plan(cached, haiku, region="us-east-1")["ok"])


class StageRequestTests(TestCase):
    """The request sent to Bedrock is the plan: ceiling, effort and output format per stage and model."""

    def direct(self, stage, model_id, settings=None):
        runtime = _Runtime([OK_JSON])
        run = build_run(settings=settings)
        run.session = _Session(runtime)
        run.direct(stage, "Comprueba.", {"finding_refs": []}, SCHEMA, model_id=model_id)
        return run, runtime.requests[0]

    def test_user_ceiling_above_the_old_internal_cap_reaches_bedrock(self):
        _, request = self.direct("evidence_synthesis", SONNET, ExecutionSettings(mode="custom", max_output_tokens=20000))
        self.assertEqual(request["inferenceConfig"]["maxTokens"], 20000)

    def test_stage_defaults_and_effort_per_model(self):
        cases = (
            ("evidence_synthesis", SONNET, 24576, "medium", True),
            ("evidence_verification", SONNET, 4096, "medium", True),
            ("evidence_synthesis", HAIKU_55, 24576, "medium", True),
            ("evidence_synthesis", HAIKU_45, 24576, None, True),   # Haiku 4.5 has no effort parameter
            ("evidence_synthesis", NOVA, 10000, None, False),      # provider ceiling, text JSON, no effort
        )
        for stage, model_id, tokens, effort, schema in cases:
            with self.subTest(stage=stage, model_id=model_id):
                run, request = self.direct(stage, model_id)
                self.assertEqual(request["modelId"], model_id)
                self.assertEqual(request["inferenceConfig"]["maxTokens"], tokens)
                self.assertEqual(request.get("outputConfig", {}).get("effort"), effort)
                self.assertEqual("textFormat" in request.get("outputConfig", {}), schema)
                self.assertNotIn("toolConfig", request)
                record = run.evidence_ledger["stages"][-1]
                self.assertEqual((record["max_output_tokens"], record["caching"]), (tokens, False))
                self.assertIn("max_output_source", record)

    def test_truncated_direct_answer_is_explained_persisted_and_not_retried(self):
        archived = []
        runtime = _Runtime([_response("max_tokens", [{"text": '{"status":'}], tokens=900, output_tokens=24576)])
        run = build_run(settings=ExecutionSettings(mode="custom", max_rounds=10))
        run.session = _Session(runtime)
        run.checkpoint_callback = archived.append
        with self.assertRaises(OperationError) as error:
            run.direct("evidence_synthesis", "Comprueba.", {}, SCHEMA)
        self.assertEqual(error.exception.code, "RecommendationOutputTokenLimit")
        self.assertIn("24576", error.exception.message)
        self.assertIn("stage_default", error.exception.message)
        self.assertEqual(len(runtime.requests), 1)
        record = run.evidence_ledger["stages"][-1]
        self.assertEqual((record["status"], record["error_code"]), ("failed", "RecommendationOutputTokenLimit"))
        self.assertEqual(record["usage_detail"]["output_tokens"], 24576)
        self.assertEqual(archived[-1]["checkpoint"], True)  # failed stage still leaves a checkpoint

    def test_tokens_cache_cost_and_errors_are_recorded_per_stage(self):
        usage = {"inputTokens": 120000, "outputTokens": 3000, "totalTokens": 123000 + 5000,
                 "cacheReadInputTokens": 5000, "cacheWriteInputTokens": 0}
        runtime = _Runtime([{**OK_JSON, "usage": usage}])
        run = build_run(HAIKU_55)
        run.session = _Session(runtime)
        run.direct("evidence_synthesis", "Comprueba.", {}, SCHEMA, model_id=HAIKU_55)
        record = run.evidence_ledger["stages"][-1]
        detail = record["usage_detail"]
        self.assertEqual((detail["input_tokens"], detail["output_tokens"]), (120000, 3000))
        self.assertEqual(detail["cache_read_input_tokens"], 5000)
        # 125K prompt tokens: the long-context tier applies to this request only.
        expected = (120000 * 0.50 + 3000 * 2.50 + 5000 * 0.05) / 1e6
        self.assertAlmostEqual(run.attempts[0].estimated_cost_usd, expected, places=6)
        self.assertAlmostEqual(run.execution_cost(run.usage)["estimated_cost_usd"], expected, places=6)
        self.assertAlmostEqual(record["cost_estimate"]["estimated_cost_usd"], expected, places=6)


class ResearchStageTests(TestCase):
    def finding(self, run):
        return run.case.payload["facts"][0]["finding_ref"]

    def research(self, model_id=SONNET, settings=None, extra=()):
        run = build_run(model_id, settings)
        runtime = ResearchRuntime([*research_rounds(), *extra], self.finding(run))
        return run, runtime

    def test_internal_twelve_thousand_token_cap_no_longer_overrides_the_user(self):
        for settings, tokens, source in (
                (ExecutionSettings(mode="unbounded"), 32768, "stage_default"),
                (ExecutionSettings(mode="custom", max_output_tokens=32000), 32000, "user"),
                (ExecutionSettings(mode="custom", max_output_tokens=6000), 6000, "user")):
            with self.subTest(tokens=tokens):
                run, runtime = self.research(settings=settings)
                investigate(run, runtime)
                self.assertEqual({row["inferenceConfig"]["maxTokens"] for row in runtime.requests}, {tokens})
                record = next(row for row in run.evidence_ledger["stages"] if row["stage"] == "evidence_research")
                self.assertEqual((record["max_output_tokens"], record["max_output_source"]), (tokens, source))
                self.assertEqual(run.limits["effective_max_output_tokens"], run.limits["effective_max_output_tokens"])

    def test_research_effort_is_set_for_capable_models_and_never_sent_to_haiku_45(self):
        for model_id, effort in ((SONNET, "medium"), (HAIKU_55, "medium"), (HAIKU_45, None)):
            with self.subTest(model_id=model_id):
                run, runtime = self.research(model_id)
                investigate(run, runtime)
                for request in runtime.requests:
                    self.assertEqual(request["modelId"], model_id)
                    self.assertEqual(request.get("outputConfig", {}).get("effort"), effort)
                    self.assertEqual({tool["toolSpec"]["name"] for tool in request["toolConfig"]["tools"]
                                      if "toolSpec" in tool},
                                     {"document_search", "document_read", "inspect_diagnostic_evidence"})
                self.assertEqual(run.config.model_id, model_id)

    def test_prompt_caching_is_requested_only_for_the_research_agent(self):
        run, runtime = self.research(HAIKU_55, ExecutionSettings(mode="unbounded", prompt_caching=True))
        investigate(run, runtime)
        for request in runtime.requests:
            blocks = [b for key in ("system", "messages") for m in ([{"content": request[key]}]
                      if key == "system" else request[key]) for b in m["content"]]
            self.assertTrue(any("cachePoint" in b for b in blocks) or any(
                "cachePoint" in t for t in request["toolConfig"]["tools"]))
        direct_runtime = _Runtime([OK_JSON])
        run.session = _Session(direct_runtime)
        run.direct("evidence_verification", "Comprueba.", {}, SCHEMA, model_id=HAIKU_55)
        self.assertNotIn("cachePoint", json.dumps(direct_runtime.requests[0]))
        self.assertEqual(run.evidence_ledger["stages"][-1]["caching_reason"], "single_request_stage")

    def test_truncated_research_keeps_what_was_paid_for_and_names_the_ceiling(self):
        archived = []
        truncated = _response("max_tokens", [{"text": '{"research_status":'}], tokens=3000, output_tokens=32768)
        run, runtime = self.research(extra=[truncated])
        run.checkpoint_callback = archived.append
        with self.assertRaises(OperationError) as error:
            investigate(run, runtime)
        self.assertEqual(error.exception.code, "RecommendationOutputTokenLimit")
        self.assertIn("32768", error.exception.message)
        self.assertEqual(len(runtime.requests), 3)  # no automatic retry of the truncated answer
        saved = archived[-1]
        self.assertTrue(saved["checkpoint"])
        self.assertTrue(any(row["text"] == PUBLIC_SECTION for row in saved["research_trace"]["passages"]))
        stage = next(row for row in saved["evidence_ledger"]["stages"] if row["stage"] == "evidence_research")
        self.assertEqual((stage["status"], stage["usage_detail"]["output_tokens"]), ("failed", 5 + 5 + 32768))
        self.assertEqual(stage["max_output_tokens"], 32768)
        self.assertEqual(saved["usage"]["output_tokens"], 5 + 5 + 32768)

    def test_missing_documentation_tools_stop_the_stage_before_the_first_paid_call(self):
        class IncompleteDocs(_MCP):
            def list_tools_sync(self):
                return [MCPAgentTool(Tool(name="search_documentation", inputSchema={
                    "type": "object", "properties": {"search_phrase": {}}}), self)]

        run, runtime = self.research()
        run.documentation_mcp, run.documentation_client_factory = "documentation", IncompleteDocs
        with self.assertRaises(OperationError) as error:
            investigate(run, runtime)
        self.assertEqual(error.exception.code, "MCPPreflightFailed")
        self.assertEqual(runtime.requests, [])
        self.assertEqual(run.usage["input_tokens"], None)

    def test_unavailable_knowledge_stops_the_stage_before_the_first_paid_call(self):
        class Down(_MCP):
            def list_tools_sync(self):
                raise ConnectionError("unreachable")

        run, runtime = self.research()
        with self.assertRaises(OperationError) as error:
            investigate(run, runtime, mcp=Down())
        self.assertEqual(runtime.requests, [])
        self.assertIn(error.exception.code, {"MCPPreflightFailed", "MCPUnavailable"})


class ExtraResearchFamilyTests(TestCase):
    """A real Haiku 5.5 run returned a sixth, unknown family and lost its whole paid answer."""

    class ExtraFamilies(ResearchRuntime):
        def converse(self, **request):
            response = super().converse(**request)
            if self.responses or response["stopReason"] != "end_turn":
                return response
            answer = json.loads(response["output"]["message"]["content"][0]["text"])
            known = answer["families"][0]
            answer["families"] = [known, {**known}, {**known, "family": "familia_inventada"}]
            response["output"]["message"]["content"][0]["text"] = json.dumps(answer)
            return response

    def test_unknown_and_repeated_families_are_dropped_not_fatal(self):
        run = build_run(HAIKU_55)
        finding = run.case.payload["facts"][0]["finding_ref"]
        runtime = self.ExtraFamilies(research_rounds(), finding)
        research = investigate(run, runtime)
        self.assertEqual([row["family"] for row in research["families"]], ["responsibility_metadata"])
        self.assertTrue(any("2 familia(s)" in row for row in research["limitations"]))
        self.assertEqual(run.evidence_ledger["discarded_research_families"], 2)
        self.assertEqual(run.evidence_ledger["coverage"][finding]["status"], "investigated")
        self.assertEqual(len(runtime.requests), 3)  # the paid answer was kept: no extra call

    def test_reference_errors_in_findings_remain_fatal(self):
        class BadFinding(ResearchRuntime):
            def converse(self, **request):
                response = super().converse(**request)
                if self.responses or response["stopReason"] != "end_turn":
                    return response
                answer = json.loads(response["output"]["message"]["content"][0]["text"])
                answer["findings"][0]["passage_ids"] = ["psg_inventado"]
                response["output"]["message"]["content"][0]["text"] = json.dumps(answer)
                return response

        run = build_run(HAIKU_55)
        run.research["grounding_recovery"]["global_errors"] = []  # created by the real engine at preparation
        runtime = BadFinding(research_rounds(), run.case.payload["facts"][0]["finding_ref"])
        with self.assertRaises(OperationError) as error:
            investigate(run, runtime)
        self.assertEqual(error.exception.code, "InvalidEvidenceResearch")

    def test_the_research_prompt_names_the_family_rule(self):
        from backend.recommendations.evidence_research import RESEARCH_PROMPT

        self.assertIn("no inventes familias", RESEARCH_PROMPT)


class ResearchScopeAndEvidenceTests(TestCase):
    """Defects seen in a real Haiku 5.5 run: no document queries, and out-of-focus references."""

    def prepared(self):
        run = build_run(HAIKU_55)
        run.research["grounding_recovery"]["global_errors"] = []
        return run

    def test_a_research_answer_without_any_document_query_stops_before_the_expensive_synthesis(self):
        run = self.prepared()
        finding = run.case.payload["facts"][0]["finding_ref"]
        answer = {"research_status": "partial", "families": [], "limitations": [], "findings": [
            {"finding_ref": finding, "status": "pending", "source_ids": [], "passage_ids": [], "gaps": ["x"]}]}
        archived = []
        run.checkpoint_callback = archived.append
        runtime = _Runtime([_response("end_turn", [{"text": json.dumps(answer)}])])
        with self.assertRaises(OperationError) as error:
            investigate(run, runtime)
        self.assertEqual(error.exception.code, "EvidenceResearchWithoutDocuments")
        self.assertEqual(len(runtime.requests), 1)  # no synthesis request was sent
        self.assertEqual(archived[-1]["evidence_ledger"]["stages"][-1]["status"], "failed")

    def test_known_findings_outside_the_focus_are_filtered_but_invented_ones_stay_fatal(self):
        from backend.recommendations.evidence_research import validate_research

        run = self.prepared()
        with run.stack:
            run.prepare_ledger()
            refs = [row["finding_ref"] for row in run.case.payload["facts"][:2]]
            family = run.evidence_ledger["families"][0]["family"]
            base = {"family": family, "questions": [], "source_ids": [], "passage_ids": [], "conditions": [],
                    "exceptions": [], "contradictions": [], "gaps": ["g"],
                    "status": "documentary_evidence_insufficient"}
            row = lambda ref: {"finding_ref": ref, "status": "documentary_evidence_insufficient",
                               "source_ids": [], "passage_ids": [], "gaps": ["g"]}
            answer = {"research_status": "partial", "limitations": [],
                      "families": [{**base, "finding_refs": refs}],
                      "findings": [row(refs[0]), row(refs[1])]}
            result = validate_research(run, json.dumps(answer), focus=[refs[0]])
            self.assertEqual(result["families"][0]["finding_refs"], [refs[0]])
            self.assertEqual([r["finding_ref"] for r in result["findings"]], [refs[0]])
            self.assertTrue(any("fuera del alcance" in text for text in result["limitations"]))
            invented = {**answer, "families": [{**base, "finding_refs": ["F-999"]}]}
            run.research["grounding_recovery"]["global_errors"] = []
            with self.assertRaises(Exception) as error:
                validate_research(run, json.dumps(invented), focus=[refs[0]])
            self.assertEqual(error.exception.code, "InvalidEvidenceResearch")


class ToolFailureAndCancellationTests(TestCase):
    def finding(self, run):
        return run.case.payload["facts"][0]["finding_ref"]

    def test_failed_section_read_returns_the_available_titles_and_the_stage_still_completes(self):
        from hashlib import sha256
        from test_evidence_first import SOURCE_URL

        source_id = "src_doc_" + sha256(SOURCE_URL.encode()).hexdigest()[:16]
        error_text = ('No matching sections were found: "Response Elements". Available sections: "Contents", '
                      '"See Also". Please retry with one or more of these sections or use the read_documentation '
                      "tool instead to get the full document content.")

        class Docs(_MCP):
            def list_tools_sync(self):
                schemas = {"search_documentation": {"search_phrase": {}, "limit": {}},
                           "read_documentation": {"url": {}, "max_length": {}, "start_index": {}},
                           "read_sections": {"url": {}, "section_titles": {}}}
                return [MCPAgentTool(Tool(name=name, inputSchema={"type": "object", "properties": props}), self)
                        for name, props in schemas.items()]

            async def call_tool_async(self, *, name, arguments, tool_use_id, **kwargs):
                if name == "search_documentation":
                    content = {"search_results": [{"url": SOURCE_URL, "title": "S3 documentation",
                                                   "snippet": "An exact search result."}]}
                    return {"toolUseId": tool_use_id, "content": [], "status": "success",
                            "structuredContent": content}
                return {"toolUseId": tool_use_id, "status": "error", "isError": True,
                        "content": [{"text": error_text}]}

        run = build_run(documentation_mcp="documentation")
        run.documentation_client_factory = Docs
        finding = self.finding(run)
        final = {"research_status": "partial", "limitations": ["Sin secciones aplicables."],
                 "families": [{"family": "responsibility_metadata", "finding_refs": [finding], "questions": ["¿?"],
                               "conditions": [], "exceptions": [], "contradictions": [],
                               "gaps": ["La sección solicitada no existe."], "source_ids": [source_id],
                               "passage_ids": [], "status": "documentary_evidence_insufficient"}],
                 "findings": [{"finding_ref": finding, "status": "documentary_evidence_insufficient",
                               "source_ids": [source_id], "passage_ids": [], "gaps": ["Sin pasaje aplicable."]}]}
        runtime = _Runtime([
            _response("tool_use", [_tool("a", "documentation_search", {"search_phrase": "S3 versioning"})]),
            _response("tool_use", [_tool("b", "documentation_read_sections",
                                         {"source_id": source_id, "section_titles": ["Response Elements"]})]),
            _response("end_turn", [{"text": json.dumps(final)}]),
        ])
        investigate(run, runtime)
        returned = runtime.requests[-1]["messages"][-1]["content"][0]["toolResult"]
        payload = returned["content"][0]["json"]
        self.assertEqual(returned["status"], "error")
        self.assertEqual((payload["code"], payload["available_sections"]), ("MCPSectionNotFound", ["Contents", "See Also"]))
        self.assertEqual(run.research["rejections"][-1]["code"], "MCPSectionNotFound")
        self.assertEqual(run.evidence_ledger["stages"][-1]["status"], "partial")
        self.assertEqual(len(runtime.requests), 3)

    def test_cancellation_keeps_the_sent_call_usage_and_the_passages_already_retrieved(self):
        archived, state = [], {"cancel": False}

        class CancelAfterRead(ResearchRuntime):
            def converse(self, **request):
                if len(self.requests) == 2:
                    state["cancel"] = True
                return super().converse(**request)

        run = build_run()
        run.cancelled = lambda: state["cancel"]
        run.checkpoint_callback = archived.append
        runtime = CancelAfterRead(research_rounds(), self.finding(run))
        with self.assertRaises(OperationError) as error:
            investigate(run, runtime)
        self.assertEqual(error.exception.code, "RecommendationCancelled")
        self.assertEqual(len(runtime.requests), 3)
        self.assertEqual(run.usage["input_tokens"], 30)  # the call already sent is accounted for
        saved = archived[-1]
        self.assertTrue(any(row["text"] == PUBLIC_SECTION for row in saved["research_trace"]["passages"]))
        run.fail(error.exception)
        final = run.finish()
        self.assertEqual((final["status"], final["execution_status"]), ("failed", "cancelled"))
        self.assertEqual(final["items"], [])

    def test_a_budget_stop_after_verification_keeps_the_accepted_recommendation(self):
        run = build_run()
        run.evidence_ledger["coverage"] = {"F-001": {"status": "investigated"}}
        item = {"id": "rec_000", "finding_refs": ["F-001"], "practices": []}
        run.verification_progress({"rec_000": {"item": item, "grounding": {}}}, {}, [], [])
        run.fail(OperationError("RecommendationCostLimit", "Se alcanzó el tope de costo."))
        self.assertEqual((run.result["status"], run.result["items"]), ("partial", [item]))
        self.assertEqual(run.result["error"]["code"], "RecommendationCostLimit")  # the stop reason stays visible


class DocumentationConfigurationTests(TestCase):
    def resolve(self, value, *, found=True):
        env = {} if value is None else {"DATA_LENS_DOCUMENTATION_MCP_STDIO": value}
        with patch('backend.recommendations.evidence_documentation.which', return_value="/usr/bin/uvx" if found else None):
            return resolve_documentation_stdio(env)

    def test_every_cause_of_a_missing_configuration_is_distinguished(self):
        self.assertEqual(self.resolve(None)["reason"], "env_var_missing")
        self.assertEqual(self.resolve("  ")["reason"], "env_var_empty")
        self.assertEqual(self.resolve("{oops")["reason"], "invalid_json")
        self.assertEqual(self.resolve('{"command":"sh","args":["-c","id"]}')["reason"], "config_rejected")
        missing = self.resolve("default", found=False)
        self.assertEqual((missing["status"], missing["reason"]), ("configuration_invalid", "command_not_found"))

    def test_default_literal_and_json_resolve_to_the_pinned_allowlisted_command(self):
        self.assertEqual(self.resolve("default")["config"], DEFAULT_DOCUMENTATION_STDIO)
        configured = self.resolve(json.dumps(DEFAULT_DOCUMENTATION_STDIO))
        self.assertEqual(configured["status"], "configured")

    def run_for(self, mode, resolution):
        return SimpleNamespace(documentation_mcp=mode, documentation_resolution=resolution,
                               documentation_client_factory=None, documentation_stdio=resolution["config"],
                               evidence_ledger={})

    def test_selecting_both_servers_never_degrades_to_knowledge(self):
        resolution = self.resolve(None)
        run = self.run_for("both", resolution)
        with self.assertRaises(OperationError) as error:
            make_evidence_knowledge(run, None)
        self.assertEqual(error.exception.code, "MCPDocumentationNotConfigured")
        state = run.evidence_ledger["document_servers"]["documentation"]
        self.assertEqual((state["status"], state["reason"], state["fallback"]),
                         ("not_configured", "env_var_missing", None))

    def test_engine_reads_the_backend_environment_when_the_stage_starts(self):
        run = build_run(documentation_mcp="documentation")
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("DATA_LENS_DOCUMENTATION_MCP_STDIO", None)
            with self.assertRaises(OperationError) as error:
                run.make_knowledge(lambda: _MCP())
        self.assertEqual(error.exception.code, "MCPDocumentationNotConfigured")
        self.assertEqual(run.documentation_resolution["reason"], "env_var_missing")
        self.assertEqual(run.evidence_ledger["document_servers"]["documentation"]["reason"], "env_var_missing")


class McpPreflightTests(TestCase):
    class Docs(_MCP):
        def __init__(self, tools=("search_documentation", "read_documentation", "read_sections")):
            super().__init__()
            self.tools = tools

        def list_tools_sync(self):
            props = {"search_documentation": {"search_phrase": {}}, "read_documentation": {"url": {}},
                     "read_sections": {"url": {}}, "search_table": {"url": {}}, "recommend": {"url": {}}}
            return [MCPAgentTool(Tool(name=name, inputSchema={"type": "object", "properties": props[name]}), self)
                    for name in self.tools]

    def test_both_servers_available_report_their_tools(self):
        report = require_mcp_servers("both", knowledge_client_factory=_MCP, documentation_client_factory=self.Docs)
        self.assertTrue(report["ok"])
        self.assertEqual(report["servers"]["knowledge"]["tools"],
                         ["aws___read_documentation", "aws___search_documentation"])
        self.assertEqual(report["servers"]["documentation"]["missing_optional_tools"], ["recommend", "search_table"])

    def test_one_server_down_blocks_the_run_and_reports_which_one(self):
        def down():
            raise ConnectionError("no route")

        with self.assertRaises(OperationError) as error:
            require_mcp_servers("both", knowledge_client_factory=down, documentation_client_factory=self.Docs)
        self.assertEqual(error.exception.code, "MCPPreflightFailed")
        self.assertEqual(error.exception.status, 409)
        self.assertIn("AWS Knowledge MCP", error.exception.message)
        self.assertNotIn("AWS Documentation MCP", error.exception.message)
        self.assertIn("ni se consumió inferencia", error.exception.message)
        self.assertEqual(error.exception.telemetry["mcp"]["servers"]["documentation"]["status"], "available")

    def test_missing_required_tool_and_missing_configuration_are_blocking(self):
        partial = check_mcp_servers("documentation",
                                    documentation_client_factory=lambda: self.Docs(("search_documentation",)))
        self.assertEqual(partial["servers"]["documentation"]["status"], "tools_missing")
        self.assertEqual(partial["servers"]["documentation"]["missing_tools"], ["read_documentation"])
        with patch('backend.recommendations.evidence_documentation.which', return_value=None):
            unset = check_mcp_servers("documentation", resolution=resolve_documentation_stdio({}))
        self.assertEqual(unset["servers"]["documentation"]["reason"], "env_var_missing")
        self.assertIn("serve_local.sh", unset["failures"][0])
        self.assertFalse(unset["ok"])

    def test_knowledge_alone_does_not_start_documentation(self):
        calls = []
        report = check_mcp_servers("knowledge", knowledge_client_factory=_MCP,
                                   documentation_client_factory=lambda: calls.append("started"))
        self.assertEqual(list(report["servers"]), ["knowledge"])
        self.assertEqual(calls, [])


class McpApiPreflightTests(IsolatedAsyncioTestCase):
    async def start(self, *, mcp_preflight, runner):
        report = _report()
        app = create_app(store=MemoryStore(), recommendation_model_id=SONNET, inference_profile="qa-inferencia",
                         inference_region=REGION, local_profiles=True, recommendation_runner=runner,
                         mcp_preflight=mcp_preflight)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=ORIGIN)
        self.addAsyncCleanup(client.aclose)
        imported = await client.post(PREFIX + "/scans/import", json={"report": report, "name": "V2-INT-01"},
                                     headers={"Origin": ORIGIN})
        self.assertEqual(imported.status_code, 201, imported.text)
        account_id, scan_id = imported.json()["account_id"], imported.json()["id"]
        endpoint = f"{PREFIX}/accounts/{account_id}/scans/{scan_id}/recommendation-runs"

        async def post(settings=None, **extra):
            return await client.post(endpoint, json={
                "confirm": True, "orientation": "evidence_first", "investigator_model_id": HAIKU_55,
                "synthesizer_model_id": HAIKU_55, "verifier_model_id": HAIKU_55,
                "execution_settings": settings or {"mode": "unbounded"}, **extra}, headers={"Origin": ORIGIN})

        return post, client, endpoint

    async def test_unavailable_mcp_blocks_the_run_before_the_runner_and_leaves_no_history(self):
        calls = []

        def runner(*_args, **_kwargs):
            calls.append("inference")
            return {}

        def unavailable(mode):
            raise OperationError("MCPPreflightFailed", "No se inició la ejecución ni se consumió inferencia. "
                                 "AWS Documentation MCP: la variable no existe.", 409)

        post, client, endpoint = await self.start(mcp_preflight=unavailable, runner=runner)
        response = await post(documentation_mcp="both")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "MCPPreflightFailed")
        self.assertEqual(calls, [])
        history = await client.get(endpoint.replace("recommendation-runs", "recommendation-runs"),
                                   headers={"Origin": ORIGIN})
        self.assertEqual(history.status_code, 200)
        self.assertEqual(history.json(), [])

    async def test_configuration_that_cannot_finish_is_rejected_with_a_clear_reason(self):
        post, _client, _endpoint = await self.start(mcp_preflight=lambda mode: {"ok": True}, runner=lambda *a, **k: {})
        response = await post({"mode": "custom", "read_timeout_seconds": 10, "max_rounds": 2})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["error"]["code"], "EvidenceConfigurationBlocked")
        self.assertIn("Rondas efectivas", response.json()["error"]["message"])
        self.assertIn("10 s", response.json()["error"]["message"])

    async def test_the_stage_plan_and_mcp_report_are_stored_with_the_run(self):
        seen = []

        def mcp(mode):
            seen.append(mode)
            return {"mode": mode, "ok": True, "servers": {}, "failures": []}

        post, _client, _endpoint = await self.start(
            mcp_preflight=mcp, runner=lambda *a, **k: {"status": "completed", "items": []})
        response = await post(documentation_mcp="both")
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(seen, ["both"])
        limits = response.json()["effective_limits"]["evidence_preflight"]
        research = next(row for row in limits["stages"] if row["stage"] == "evidence_research")
        self.assertEqual((research["model_id"], research["effective_max_output_tokens"], research["effort"]),
                         (HAIKU_55, 32768, "medium"))
        self.assertTrue(limits["mcp"]["ok"])


class SectionRecoveryTests(TestCase):
    def adapter(self):
        adapter = DocumentationKnowledge.__new__(DocumentationKnowledge)
        adapter.run = SimpleNamespace(
            research={"rejections": []}, retain=lambda *_a: None, size=lambda value: len(str(value)),
            attempts=[], remaining=lambda: 30, evidence_document_memo={}, document_bytes=0)
        adapter.report, adapter.buffered, adapter.started = {}, 0, 0
        adapter.check_private = lambda _value: None
        adapter.reused, adapter.rejected = None, None
        adapter.doc_current = {"status": "pending"}
        adapter.call = {"name": "documentation_read_sections", "toolUseId": "t1",
                        "input": {"source_id": "s", "section_titles": ["Response Elements"]}}
        return adapter

    def after(self, adapter, text):
        event = SimpleNamespace(exception=None, duration=0, agent=SimpleNamespace(messages=[]), result={
            "isError": True, "content": [{"text": text}]})
        adapter.after(event)
        return event.result

    def test_missing_section_returns_the_titles_the_page_really_has(self):
        text = ('Error executing tool read_sections: No matching sections were found: "Response Elements". '
                'Available sections: "Contents", "See Also". Please retry with one or more of these sections '
                'or use the read_documentation tool instead to get the full document content.')
        result = self.after(self.adapter(), text)
        payload = result["content"][0]["json"]
        self.assertEqual(result["status"], "error")
        self.assertEqual(payload["code"], "MCPSectionNotFound")
        self.assertEqual(payload["available_sections"], ["Contents", "See Also"])
        self.assertIn("documentation_read", payload["message"])

    def test_other_tool_errors_keep_the_generic_code(self):
        adapter = self.adapter()
        adapter.call = {**adapter.call, "name": "documentation_read"}
        payload = self.after(adapter, "boom")["content"][0]["json"]
        self.assertEqual(payload["code"], "MCPToolError")
        self.assertNotIn("available_sections", payload)


class FullScenarioTests(TestCase):
    """V2-INT-01 end to end with Haiku in every role, inspecting each simulated Bedrock request."""

    def run_scenario(self, model_id, **kwargs):
        report = _report()
        case = prepare_e6_input(report, origin="sanitized_import", orientation="evidence_first")
        runtime = EvidenceScenarioRuntime(case)
        result = run_mcp_recommendations(
            report, InferenceConfig(profile="fixture", region="us-east-1", model_id=model_id),
            evaluated_account=None, provenance=DiagnosticProvenance(None, None, "sanitized_import", False),
            orientation="evidence_first", allow_unverified_import=True,
            execution_settings={"mode": "unbounded"}, session_factory=lambda _s: _Session(runtime),
            mcp_client_factory=lambda: _MCP(read_handler=lambda *_a, **_k: {"document": PUBLIC_SECTION}),
            synthesizer_model_id=model_id, verifier_model_id=model_id, **kwargs)
        return result, runtime

    def test_haiku_55_in_every_role_completes_research_synthesis_validation_and_verification(self):
        result, runtime = self.run_scenario(HAIKU_55)
        self.assertEqual(result["status"], "partial", result.get("error"))
        self.assertEqual([item["id"] for item in result["items"]], ["rec_000"])
        self.assertEqual({r["modelId"] for r in runtime.requests}, {HAIKU_55})
        stages = {row["stage"]: row for row in result["evidence_ledger"]["stages"]}
        self.assertEqual({name for name, row in stages.items() if row["status"] == "failed"}, set())
        self.assertEqual(stages["evidence_research"]["effort"], "medium")
        self.assertEqual(stages["evidence_research"]["max_output_tokens"], 32768)
        self.assertEqual(stages["evidence_synthesis"]["max_output_tokens"], 24576)
        self.assertEqual(stages["evidence_verification"]["max_output_tokens"], 4096)
        research, synthesis, verification = runtime.requests[0], runtime.requests[3], runtime.requests[4]
        self.assertEqual(research["outputConfig"]["effort"], "medium")
        self.assertIn("toolConfig", research)
        for request in (synthesis, verification):
            self.assertEqual(request["outputConfig"]["effort"], "medium")
            self.assertIn("textFormat", request["outputConfig"])
            self.assertNotIn("toolConfig", request)
            self.assertEqual(len(request["messages"]), 1)
        for row in stages.values():
            if row["stage"] in {"evidence_research", "evidence_synthesis", "evidence_verification"}:
                self.assertGreater(row["usage_detail"]["input_tokens"], 0)
        self.assertEqual(result["cost_estimate"]["status"], "calculated")
        self.assertEqual(result["evidence_ledger"]["models"],
                         {"investigator": HAIKU_55, "synthesizer": HAIKU_55, "verifier": HAIKU_55})

    def test_haiku_45_is_accepted_in_every_role_without_sending_effort(self):
        result, runtime = self.run_scenario(HAIKU_45)
        self.assertEqual(result["status"], "partial", result.get("error"))
        self.assertTrue(all("effort" not in r.get("outputConfig", {}) for r in runtime.requests))
        self.assertEqual({r["modelId"] for r in runtime.requests}, {HAIKU_45})

    def test_nova_lite_works_as_verifier_but_its_output_ceiling_is_the_provider_limit(self):
        report = _report()
        case = prepare_e6_input(report, origin="sanitized_import", orientation="evidence_first")
        runtime = EvidenceScenarioRuntime(case)
        result = run_mcp_recommendations(
            report, InferenceConfig(profile="fixture", region="us-east-1", model_id=SONNET), evaluated_account=None,
            provenance=DiagnosticProvenance(None, None, "sanitized_import", False), orientation="evidence_first",
            allow_unverified_import=True, execution_settings={"mode": "unbounded"},
            session_factory=lambda _s: _Session(runtime),
            mcp_client_factory=lambda: _MCP(read_handler=lambda *_a, **_k: {"document": PUBLIC_SECTION}),
            synthesizer_model_id=SONNET, verifier_model_id=NOVA)
        self.assertEqual(result["status"], "partial", result.get("error"))
        self.assertEqual(runtime.requests[-1]["modelId"], NOVA)
        self.assertEqual(runtime.requests[-1]["inferenceConfig"]["maxTokens"], 4096)
        self.assertNotIn("effort", runtime.requests[-1].get("outputConfig", {}))
