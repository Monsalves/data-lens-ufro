"""Exercise the real Strands loop with in-memory STS, Converse and Knowledge doubles."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
import logging
from unittest import TestCase
from unittest.mock import patch

from botocore.exceptions import ClientError
from strands.models.bedrock import BedrockModel

from backend.api.integration_schemas import RecommendationRun
from backend.reporting.recommendation_history import render_recommendation_history
from backend.recommendations.execution import TECHNICAL, ExecutionSettings
from backend.recommendations.inference import DiagnosticProvenance, InferenceConfig
from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations
from backend.recommendations.mcp_output import OUTPUT_SCHEMA
from backend.recommendations.mcp_engine import Run
from backend.recommendations.knowledge import Knowledge
from scenarios import load_v2_scenarios
from test_e6_evidence import fixture_scan
from test_mcp_engine import SOURCE_ID, _MCP, _Runtime, _Session, _empty_result, _response, _tool


MODEL = "us.anthropic.claude-sonnet-5-5"
# Frozen from mcp-3.2 (461e6dd), synthetic_scenario with measurement guides enabled.
PROMPT_SHA = "fe7c54c78fd76567580249cb29e69b011362b74a9d22d7f724ee1723da71ef6e"
PAYLOAD_SHA = {
    "V2-07-INGESTION-FAILURES-NO-ALARMS": "458f3c2bb613057efdadadc98b9f7782c86bdeba43c0d2d7a822dfd76ffa9155",
    "V2-09-AWS-MANAGED-ENCRYPTION": "2e4ba1b9986e6630245367228ece2e35eca18af7c7f19bc229404fd7ddfaeab7",
    "V2-13-MACIE-ACCESS-DENIED": "db0af234a82cd9fa419a6fd1ac701937a69c21f9cf472598fb7df4b4b90cf59b",
    "V2-05-OLD-INGESTION-NO-CHANGES": "d2ee6a9fcb5554c71ef565d875cddf98f64bd0d0dc7c6075eb84c0f6c0c0e75f",
    "V2-15-FAVORABLE-NO-OPPORTUNITIES": "bdbb34e9e591a64fbcf3b0561272d167ba576093dd6903c81f38991cd5d4c60f",
    "V2-08-ARCHITECTURE-INCOMPATIBILITY": "e1a800231b25be1a7a7801f8bc7728765c93a003e1f296e08f57175b2b1fe6f1",
}


def final():
    return _response("end_turn", [{"text": _empty_result()}])


def search(tid="q1", query="Amazon S3 encryption"):
    return _tool(tid, "document_search", {"query": query})


class StrandsRecommendationsTests(TestCase):
    def invoke(self, runtime, *, report=None, mcp=None, model=MODEL, **kwargs):
        self.session = _Session(runtime)
        self.mcp = mcp or _MCP()
        self.events = []
        return run_mcp_recommendations(
            report if report is not None else fixture_scan("MANAGED")[0],
            InferenceConfig(profile="mcp-test", region="us-east-1", model_id=model),
            evaluated_account=None, provenance=DiagnosticProvenance(None, None, "synthetic_scenario", True),
            session_factory=lambda _: self.session, mcp_client_factory=lambda: self.mcp,
            event_callback=self.events.append, **kwargs,
        )

    def test_v2_wire_payload_prompt_profile_and_schema_match_baseline(self):
        cases = load_v2_scenarios()
        self.assertCountEqual([s["scenario_id"] for s in cases], PAYLOAD_SHA)
        for scenario in cases:
            with self.subTest(scenario=scenario["scenario_id"]):
                report = scenario["e6_report"]
                original = deepcopy(report)
                runtime = _Runtime([final()])
                result = self.invoke(runtime, report=report, guidance_enabled=True,
                                     execution_settings=ExecutionSettings(mode="unbounded"))
                self.assertEqual(result["status"], "completed_empty", result.get("error"))
                self.assertEqual(report, original)
                self.assertEqual(result["versions"]["engine_version"], "strands-native-1.1.4")
                self.assertEqual(result["versions"]["prompt_version"], "mcp-prompt-3.1")
                request, = runtime.requests
                self.assertEqual(request["modelId"], MODEL)
                self.assertEqual(request["inferenceConfig"]["maxTokens"], 128000)
                system, = request["system"]
                self.assertEqual(sha256(system["text"].encode()).hexdigest(), PROMPT_SHA)
                message, = request["messages"]
                self.assertEqual(message["role"], "user")
                block, = message["content"]
                expected = PAYLOAD_SHA[scenario["scenario_id"]]
                self.assertEqual(sha256(block["text"].encode()).hexdigest(), expected)
                self.assertEqual(result["context_breakdown"]["preparation"]["sha256"], expected)
                schema = request["outputConfig"]["textFormat"]["structure"]["jsonSchema"]["schema"]
                self.assertEqual(json.loads(schema), OUTPUT_SCHEMA)
                self.assertCountEqual([t["toolSpec"]["name"] for t in request["toolConfig"]["tools"]],
                                      ["document_search", "document_read"])
                self.assertNotIn('"cachePoint"', json.dumps(request))
                self.assertFalse(self.mcp.entered)

    def test_long_research_keeps_the_initial_diagnosis_and_first_source_through_correction(self):
        # Twenty-one exchanges exceed the SDK's default window of 40 messages.
        turns = [_response("tool_use", [search(f"q{i}", f"Amazon S3 public documentation {i}")])
                 for i in range(21)]
        runtime = _Runtime([*turns, _response("end_turn", [{"text": "{}"}]), final()])
        result = self.invoke(runtime, execution_settings=ExecutionSettings(mode="unbounded"))
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual((result["queries"], result["rounds"], result["retries"]), (21, 23, 1))
        before = runtime.requests[-2]["messages"]
        after = runtime.requests[-1]["messages"]
        self.assertEqual(len(before), 43)
        self.assertEqual(before[0], runtime.requests[0]["messages"][0])
        self.assertEqual(before[2]["content"][0]["toolResult"]["toolUseId"], "q0")
        self.assertEqual(after[:-2], before)
        self.assertNotEqual(after[-2]["content"], [{"text": "{}"}])

    def test_private_tool_content_is_absent_from_replay_events_and_logs(self):
        marker = "privacy-probe@corp.example"
        runtime = _Runtime([
            _response("tool_use", [{"text": marker}, search(query=f"IAM policy {marker}")]),
            _response("tool_use", [search("q2")]), final(),
        ])
        capture = StringIO()
        logger = logging.getLogger("strands")
        handler = logging.StreamHandler(capture)
        old_level = logger.level
        logger.addHandler(handler)
        try:
            logger.setLevel(logging.DEBUG)
            with redirect_stdout(capture), redirect_stderr(capture):
                result = self.invoke(runtime)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual([c["query"] for c in self.mcp.search_calls], ["Amazon S3 encryption"])
        self.assertEqual(result["research_trace"]["rejections"][0]["code"], "MCPPrivacyRejected")
        self.assertNotIn(marker, json.dumps([runtime.requests, self.events, result]))
        self.assertNotIn(marker, capture.getvalue())

    def test_sensitive_tool_identifier_cannot_be_replayed_or_sent_to_mcp(self):
        marker = "987654321098"
        runtime = _Runtime([_response("tool_use", [search(marker)]), final()])
        result = self.invoke(runtime)
        self.assertEqual(result["error"]["code"], "InvalidRecommendationOutput")
        self.assertEqual(len(runtime.requests), 1)
        self.assertFalse(self.mcp.entered)
        self.assertNotIn(marker, json.dumps([self.events, result]))

    def test_cancel_inside_first_tool_stops_the_batch_and_any_follow_up(self):
        mcp = _MCP()
        runtime = _Runtime([_response("tool_use", [search(), search("q2")]), final()])
        result = self.invoke(runtime, mcp=mcp, cancel_requested=lambda: bool(mcp.search_calls))
        self.assertEqual(result["execution_status"], "cancelled")
        self.assertEqual(result["error"]["code"], "RecommendationCancelled")
        self.assertEqual((len(mcp.search_calls), len(runtime.requests)), (1, 1))
        self.assertEqual((result["queries"], result["rounds"]), (1, 1))
        entry, = result["inference_config"]["document_calls"]
        self.assertEqual((entry["code"], entry["cause"], entry["recoverable"]),
                         ("RecommendationCancelled", "cancelled", False))
        self.assertTrue(mcp.exited)

    def test_pending_read_results_share_the_retention_budget_within_a_batch(self):
        mcp = _MCP()
        page = "Public content. " * 2500
        mcp.read_result.update(document=page, returned_length=len(page), next_start_index=len(page))
        reads = [_tool(f"read{i}", "document_read", {"source_id": SOURCE_ID, "start_index": i * len(page)})
                 for i in range(3)]
        runtime = _Runtime([_response("tool_use", [search()]), _response("tool_use", reads), final()])
        # One page fits alongside the small V2 diagnosis, two pages exceed the budget.
        with patch.dict(TECHNICAL, max_retained_bytes=68000):
            result = self.invoke(runtime, report=load_v2_scenarios()[0]["e6_report"], mcp=mcp,
                                 execution_settings=ExecutionSettings(mode="unbounded"))
        self.assertEqual(result["error"]["code"], "RecommendationRetentionLimit")
        self.assertEqual((len(mcp.search_calls), len(mcp.read_calls), len(runtime.requests)), (1, 2, 2))
        self.assertEqual((result["queries"], result["rounds"]), (3, 2))
        entry = result["inference_config"]["document_calls"][-1]
        self.assertEqual((entry["code"], entry["phase"], entry["recoverable"]),
                         ("RecommendationRetentionLimit", "retention", False))
        self.assertTrue(mcp.exited)

    def test_sdk_retries_cannot_resend_transient_failures_or_empty_tool_turns(self):
        class Runtime(_Runtime):
            def converse(self, **request):
                response = super().converse(**request)
                if isinstance(response, Exception):
                    raise response
                return response

        for aws_code, expected in (
            ("ThrottlingException", "BedrockThrottled"),
            ("ServiceUnavailableException", "BedrockUnavailable"),
            (None, "InvalidRecommendationOutput"),
        ):
            with self.subTest(code=aws_code):
                failure = (ClientError({"Error": {"Code": aws_code, "Message": "synthetic"}}, "Converse")
                           if aws_code else _response("tool_use", []))
                runtime = Runtime([failure, final()])
                result = self.invoke(runtime, execution_settings=ExecutionSettings(mode="unbounded"))
                self.assertEqual(result["error"]["code"], expected)
                self.assertEqual((len(runtime.requests), result["rounds"], result["retries"]), (1, 1, 0))
                self.assertEqual(self.session.runtime_configs[-1].retries["total_max_attempts"], 1)
                self.assertFalse(self.mcp.entered)

    def test_one_model_hook_cannot_authorize_two_physical_converse_calls(self):
        def double_send(model, converse_method, request):
            converse_method(**request)
            return converse_method(**request)

        runtime = _Runtime([final(), final()])
        with patch.object(BedrockModel, "_converse", double_send):
            result = self.invoke(runtime, execution_settings=ExecutionSettings(mode="unbounded"))
        self.assertEqual(result["error"]["code"], "UnexpectedModelRetry")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["items"], [])
        self.assertEqual((len(runtime.requests), result["rounds"]), (1, 1))
        self.assertFalse(self.mcp.entered)

    def test_cache_points_are_opt_in_and_usage_is_priced_once(self):
        for enabled in (False, True):
            with self.subTest(caching=enabled):
                answer = final()
                answer["usage"] = {"inputTokens": 1000, "outputTokens": 500}
                if enabled:
                    answer["usage"].update(cacheReadInputTokens=40000, cacheWriteInputTokens=20000)
                runtime = _Runtime([answer])
                result = self.invoke(runtime, execution_settings=ExecutionSettings(prompt_caching=enabled))
                self.assertEqual(result["status"], "completed_empty", result.get("error"))
                self.assertEqual('"cachePoint"' in json.dumps(runtime.requests[0]), enabled)
                self.assertEqual(result["requested_settings"]["prompt_caching"], enabled)
                self.assertEqual(result["effective_limits"]["prompt_caching"], enabled)
                for usage in (result["usage_detail"], result["attempts"][0]):
                    self.assertEqual((usage["input_tokens"], usage["output_tokens"]), (1000, 500))
                    self.assertEqual(usage["total_tokens"], 61500 if enabled else 1500)
                    if enabled:
                        self.assertEqual(usage["cache_read_input_tokens"], 40000)
                        self.assertEqual(usage["cache_write_input_tokens"], 20000)
                cost = result["cost_estimate"]
                self.assertAlmostEqual(cost["cache_write_cost_usd"], 0.055 if enabled else 0)
                self.assertAlmostEqual(cost["cache_read_cost_usd"], 0.0044 if enabled else 0)
                self.assertAlmostEqual(cost["estimated_cost_usd"], 0.0671 if enabled else 0.0077)
                self.assertEqual(result["attempts"][0]["estimated_cost_usd"], cost["estimated_cost_usd"])

    def test_technical_history_retains_model_version_and_cache_usage(self):
        answer = final()
        answer["usage"].update(cacheReadInputTokens=12345, cacheWriteInputTokens=6789, totalTokens=19149)
        result = self.invoke(_Runtime([answer]), execution_settings=ExecutionSettings(prompt_caching=True))
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual(result["usage_detail"]["total_tokens"], 19149)
        run = RecommendationRun(
            run_id="rr_strands", scan_id="scan_strands", account_id="000000000000", result=result,
            status=result["status"], generated_at=result["generated_at"], model_id=MODEL, last_sequence=1,
            requested_settings=result["requested_settings"], effective_limits=result["effective_limits"],
            input_tokens=10, output_tokens=5, usage_status="measured", rounds=1,
        )
        archived = RecommendationRun.model_validate_json(run.model_dump_json())
        html = "".join(render_recommendation_history(archived, lambda _: self.fail("Unexpected page")))
        for value in (MODEL, "us-east-1", "strands-native-1.1.4", "12345", "6789", "context-1.0"):
            self.assertIn(value, html)

    def test_cache_usage_can_exhaust_budgets_before_any_tool_or_retry(self):
        for budget, expected in (
            ({"max_total_tokens": 100000}, "RecommendationTokenLimit"),
            ({"max_estimated_cost_usd": 0.30}, "RecommendationCostLimit"),
        ):
            with self.subTest(budget=budget):
                turn = _response("tool_use", [search()])
                turn["usage"] = {"inputTokens": 100, "outputTokens": 50, "cacheWriteInputTokens": 200000}
                runtime = _Runtime([turn, final()])
                result = self.invoke(runtime, execution_settings=ExecutionSettings(
                    mode="custom", prompt_caching=True, max_output_tokens=4096, **budget))
                self.assertEqual(result["error"]["code"], expected)
                self.assertEqual(result["execution_status"], "limit_reached")
                self.assertEqual(len(runtime.requests), 1)
                self.assertFalse(self.mcp.entered)

    def test_global_profile_adds_stable_prefix_checkpoints_and_keeps_input_unchanged(self):
        model = "global.anthropic.claude-sonnet-5-5"
        plain, cached = _Runtime([final()]), _Runtime([final()])
        report = fixture_scan("MANAGED")[0]
        for runtime, enabled in ((plain, False), (cached, True)):
            result = self.invoke(runtime, model=model, report=report, execution_settings=ExecutionSettings(
                mode="unbounded", prompt_caching=enabled))
            self.assertEqual(result["status"], "completed_empty", result.get("error"))
            self.assertEqual(runtime.requests[0]["modelId"], model)
            self.assertEqual(result["versions"]["evidence_adapter_version"], "1.3")
            self.assertEqual(result["inference_config"]["agent_cycles"], 1)
        point = cached.requests[0]["system"].pop()
        self.assertEqual(point, {"cachePoint": {"type": "default", "ttl": "5m"}})
        for blocks in (cached.requests[0]["toolConfig"]["tools"], cached.requests[0]["messages"][0]["content"]):
            self.assertEqual(blocks.pop(), point)
        self.assertEqual(cached.requests, plain.requests)

    def test_external_tracer_stops_before_dispatch(self):
        runtime = _Runtime([final()])
        with patch('backend.recommendations.mcp_engine.trace.get_tracer_provider', return_value=object()):
            result = self.invoke(runtime)
        self.assertEqual(result["error"]["code"], "ExternalTracingEnabled")
        self.assertFalse(runtime.requests)
        self.assertFalse(self.mcp.entered)

    def test_unexpected_model_hook_retry_cannot_bypass_unbounded_mode(self):
        def repeat(self, event):
            if event.stop_response:
                event.retry = True

        runtime = _Runtime([_response("tool_use", [search()]), final()])
        with patch.object(Run, "after_model", repeat):
            result = self.invoke(runtime, execution_settings=ExecutionSettings(mode="unbounded"))
        self.assertEqual(result["error"]["code"], "UnexpectedModelRetry")
        self.assertEqual(len(runtime.requests), 1)
        self.assertFalse(self.mcp.entered)

    def test_tool_executor_cannot_repeat_a_consumed_tool_id(self):
        original = Knowledge.after

        def repeat(self, event):
            original(self, event)
            event.retry = True

        runtime = _Runtime([_response("tool_use", [search()]), final()])
        with patch.object(Knowledge, "after", repeat):
            result = self.invoke(runtime, execution_settings=ExecutionSettings(mode="unbounded"))
        self.assertEqual(result["error"]["code"], "UnexpectedToolRetry")
        self.assertEqual((len(runtime.requests), len(self.mcp.search_calls)), (1, 1))

    def test_native_cancellation_signal_keeps_usage_and_stops_before_mcp(self):
        from threading import Event
        signal = Event()

        class CancelOnResponse(_Runtime):
            def converse(self, **request):
                response = super().converse(**request)
                signal.set()
                return response

        runtime = CancelOnResponse([_response("tool_use", [search()], tokens=37), final()])
        result = self.invoke(runtime, cancel_requested=signal.is_set)
        self.assertEqual(result["error"]["code"], "RecommendationCancelled")
        self.assertEqual(result["usage_detail"]["input_tokens"], 37)
        self.assertEqual(len(runtime.requests), 1)
        self.assertFalse(self.mcp.entered)

    def test_unavailable_cache_does_not_silently_send_uncached_request(self):
        runtime = _Runtime([final()])
        result = self.invoke(runtime, model="fixture.unknown-model", execution_settings=ExecutionSettings(
            mode="unbounded", prompt_caching=True))
        self.assertEqual(result["error"]["code"], "PromptCachingUnavailable")
        self.assertEqual(runtime.requests, [])

    def test_explicit_budget_without_tariff_blocks_before_inference(self):
        runtime = _Runtime([final()])
        result = self.invoke(runtime, model="fixture.unknown-model", execution_settings=ExecutionSettings(
            mode="custom", max_estimated_cost_usd=0.25))
        self.assertEqual(result["error"]["code"], "EstimatedBudgetPricingUnavailable")
        self.assertEqual(runtime.requests, [])
