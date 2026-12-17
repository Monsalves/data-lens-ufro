"""Output validation, specific rejections and the bounded correction loop (Bedrock is simulated)."""

from __future__ import annotations

import json
from unittest import TestCase
from unittest.mock import patch

from backend.recommendations.evidence_adapter import adapt_e6_report
from backend.recommendations.execution import ExecutionSettings
from backend.recommendations.inference import DiagnosticProvenance, InferenceConfig
from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations
from backend.recommendations.mcp_output import OUTPUT_SCHEMA, OutputValidationError, validate_output
from test_e6_evidence import fixture_scan
from test_mcp_engine import MODEL, SOURCE_ID, SOURCE_URL, _MCP, _Runtime, _Session, _response, _tool

SOURCES = {SOURCE_ID: {"id": SOURCE_ID, "title": "Amazon S3 documentation", "url": SOURCE_URL}}
LEAKED_URL = "https://leaked.example.net/private"


class _Base(TestCase):
    def setUp(self):
        self.report, _ = fixture_scan("MANAGED")
        self.adapted = adapt_e6_report(self.report)
        self.finding_ref = next(ref for ref in self.adapted.reference_map.finding_by_ref
                                if self.adapted.reference_map.finding_evidence_refs.get(ref))
        self.evidence_ref = next(iter(self.adapted.reference_map.finding_evidence_refs[self.finding_ref]))

    def item(self, **overrides):
        return {"action": "Exigir HTTPS en los accesos.", "finding": "El cifrado en tránsito requiere revisión.",
                "reason": "HTTP sin TLS expone el tráfico.", "priority": "medium",
                "finding_refs": [self.finding_ref], "evidence_refs": [self.evidence_ref],
                "source_ids": [SOURCE_ID], "type": "EVIDENCE_CHECK", **overrides}

    def payload(self, *items, **root):
        return json.dumps({"recommendations": list(items), "limitations": [],
                           "no_recommendations_reason": "" if items else "Sin hallazgos aplicables.", **root})

    def reject(self, text, sources=SOURCES):
        with self.assertRaises(OutputValidationError) as raised:
            validate_output(text, self.adapted, sources, self.report)
        return raised.exception


class OutputValidationTests(_Base):
    def test_http_and_https_terms_are_not_urls(self):
        items, limitations, _ = validate_output(
            self.payload(self.item(title="HTTP/HTTPS y TLS 1.2"), ), self.adapted, SOURCES, self.report)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "HTTP/HTTPS y TLS 1.2")
        self.assertEqual(limitations, [])

    def test_documented_technical_identifiers_are_accepted_in_prose(self):
        arn = "arn:aws:iam::900000000765:role/Demo"
        sources = {SOURCE_ID: {**SOURCES[SOURCE_ID], "excerpt": f"Example ARN {arn} in IAM."}}
        item = self.item(action=f"Ejemplo {arn} con 198.51.100.42 y la cuenta 900000000765.")
        items, _, _ = validate_output(self.payload(item), self.adapted, sources, self.report)
        self.assertEqual(items[0]["action"], item["action"])
        self.assertEqual(items[0]["practices"][0]["id"], SOURCE_ID)

    def test_encoded_client_values_are_terminal(self):
        self.report["limitations"] = ["Endpoint 198.51.100.42.", "Operator synthetic-probe@invalid.example"]
        for value in ("198.51.100.42.", "synthetic&#45;probe&#64;invalid.example"):
            with self.subTest(value=value):
                error = self.reject(self.payload(self.item(reason=value)))
                self.assertEqual((error.code, error.field, error.retryable),
                                 ("SensitiveDataLeakBlocked", "$.recommendations[0].reason", False))

    def test_real_urls_are_rejected_with_the_exact_field(self):
        for url_text in (LEAKED_URL, "docs.aws.amazon.com/s3/index.html", "visita www.example.org ahora",
                         "ftp://host/archivo", "aws.amazon.com", "amazonaws.com", "1.https://example.org"):
            with self.subTest(url_text=url_text):
                error = self.reject(self.payload(self.item(reason=url_text)))
                self.assertEqual((error.code, error.field), ("InvalidRecommendationOutput", "$.recommendations[0].reason"))
                self.assertTrue(error.retryable)
                self.assertNotIn("example", error.condition + error.field)
        self.assertEqual(self.reject(self.payload(limitations=["ver https://x.example"])).field, "$.limitations[0]")
        self.assertEqual(self.reject(self.payload(no_recommendations_reason="http://x.example")).field,
                         "$.no_recommendations_reason")

    def test_markdown_fence_is_unwrapped_only_when_unambiguous(self):
        body = self.payload(self.item())
        for wrapped in (f"```json\n{body}\n```", f"```\n{body}\n```", f"\ufeff```JSON\r\n{body}\r\n```"):
            with self.subTest(wrapped=wrapped[:12]):
                self.assertEqual(len(validate_output(wrapped, self.adapted, SOURCES, self.report)[0]), 1)
        block = f"```json\n{body}\n```"
        for ambiguous in (f"{block}\n{block}", f"Resultado:\n{block}", f"{block}\nFin.", f"{body}\n{block}",
                          f"```python\n{body}\n```\n{block}", f"{block}\n```"):
            error = self.reject(ambiguous)
            self.assertEqual((error.code, error.field), ("InvalidRecommendationOutput", "$"))
            self.assertIn("JSON", error.condition)

    def test_missing_field_and_invalid_unicode_are_identified_before_storage(self):
        item = self.item()
        del item["action"]
        self.assertEqual(self.reject(self.payload(item)).field, "$.recommendations[0].action")
        for value in ("\\ud800", "\\u0000"):
            error = self.reject('{"recommendations":[],"limitations":["' + value + '"]}')
            self.assertEqual(error.field, "$.limitations[0]")

    def test_structural_rejections_name_code_field_and_condition_without_echoing_values(self):
        secret = "F-secret-opaque-value"
        cases = {
            "": ("InvalidRecommendationOutput", "$"),
            "[]": ("InvalidRecommendationOutput", "$"),
            '{"recommendations": [], "recommendations": []}': ("InvalidRecommendationOutput", "$"),
            '{"recommendations": [], "limitations": [1e999]}': ("InvalidRecommendationOutput", "$"),
            self.payload(summary="x"): ("InvalidRecommendationOutput", "$"),
            self.payload(self.item(confidence="high")): ("InvalidRecommendationOutput", "$.recommendations[0]"),
            self.payload(self.item(priority="urgent")): ("InvalidRecommendationOutput", "$.recommendations[0].priority"),
            self.payload(self.item(finding_refs=[secret])):
                ("InvalidRecommendationReferences", "$.recommendations[0].finding_refs"),
            self.payload(self.item(source_ids=["src_secret_unknown"])):
                ("InvalidRecommendationReferences", "$.recommendations[0].source_ids"),
        }
        for text, (code, field) in cases.items():
            with self.subTest(code=code, field=field, text=text[:30]):
                error = self.reject(text)
                self.assertEqual((error.code, error.field), (code, field))
                detail = error.detail()
                self.assertEqual(set(detail), {"code", "field", "condition"})
                self.assertTrue(detail["condition"])
                self.assertNotIn(secret, json.dumps(detail))
                self.assertNotIn("confidence", json.dumps(detail))
                self.assertNotIn("src_secret_unknown", json.dumps(detail))

    def test_non_public_source_and_unavailable_evidence_are_rejected(self):
        bad = {SOURCE_ID: {**SOURCES[SOURCE_ID], "url": "https://repost.aws/questions/QU123/q"}}
        error = self.reject(self.payload(self.item()), bad)
        self.assertEqual((error.code, error.field), ("InvalidRecommendationSources", "$.recommendations[0].source_ids"))
        self.assertIn("EVIDENCE_CHECK", self.reject(self.payload(self.item(type="SUPPORTED_OPPORTUNITY", evidence_refs=[]))).condition)

    def test_missing_root_fields_type_and_empty_justification_are_rejected(self):
        self.assertEqual(self.reject('{"recommendations":[]}').field, "$.limitations")
        self.assertEqual(self.reject(self.payload(no_recommendations_reason=" ")).field, "$.no_recommendations_reason")
        item = self.item()
        del item["type"]
        self.assertEqual(self.reject(self.payload(item)).field, "$.recommendations[0].type")

    def test_assignments_and_nested_escapes_are_terminal(self):
        for probe in ("password=abcdefg", "aws_secret_access_key=abcdefg", "%2541KIA" + "X"*16):
            error = self.reject(self.payload(limitations=[probe]))
            self.assertEqual(error.code, "SensitiveDataLeakBlocked")
            self.assertFalse(error.retryable)

    def test_native_schema_is_closed_and_matches_validator_fields(self):
        item_schema = OUTPUT_SCHEMA["properties"]["recommendations"]["items"]
        self.assertFalse(OUTPUT_SCHEMA["additionalProperties"])
        self.assertFalse(item_schema["additionalProperties"])
        self.assertLessEqual(set(item_schema["required"]), set(item_schema["properties"]))
        json.dumps(OUTPUT_SCHEMA)


class CorrectionLoopTests(_Base):
    def setUp(self):
        super().setUp()
        self.config = InferenceConfig(profile="mcp-test", region="us-east-1", model_id=MODEL)
        self.provenance = DiagnosticProvenance(None, None, "synthetic_scenario", True)

    def run_engine(self, responses, *, settings=None, mcp=None, config=None):
        runtime = _Runtime(responses)
        mcp = mcp or _MCP()
        result = run_mcp_recommendations(
            self.report, config or self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: _Session(runtime), mcp_client_factory=lambda: mcp,
            execution_settings=settings)
        return result, runtime, mcp

    def search(self):
        return _response("tool_use", [_tool("q1", "document_search", {"query": "Amazon S3 encryption in transit"})])

    def final(self, *items, text=None):
        return _response("end_turn", [{"text": text or self.payload(*items)}])

    def test_recoverable_rejection_is_corrected_without_restarting_research(self):
        events = []
        runtime = _Runtime([self.search(), self.final(self.item(reason=LEAKED_URL)), self.final(self.item())])
        mcp = _MCP()
        from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations as run
        result = run(self.report, self.config, evaluated_account=None, provenance=self.provenance,
                     session_factory=lambda _settings: _Session(runtime), mcp_client_factory=lambda: mcp,
                     event_callback=events.append)
        self.assertEqual(result["status"], "completed")
        self.assertEqual((result["rounds"], result["retries"], result["queries"]), (3, 1, 1))
        self.assertEqual(len(mcp.search_calls), 1)
        rejected, corrected = result["attempts"][1], result["attempts"][2]
        self.assertEqual(rejected["status"], "validation_failed")
        self.assertEqual(rejected["validation_error"], {
            "code": "InvalidRecommendationOutput", "field": "$.recommendations[0].reason",
            "category": "url", "cause": "scheme",
            "condition": rejected["validation_error"]["condition"]})
        self.assertFalse(rejected["is_retry"])
        self.assertTrue(corrected["is_retry"])
        self.assertEqual(corrected["status"], "succeeded")
        self.assertTrue(all("estimated_cost_usd" in attempt for attempt in result["attempts"]))
        self.assertEqual(result["usage_detail"]["total_tokens"], 45)
        self.assertAlmostEqual(sum(a["estimated_cost_usd"] for a in result["attempts"]),
                               result["cost_estimate"]["estimated_cost_usd"])
        self.assertGreaterEqual(corrected["latency_ms"], 0)
        # The correction request keeps the documentary history and never replays the rejected text.
        retry_messages = runtime.requests[2]["messages"]
        self.assertEqual(retry_messages[:3], runtime.requests[1]["messages"])
        self.assertNotIn(LEAKED_URL, json.dumps(retry_messages))
        self.assertIn("$.recommendations[0].reason", json.dumps(retry_messages))
        self.assertIn(rejected["validation_error"]["condition"], json.dumps(retry_messages, ensure_ascii=False))
        kinds = [event["kind"] for event in events]
        self.assertIn("correction_started", kinds)
        rejection = next(event for event in events if event["kind"] == "validation_rejected")
        self.assertIn("$.recommendations[0].reason", rejection["label"])
        self.assertIn("url · scheme", rejection["label"])
        self.assertNotIn(LEAKED_URL, json.dumps(events))

    def test_second_finding_with_service_principal_succeeds_without_correction(self):
        text = "La política confía en bedrock.amazonaws.com y requiere revisar aws:SourceArn."
        result, runtime, _ = self.run_engine([self.search(), self.final(self.item(), self.item(finding=text))])
        self.assertEqual((result["status"], len(runtime.requests), result["retries"]), ("completed", 2, 0))
        self.assertEqual(result["items"][1]["finding"], text)

    def test_correction_distinguishes_markdown_and_documentation_without_replaying_either(self):
        marker = "synthetic-rejected-location"
        for value, category, cause, hint in (
            (f"[ver](https://example.org/{marker})", "markdown_link", "markdown_destination", "Markdown"),
            (f"docs.aws.amazon.com/{marker}", "document_url", "documentation_host", "enlace documental"),
            (f"https%3A%2F%2Fexample.org%2F{marker}", "url", "scheme", "dirección web"),
        ):
            with self.subTest(category=category):
                result, runtime, mcp = self.run_engine([
                    self.search(), self.final(self.item(), self.item(finding=value)), self.final(self.item())])
                self.assertEqual((result["status"], result["retries"], len(mcp.search_calls)), ("completed", 1, 1))
                detail = result["attempts"][1]["validation_error"]
                self.assertEqual((detail["category"], detail["cause"], detail["field"]),
                                 (category, cause, "$.recommendations[1].finding"))
                correction = runtime.requests[-1]["messages"][-1]["content"][0]["text"]
                for term in (hint, "source_ids", detail["field"]):
                    self.assertIn(term, correction)
                self.assertNotIn(marker, json.dumps([runtime.requests, result]))

    def test_private_links_precede_recoverable_errors_and_never_trigger_correction(self):
        for private in ("http://10.1.2.3/hidden-probe", "https://host.internal/hidden-probe",
                        "https%3A%2F%2Flocalhost%3A8443%2Fhidden-probe", "http://[::1]/hidden-probe",
                        "https://user:hidden-probe@host.example/"):
            with self.subTest(private=private):
                item = self.item(action="https://docs.aws.amazon.com/", finding=private)
                result, runtime, _ = self.run_engine([self.final(item), self.final(self.item())])
                self.assertEqual((result["error"]["code"], len(runtime.requests)), ("SensitiveDataLeakBlocked", 1))
                detail = result["attempts"][0]["validation_error"]
                self.assertEqual((detail["category"], detail["cause"], detail["field"]),
                                 ("private_url", "private_locator", "$.recommendations[0].finding"))
                self.assertNotIn("hidden-probe", json.dumps([result, runtime.requests]))

    def test_corrections_are_bounded_and_the_final_reason_is_recorded(self):
        bad = self.final(self.item(reason=LEAKED_URL))
        result, runtime, _mcp = self.run_engine([bad, bad, bad, self.final(self.item())])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "InvalidRecommendationOutput")
        self.assertEqual((len(runtime.requests), result["retries"]), (3, 2))
        self.assertEqual([a["status"] for a in result["attempts"]], ["validation_failed"] * 3)
        self.assertTrue(all(a["validation_error"]["field"] == "$.recommendations[0].reason"
                            for a in result["attempts"]))

    def test_round_limit_stops_corrections(self):
        bad = self.final(self.item(reason=LEAKED_URL))
        settings = ExecutionSettings(mode="custom", max_rounds=2, max_queries=6, max_seconds=90,
                                     max_total_tokens=None, max_estimated_cost_usd=None,
                                     read_timeout_seconds=30, max_output_tokens=4096)
        result, runtime, _mcp = self.run_engine([bad, bad, self.final(self.item())], settings=settings)
        self.assertEqual(result["error"]["code"], "RecommendationRoundLimit")
        self.assertEqual(len(runtime.requests), 2)
        self.assertEqual(result["execution_status"], "limit_reached")
        self.assertEqual(result["attempts"][-1]["validation_error"]["code"], "InvalidRecommendationOutput")

    def test_tools_are_not_accepted_while_correcting(self):
        result, runtime, mcp = self.run_engine([
            self.search(), self.final(self.item(reason=LEAKED_URL)), self.search(), self.final(self.item())])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(mcp.search_calls), 1)
        self.assertEqual(result["attempts"][2]["validation_error"]["field"], "$")
        self.assertEqual(result["retries"], 2)

    def test_markdown_wrapped_answer_needs_no_extra_round(self):
        result, runtime, _mcp = self.run_engine([
            self.search(), self.final(text=f"```json\n{self.payload(self.item())}\n```")])
        self.assertEqual((result["status"], len(runtime.requests), result["retries"]), ("completed", 2, 0))

    def test_privacy_leaks_are_never_sent_back_for_correction(self):
        leak = self.item(action="Revisar arn:aws:s3:::cliente-privado/datos")
        result, runtime, _mcp = self.run_engine([self.final(leak), self.final(self.item())])
        self.assertEqual(result["error"]["code"], "SensitiveDataLeakBlocked")
        self.assertEqual(len(runtime.requests), 1)
        self.assertEqual(result["items"], [])
        attempt = result["attempts"][0]
        self.assertEqual(attempt["status"], "validation_failed")
        self.assertEqual(attempt["validation_error"]["field"], "$.recommendations[0].action")
        self.assertNotIn("cliente-privado", json.dumps(result))

    def test_privacy_precedes_recoverable_errors_and_fenced_normalization(self):
        leak = "arn:aws:s3:::cliente-privado/datos"
        error = self.reject(self.payload(limitations=["Sin acceso"] * 17 + [leak]))
        self.assertEqual((error.field, error.retryable), ("$.limitations[17]", False))
        for text in (self.payload(self.item(reason=leak), extra=True),
                     f"{leak}\n```json\n{self.payload()}\n```"):
            result, runtime, _ = self.run_engine([self.final(text=text), self.final()])
            self.assertEqual(result["error"]["code"], "SensitiveDataLeakBlocked")
            self.assertEqual(len(runtime.requests), 1)
            self.assertNotIn(leak, json.dumps(result))

    def test_malformed_bedrock_messages_are_terminal_and_traced(self):
        for message, path in ((None, "$.output.message"),
                              ({"role": "assistant", "content": None}, "$.output.message.content"),
                              ({"role": "assistant", "content": [{"text": self.payload()}, {"text": 42}]},
                               "$.output.message.content[1]")):
            bad = self.final()
            bad["output"]["message"] = message
            result, runtime, _ = self.run_engine([bad, self.final()])
            self.assertEqual(len(runtime.requests), 1)
            self.assertEqual(result["attempts"][0]["validation_error"]["field"], path)

    def test_corrections_require_measured_usage_and_an_estimable_budget(self):
        bad = self.final(text="{}")
        bad["usage"] = None
        result, runtime, _ = self.run_engine([bad, self.final()])
        self.assertEqual((result["error"]["code"], len(runtime.requests)), ("RecommendationUsageUnknown", 1))
        unpriced = InferenceConfig(profile="mcp-test", region="us-east-1",
                                   model_id="us.anthropic.claude-sonnet-4-5-20250929-v1:0")
        result, runtime, _ = self.run_engine([self.final(text="{}"), self.final()], config=unpriced)
        self.assertEqual(result["error"]["code"], "EstimatedBudgetPricingUnavailable")
        self.assertEqual((len(runtime.requests), result["retries"]), (1, 0))

    def test_retry_projection_counts_prior_usage_before_dispatch(self):
        bad = _response("end_turn", [{"text": "{}"}], tokens=60000)
        for settings, expected in ((ExecutionSettings(mode="custom", max_total_tokens=64000),
                                    "RecommendationTokenLimit"),
                                   (ExecutionSettings(mode="custom", max_estimated_cost_usd=0.19),
                                    "RecommendationCostLimit")):
            result, runtime, _ = self.run_engine([bad, self.final()], settings=settings)
            self.assertEqual((result["error"]["code"], len(runtime.requests)), (expected, 1))
            self.assertEqual(result["attempts"][0]["status"], "validation_failed")
            self.assertEqual(result["retries"], 0)

    def test_expired_deadline_during_correction_event_prevents_dispatch(self):
        runtime = _Runtime([self.final(text="{}"), self.final()])
        with patch('backend.recommendations.mcp_engine.time.monotonic', return_value=0) as clock:
            def advance(event):
                if event["kind"] == "correction_started":
                    clock.return_value = 91

            result = run_mcp_recommendations(
                self.report, self.config, evaluated_account=None, provenance=self.provenance,
                session_factory=lambda _: _Session(runtime), event_callback=advance)
        self.assertEqual(result["error"]["code"], "RecommendationTimeLimit")
        self.assertEqual((len(runtime.requests), result["retries"]), (1, 0))

    def test_malformed_tool_id_reports_original_block_position_without_research(self):
        bad = _response("tool_use", [{"text": "..."}, _tool("invalid id", "document_read", {})])
        result, runtime, mcp = self.run_engine([bad])
        detail = result["attempts"][0]["validation_error"]
        self.assertEqual(detail["field"], "$.output.message.content[1].toolUse.toolUseId")
        self.assertNotIn("invalid id", json.dumps(result))
        self.assertEqual((len(runtime.requests), mcp.read_calls), (1, []))

    def test_native_structured_output_only_for_documented_models_and_safe_timeouts(self):
        unbounded = ExecutionSettings(mode="unbounded", max_rounds=None, max_queries=None, max_seconds=None,
                                      max_total_tokens=None, max_estimated_cost_usd=None,
                                      read_timeout_seconds=None, max_output_tokens=None)
        documented = InferenceConfig(profile="mcp-test", region="us-east-1",
                                     model_id="us.anthropic.claude-sonnet-4-5-20250929-v1:0")
        result, runtime, mcp = self.run_engine(
            [self.search(), self.final(self.item(finding_refs=["F-invalid"])), self.final(self.item())],
            settings=unbounded, config=documented)
        self.assertEqual((result["status"], result["retries"], len(mcp.search_calls)), ("completed", 1, 1))
        self.assertEqual(result["attempts"][1]["validation_error"]["code"], "InvalidRecommendationReferences")
        self.assertEqual(runtime.requests[0]["outputConfig"], runtime.requests[-1]["outputConfig"])
        schema = runtime.requests[0]["outputConfig"]["textFormat"]["structure"]["jsonSchema"]["schema"]
        self.assertEqual(json.loads(schema), OUTPUT_SCHEMA)
        self.assertEqual(result["limits"]["output_format"], "bedrock_json_schema")

        result, runtime, _mcp = self.run_engine([self.final(self.item())], settings=unbounded)
        self.assertNotIn("outputConfig", runtime.requests[0])
        self.assertEqual(result["limits"]["output_format"], "json_text")

        result, runtime, _mcp = self.run_engine([self.final(self.item())], config=documented)
        self.assertNotIn("outputConfig", runtime.requests[0])  # default 90s deadline < schema compile margin


class TechnicalHistoryTests(TestCase):
    def test_attempt_table_shows_correction_cost_and_escaped_rejection(self):
        from backend.reporting.recommendation_history import _render_attempts

        html = _render_attempts([
            {"attempt_number": 1, "usage_status": "measured", "estimated_cost_usd": 0.01, "stop_reason": "end_turn",
             "validation_error": {"code": "InvalidRecommendationOutput", "field": "$.recommendations[0].reason",
                                  "condition": "<b>No puede contener URLs</b>"}},
            {"attempt_number": 2, "is_retry": True, "usage_status": "measured", "stop_reason": "end_turn"},
        ])
        self.assertIn("2 (corrección)", html)
        self.assertIn("Rechazada: InvalidRecommendationOutput en $.recommendations[0].reason", html)
        self.assertIn("&lt;b&gt;No puede contener URLs", html)
        self.assertNotIn("<b>", html)
        self.assertIn("No calculado", html)

    def test_attempt_table_includes_only_escaped_classification(self):
        from backend.reporting.recommendation_history import _render_attempts
        detail = {"code": "InvalidRecommendationOutput", "field": "$.limitations[0]",
                  "condition": "Retira el enlace.", "category": "url", "cause": "<scheme>"}
        html = _render_attempts([{"validation_error": detail}])
        self.assertIn("url · &lt;scheme&gt;", html)
        self.assertNotIn("<scheme>", html)
