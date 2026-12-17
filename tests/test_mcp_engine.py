"""Simulated MCP tool-use contract for the autonomous recommendation engine."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from botocore.session import get_session
from mcp.types import Tool
from strands.tools.mcp import MCPAgentTool
import json
from unittest import TestCase

from backend.recommendations import mcp_engine
from backend.recommendations.evidence_adapter import adapt_e6_report
from backend.recommendations.evidence_adapter import FindingMetadata
from backend.recommendations.execution import ExecutionSettings
from backend.recommendations.inference import DiagnosticProvenance, InferenceConfig, OperationError
from backend.recommendations.mcp_engine import (
    ENGINE_VERSION,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    TOOLS,
    run_mcp_recommendations as run_mcp_engine,
    validate_output,
)
from backend.recommendations.measurement_guides import GUIDANCE
from backend.recommendations.mcp_input import RecommendationInput
from backend.recommendations.mcp_e6_adapter import prepare_e6_input, run_mcp_recommendations
from test_e6_evidence import fixture_scan


ACCOUNT_INFERENCE = "210987654321"
MODEL = "us.anthropic.claude-sonnet-4-20250514-v1:0"
SOURCE_URL = "https://docs.aws.amazon.com/s3/latest/userguide/Welcome.html"


def source_id(url):
    return "src_" + sha256(url.encode()).hexdigest()[:16]


SOURCE_ID = source_id(SOURCE_URL)
_BOTO = get_session()


def offline_client(config, respond):
    """Exercise real botocore events + parameter validation. Never open an AWS socket."""
    client = _BOTO.create_client("bedrock-runtime", region_name="us-east-1", config=config,
                                 aws_access_key_id="synthetic", aws_secret_access_key="synthetic")
    captured = {}

    def capture(params, **kwargs):
        captured.update(deepcopy(params))

    def mock_response(**kwargs):
        return SimpleNamespace(status_code=200, headers={}), deepcopy(respond(**captured))

    client.meta.events.register_first("before-parameter-build.bedrock-runtime.Converse", capture)
    client.meta.events.register_first("before-call.bedrock-runtime.Converse", mock_response)
    client.meta.events.register_first("before-send.*.*", lambda **kw: (_ for _ in ()).throw(AssertionError("network")))
    return client


class _Runtime:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.closed = False

    def converse(self, **request):
        self.requests.append(request)
        return self.responses.pop(0)

    def close(self):
        self.closed = True


class _Session:
    region_name = "us-east-1"

    def __init__(self, runtime):
        self.runtime = runtime
        self.runtime_configs = []

    def get_available_regions(self, service, partition_name="aws"):
        return ["us-east-1", "us-west-2", "eu-west-1"]

    def client(self, service_name, **kwargs):
        service = service_name
        if service == "sts":
            return _STS()
        if service == "bedrock-runtime":
            self.runtime_configs.append(kwargs.get("config"))
            return offline_client(kwargs["config"], self.runtime.converse)
        raise AssertionError(f"Servicio no esperado: {service}")


class _STS:
    def get_caller_identity(self):
        return {
            "Account": ACCOUNT_INFERENCE,
            "Arn": f"arn:aws:iam::{ACCOUNT_INFERENCE}:user/mcp-fixture",
        }


class _MCP:
    def __init__(self, *, search_result=None, read_result=None, search_handler=None, read_handler=None, failure=None):
        self.search_result = search_result if search_result is not None else [{
            "id": SOURCE_ID,
            "url": SOURCE_URL,
            "title": "Amazon S3 documentation",
            "context": "Public documentation context.",
        }]
        self.read_result = read_result if read_result is not None else {
            "id": SOURCE_ID,
            "url": SOURCE_URL,
            "title": "Amazon S3 documentation",
            "document": "Public documentation text.",
            "start_index": 0,
            "requested_max_length": None,
            "returned_length": len("Public documentation text."),
            "next_start_index": len("Public documentation text."),
        }
        self.search_handler = search_handler
        self.read_handler = read_handler
        self.failure = failure
        self.entered = False
        self.initialized = False
        self.exited = False
        self.search_calls = []
        self.read_calls = []

    def __enter__(self):
        self.entered = True
        return self

    def list_tools_sync(self):
        self.initialized = True
        props = {"aws___search_documentation": {"search_phrase": {}, "topics": {"items": {}}, "limit": {}},
                 "aws___read_documentation": {"requests": {"items": {"properties": {
                     "url": {}, "max_length": {}, "start_index": {}}}}}}
        return [MCPAgentTool(Tool(name=k, inputSchema={"type": "object", "properties": v}), self)
                for k, v in props.items()]

    async def call_tool_async(self, *, name, arguments, tool_use_id, **kwargs):
        if name == "aws___search_documentation":
            rows = self.search(arguments["search_phrase"], limit=arguments.get("limit"), topics=arguments.get("topics"))
        else:
            assert name == "aws___read_documentation"
            req, = arguments["requests"]
            start = req["start_index"]
            data = self.read(source_id(req["url"]), max_length=req.get("max_length"), start_index=start)
            end = start + len(data["document"])
            rows = [dict(url=req["url"], status="SUCCESS", content=data["document"], start_index=start,
                         end_index=end, total_length=10000000, truncated=True)]
        return {"toolUseId": tool_use_id, "content": [], "status": "success", "structuredContent": {"content": rows}}

    def search(self, query, *, limit=None, topics=None):
        self.search_calls.append({"query": query, "limit": limit, "topics": topics})
        if self.failure is not None:
            raise self.failure
        if self.search_handler is not None:
            return self.search_handler(query, limit=limit, topics=topics)
        return self.search_result

    def read(self, source_id, *, max_length=None, start_index=0):
        self.read_calls.append({"source_id": source_id, "max_length": max_length, "start_index": start_index})
        if self.failure is not None:
            raise self.failure
        if self.read_handler is not None:
            return self.read_handler(source_id, max_length=max_length, start_index=start_index)
        return self.read_result

    def __exit__(self, *_args):
        self.exited = True


def _response(stop, blocks, *, tokens=10, output_tokens=5):
    return {
        "stopReason": stop,
        "usage": {
            "inputTokens": tokens,
            "outputTokens": output_tokens,
            "totalTokens": tokens + output_tokens,
        },
        "output": {"message": {"role": "assistant", "content": blocks}},
    }


def _tool(tool_id, name, arguments):
    return {"toolUse": {"toolUseId": tool_id, "name": name, "input": arguments}}


def _empty_result():
    return json.dumps({
        "recommendations": [],
        "limitations": [],
        "no_recommendations_reason": "La evidencia simulada no sustenta recomendaciones.",
    })


class MCPRecommendationEngineTests(TestCase):
    def setUp(self):
        self.report, _ = fixture_scan("MANAGED")
        self.config = InferenceConfig(profile="mcp-test", region="us-east-1", model_id=MODEL)
        self.provenance = DiagnosticProvenance(None, None, "synthetic_scenario", True)

    def run_engine(self, runtime, mcp, *, report=None, guidance_enabled=False,
                   execution_settings=None, event_callback=None, cancel_requested=None, engine_input=None):
        session = _Session(runtime)
        run = run_mcp_engine if engine_input is not None else run_mcp_recommendations
        kwargs = {
            "evaluated_account": None,
            "provenance": self.provenance,
            "session_factory": lambda _settings: session,
            "mcp_client_factory": lambda: mcp,
            "execution_settings": execution_settings,
            "event_callback": event_callback,
            "cancel_requested": cancel_requested,
        }
        if engine_input is None:
            kwargs["guidance_enabled"] = guidance_enabled
        return run(
            engine_input if engine_input is not None else self.report if report is None else report,
            self.config,
            **kwargs,
        )

    def test_no_predefined_search_terms_or_topics_and_tool_contract(self):
        self.assertFalse(hasattr(mcp_engine, "SEARCH_TERMS"))
        self.assertFalse(hasattr(mcp_engine, "TOPICS"))
        self.assertFalse(hasattr(mcp_engine, "CATALOG"))
        self.assertEqual(ENGINE_VERSION, "strands-native-1.1.4")
        self.assertEqual(PROMPT_VERSION, "mcp-prompt-3.1")
        self.assertNotIn("RAG", SYSTEM_PROMPT)
        self.assertNotIn("Knowledge Base", SYSTEM_PROMPT)
        self.assertIn("next_start_index", SYSTEM_PROMPT)
        self.assertIn("reformúlala con términos públicos y genéricos", SYSTEM_PROMPT)
        tools_by_name = {entry["toolSpec"]["name"]: entry["toolSpec"] for entry in TOOLS["tools"]}
        self.assertEqual(set(tools_by_name), {"document_search", "document_read"})
        search_schema = tools_by_name["document_search"]["inputSchema"]["json"]
        self.assertEqual(search_schema["required"], ["query"])
        self.assertEqual(
            set(search_schema["properties"]),
            {"query", "limit", "topics", "measurement_id", "finding_ref"},
        )
        read_schema = tools_by_name["document_read"]["inputSchema"]["json"]
        self.assertEqual(read_schema["required"], ["source_id"])
        self.assertEqual(set(read_schema["properties"]), {"source_id", "max_length", "start_index"})

    def test_tool_use_search_read_trace_and_immutability_end_to_end(self):
        private_name = "bucket-ventas-interno-fixture"
        self.report["resources"][0]["name"] = private_name
        original_report = deepcopy(self.report)
        adapted = adapt_e6_report(self.report)
        finding_ref, finding = next(
            (ref, meta)
            for ref, meta in adapted.reference_map.finding_by_ref.items()
            if adapted.reference_map.finding_evidence_refs.get(ref)
        )
        evidence_ref = next(iter(adapted.reference_map.finding_evidence_refs[finding_ref]))
        output = json.dumps({
            "recommendations": [{
                "action": "Revisar el alcance de R-001.",
                "finding": "La evidencia requiere revisión contextual.",
                "reason": "La fuente consultada describe controles relacionados.",
                "priority": "undetermined",
                "finding_refs": [finding_ref],
                "evidence_refs": [evidence_ref],
                "source_ids": [SOURCE_ID],
                "type": "EVIDENCE_CHECK",
            }],
            "limitations": [],
            "no_recommendations_reason": "",
        }, indent=2) + "\n"
        query = "Amazon S3 security best practices least privilege access policies"
        runtime = _Runtime([
            _response("tool_use", [_tool("search-1", "document_search", {
                "query": query,
                "limit": 5,
                "topics": ["reference_documentation"],
                "measurement_id": finding.measurement_id,
                "finding_ref": finding_ref,
            })]),
            _response("tool_use", [_tool("read-1", "document_read", {
                "source_id": SOURCE_ID,
                "max_length": 10000,
                "start_index": 0,
            })]),
            _response("end_turn", [{"text": output}]),
        ])
        mcp = _MCP()
        events = []

        result = self.run_engine(runtime, mcp, event_callback=events.append)

        # Original diagnostic snapshot remains bit-for-bit immutable.
        self.assertEqual(self.report, original_report)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["original_model_responses"], [output])
        self.assertNotIn(private_name, json.dumps(runtime.requests))
        self.assertNotIn(private_name, json.dumps([mcp.search_calls, mcp.read_calls]))
        self.assertEqual(result["versions"]["engine_version"], "strands-native-1.1.4")
        self.assertEqual(result["versions"]["prompt_version"], "mcp-prompt-3.1")
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(item["action"], "Revisar el alcance de R-001.")
        self.assertEqual(item["origin"], "ai")
        self.assertEqual(item["type"], "EVIDENCE_CHECK")
        self.assertEqual(item["priority"], "undetermined")
        self.assertEqual(item["measurement_refs"], [finding.measurement_id])
        self.assertEqual(item["unit_refs"], [finding.unit_id])
        self.assertEqual(item["resource_refs"], list(finding.original_scope_refs))
        self.assertEqual(item["evidence_refs"], [adapted.reference_map.evidence_by_ref[evidence_ref]])
        self.assertEqual(item["practices"], [{"id": SOURCE_ID, "title": "Amazon S3 documentation", "url": SOURCE_URL}])
        self.assertEqual(result["sources"][0]["id"], SOURCE_ID)
        self.assertEqual(mcp.search_calls, [{
            "query": query,
            "limit": 5,
            "topics": ["reference_documentation"],
        }])
        self.assertEqual(mcp.read_calls, [{"source_id": SOURCE_ID, "max_length": 10000, "start_index": 0}])
        self.assertTrue(mcp.entered and mcp.initialized and mcp.exited)
        self.assertEqual(result["usage"], {"input_tokens": 30, "output_tokens": 15})
        self.assertEqual(len(result["attempts"]), 3)
        self.assertEqual([a["attempt_number"] for a in result["attempts"]], [1, 2, 3])
        self.assertEqual([a["stop_reason"] for a in result["attempts"]], ["tool_use", "tool_use", "end_turn"])

        trace = result["research_trace"]
        self.assertEqual(len(trace["searches"]), 1)
        self.assertEqual(trace["searches"][0]["query"], query)
        self.assertEqual(trace["searches"][0]["measurement_id"], finding.measurement_id)
        self.assertEqual(trace["searches"][0]["finding_ref"], finding_ref)
        self.assertEqual(trace["searches"][0]["params"], {"limit": 5, "topics": ["reference_documentation"]})
        self.assertEqual(len(trace["reads"]), 1)
        self.assertEqual(trace["reads"][0]["source_id"], SOURCE_ID)
        self.assertEqual(trace["reads"][0]["requested_max_length"], 10000)
        self.assertEqual(trace["retrieved_source_ids"], [SOURCE_ID])
        self.assertEqual(trace["read_source_ids"], [SOURCE_ID])
        self.assertEqual(trace["used_source_ids"], [SOURCE_ID])

        breakdown = result["context_breakdown"]
        self.assertTrue(breakdown["is_estimated"])
        self.assertEqual(breakdown["estimation_method"], "utf8_bytes_div_4")
        self.assertGreater(breakdown["sanitized_diagnostic_bytes"], 0)
        self.assertGreater(breakdown["system_prompt_bytes"], 0)
        self.assertGreater(breakdown["tool_schemas_bytes"], 0)
        self.assertEqual(breakdown["guidance_bytes"], 0)
        self.assertGreater(breakdown["document_results_bytes"], 0)
        self.assertGreater(breakdown["accumulated_history_bytes"], 0)
        self.assertTrue(result["guidance_enabled"] is False)
        self.assertTrue(any(e["kind"] == "mcp_search" and e.get("query") == query for e in events))
        self.assertTrue(any(e["kind"] == "mcp_read" and e.get("source_id") == SOURCE_ID for e in events))

    def test_multiple_different_queries_for_same_measurement_and_without_measurement_id(self):
        q1 = "IAM least privilege scoped resource policies for Bedrock knowledge base"
        q2 = "IAM condition keys aws:SourceAccount and aws:SourceArn for Bedrock"
        q3 = "Amazon S3 server-side encryption with KMS bucket key implications"
        runtime = _Runtime([
            _response("tool_use", [
                _tool("s1", "document_search", {"query": q1, "measurement_id": "SEG-04"}),
                _tool("s2", "document_search", {"query": q2, "measurement_id": "SEG-04"}),
            ]),
            _response("tool_use", [
                _tool("s3", "document_search", {"query": q3}),
            ]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        mcp = _MCP()
        result = self.run_engine(runtime, mcp)

        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual([call["query"] for call in mcp.search_calls], [q1, q2, q3])
        self.assertEqual([entry["query"] for entry in result["research_trace"]["searches"]], [q1, q2, q3])
        self.assertEqual(
            [entry["measurement_id"] for entry in result["research_trace"]["searches"]],
            ["SEG-04", "SEG-04", None],
        )

    def test_architecture_contextualized_queries_for_s3_vectors_and_opensearch_serverless(self):
        scenarios = [
            (
                "S3_VECTORS",
                "s3vectors",
                "Amazon S3 Vectors index encryption KMS and IAM access policy",
            ),
            (
                "OPENSEARCH_SERVERLESS",
                "opensearchserverless",
                "Amazon OpenSearch Serverless vector collection encryption and network policy",
            ),
        ]
        for kind, expected_service, query in scenarios:
            with self.subTest(architecture=kind):
                report, _ = fixture_scan(kind)
                runtime = _Runtime([
                    _response("tool_use", [_tool("arch-q", "document_search", {"query": query})]),
                    _response("end_turn", [{"text": _empty_result()}]),
                ])
                mcp = _MCP()
                result = self.run_engine(runtime, mcp, report=report)
                self.assertEqual(result["status"], "completed_empty")
                self.assertEqual(mcp.search_calls, [{"query": query, "limit": None, "topics": None}])
                initial_case = json.loads(runtime.requests[0]["messages"][0]["content"][0]["text"])
                services = {r.get("service") for r in initial_case["resources"]}
                self.assertIn(expected_service, services)

    def test_dynamic_search_limit_topics_and_long_context_preserved(self):
        long_context = "Detailed AWS documentation context for vector indexing and access control. " * 65  # >4800 chars
        self.assertGreater(len(long_context), 4000)
        five_results = [
            {
                "id": f"src_doc_{i}",
                "url": f"https://docs.aws.amazon.com/bedrock/latest/userguide/kb-doc-{i}.html",
                "title": f"Bedrock KB Guide {i}",
                "context": long_context if i == 0 else f"Short context {i}.",
            }
            for i in range(5)
        ]
        runtime = _Runtime([
            _response("tool_use", [_tool("search-5", "document_search", {
                "query": "Amazon Bedrock Knowledge Bases vector store indexing",
                "limit": 5,
                "topics": ["reference_documentation", "general"],
            })]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        mcp = _MCP(search_result=five_results)
        result = self.run_engine(runtime, mcp)

        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual(mcp.search_calls, [{
            "query": "Amazon Bedrock Knowledge Bases vector store indexing",
            "limit": 5,
            "topics": ["reference_documentation", "general"],
        }])
        tool_result_payload = runtime.requests[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
        self.assertEqual(len(tool_result_payload["results"]), 5)
        self.assertEqual(tool_result_payload["results"][0]["context"], long_context)
        self.assertGreater(len(tool_result_payload["results"][0]["context"]), 4000)
        self.assertEqual(result["research_trace"]["retrieved_source_ids"], [source_id(r["url"]) for r in five_results])

    def test_paginated_document_read_with_dynamic_max_length_preserves_long_text(self):
        chunk_1 = "S" * 13000
        chunk_2 = "T" * 4500
        self.assertGreater(len(chunk_1), 12000)

        def handle_read(source_id, *, max_length=None, start_index=0):
            body = chunk_1 if start_index == 0 else chunk_2
            return {
                "id": source_id,
                "url": SOURCE_URL,
                "title": "Amazon S3 documentation",
                "document": body,
                "start_index": start_index,
                "requested_max_length": max_length,
                "returned_length": len(body),
                "next_start_index": start_index + len(body),
            }

        runtime = _Runtime([
            _response("tool_use", [_tool("s1", "document_search", {"query": "Amazon S3 encryption guide"})]),
            _response("tool_use", [_tool("r1", "document_read", {
                "source_id": SOURCE_ID,
                "max_length": 15000,
                "start_index": 0,
            })]),
            _response("tool_use", [_tool("r2", "document_read", {
                "source_id": SOURCE_ID,
                "max_length": 15000,
                "start_index": 13000,
            })]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        mcp = _MCP(read_handler=handle_read)
        result = self.run_engine(runtime, mcp)

        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual(mcp.read_calls, [
            {"source_id": SOURCE_ID, "max_length": 15000, "start_index": 0},
            {"source_id": SOURCE_ID, "max_length": 15000, "start_index": 13000},
        ])
        read1_payload = runtime.requests[2]["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
        read2_payload = runtime.requests[3]["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
        self.assertEqual(read1_payload["document"], chunk_1)
        self.assertEqual(read1_payload["next_start_index"], 13000)
        self.assertEqual(read2_payload["document"], chunk_2)
        self.assertEqual(read2_payload["start_index"], 13000)
        self.assertEqual(len(result["research_trace"]["reads"]), 2)
        self.assertEqual(result["research_trace"]["reads"][0]["returned_length"], 13000)
        self.assertEqual(result["research_trace"]["reads"][1]["start_index"], 13000)
        self.assertEqual(result["research_trace"]["reads"][1]["returned_length"], 4500)

    def test_private_information_in_document_search_is_blocked_and_event_is_sanitized(self):
        original_report = deepcopy(self.report)
        evaluated_account = self.report["scope"]["account_ref"]
        blocked_cases = [
            ("private_bucket_substring", "Amazon S3 encryption policy for documents-fixture bucket", "documents-fixture"),
            ("evaluated_account_id", f"IAM trust policy for account {evaluated_account}", evaluated_account),
            ("arbitrary_12_digit_account", "AWS KMS key policy for account 987654321098", "987654321098"),
            ("private_arn", "Inspect arn:aws:s3:::private-corp-bucket encryption", "arn:aws:s3:::private-corp-bucket"),
            ("s3_uri", "Check s3://documents-fixture/reports encryption", "s3://documents-fixture/reports"),
            ("credential_token", "Rotate AKIAIOSFODNN7EXAMPLE IAM access key", "AKIAIOSFODNN7EXAMPLE"),
            ("opaque_resource_ref", "Check encryption status of R-001 resource", "R-001"),
            ("opaque_finding_ref", "Documentation for finding F-001", "F-001"),
            ("private_ip", "Configure VPC endpoint routing for 10.0.1.5", "10.0.1.5"),
            ("email_address", "Send compliance alert to admin@corp.example", "admin@corp.example"),
            ("local_path", "Upload /home/user/credentials.txt to S3", "/home/user/credentials.txt"),
            ("url_in_query", "Read https://docs.aws.amazon.com/s3/latest/userguide/Welcome.html", "https://docs.aws.amazon.com"),
            ("encoded_name", "Check documents%2dfixture encryption", "documents%2dfixture"),
            ("key_assignment", "api_key=syntheticSecretOnly", "syntheticSecretOnly"),
            ("ipv6", "Check fd00::7 routing", "fd00::7"),
            ("grouped_account", "Check access policy 1234-5678-9012", "1234-5678-9012"),
            ("internal_dns", "Resolve db01.demo.internal", "db01.demo.internal"),
        ]
        for label, bad_query, marker in blocked_cases:
            with self.subTest(case=label):
                events = []
                runtime = _Runtime([
                    _response("tool_use", [{"text": bad_query}, _tool(f"blk-{label}", "document_search", {
                        "query": bad_query,
                        "measurement_id": "SEG-04",
                    })]),
                    _response("tool_use", [_tool("safe", "document_search", {"query": "Amazon S3 encryption"})]),
                    _response("end_turn", [{"text": _empty_result()}]),
                ])
                mcp = _MCP()
                result = self.run_engine(runtime, mcp, event_callback=events.append)
                self.assertEqual(result["status"], "completed_empty", result.get("error"))
                self.assertEqual([call["query"] for call in mcp.search_calls], ["Amazon S3 encryption"])
                replay = runtime.requests[1]["messages"]
                self.assertNotIn(bad_query, json.dumps(replay))
                self.assertEqual(replay[-2]["content"][0]["toolUse"]["input"], {})
                self.assertEqual(replay[-1]["content"][0]["toolResult"]["status"], "error")
                self.assertEqual(result["research_trace"]["rejections"], [
                    {"round": 1, "tool": "document_search", "code": "MCPPrivacyRejected"},
                ])
                self.assertNotIn(bad_query, json.dumps(result))
                self.assertNotIn(marker, json.dumps(result["research_trace"]["rejections"]))
                blocked_events = [e for e in events if e["kind"] == "mcp_query_blocked"]
                self.assertEqual(len(blocked_events), 1)
                serialized_event = json.dumps(blocked_events[0], ensure_ascii=False)
                self.assertNotIn(bad_query, serialized_event)
                self.assertNotIn(marker, serialized_event)
        self.assertEqual(self.report, original_report)

    def test_guidance_is_opt_in_and_preserves_all_18_entries(self):
        observed = []

        def invoke(guidance_enabled):
            runtime = _Runtime([_response("end_turn", [{"text": _empty_result()}])])
            result = self.run_engine(runtime, _MCP(), guidance_enabled=guidance_enabled)
            case = json.loads(runtime.requests[0]["messages"][0]["content"][0]["text"])
            observed.append((case, result))
            self.assertEqual(result["guidance_enabled"], guidance_enabled)
            self.assertIn("guidance_version", result["versions"])
            return result

        self.assertEqual(invoke(False)["status"], "completed_empty")
        self.assertEqual(invoke(True)["status"], "completed_empty")
        self.assertNotIn("guidance", observed[0][0])
        self.assertEqual(observed[0][0]["diagnostic_origin"], "synthetic_scenario")
        self.assertEqual(observed[0][1]["context_breakdown"]["guidance_bytes"], 0)
        self.assertEqual(len(GUIDANCE), 18)
        relevant_ids = set(observed[1][0]["measurement_definitions"])
        self.assertEqual(
            observed[1][0]["guidance"],
            {key: value for key, value in GUIDANCE.items() if key in relevant_ids},
        )
        self.assertGreater(observed[1][1]["context_breakdown"]["guidance_bytes"], 0)
        self.assertEqual(observed[0][0]["facts"], observed[1][0]["facts"])

    def test_synthetic_measurement_uses_generic_input_contract(self):
        engine_input = prepare_e6_input(self.report)
        new_measurement_id = "SYNTHETIC-QUALITY-01"
        new_finding_ref = "F-SYNTHETIC-001"
        source_finding = next(iter(engine_input.reference_map.finding_by_ref.values()))
        engine_input.reference_map.finding_by_ref[new_finding_ref] = FindingMetadata(
            finding_ref=new_finding_ref,
            measurement_id=new_measurement_id,
            unit_id="UNIT-SYNTHETIC-001",
            original_scope_refs=source_finding.original_scope_refs,
            original_evidence_refs=source_finding.original_evidence_refs,
            pillar="quality",
            status=source_finding.status,
        )
        engine_input.reference_map.finding_evidence_refs[new_finding_ref] = set(
            engine_input.reference_map.finding_evidence_refs[source_finding.finding_ref]
        )
        engine_input.measurement_definitions[new_measurement_id] = "Synthetic freshness measurement"
        engine_input.guidance[new_measurement_id] = "Investigate the observed freshness signal."
        engine_input.payload["measurement_definitions"] = dict(engine_input.measurement_definitions)
        engine_input.payload["guidance"] = dict(engine_input.guidance)

        runtime = _Runtime([
            _response("tool_use", [_tool("synthetic-search", "document_search", {
                "query": "AWS data freshness monitoring guidance",
                "measurement_id": new_measurement_id,
                "finding_ref": new_finding_ref,
            })]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        mcp = _MCP(search_result=[])

        result = self.run_engine(runtime, mcp, engine_input=engine_input)
        case = json.loads(runtime.requests[0]["messages"][0]["content"][0]["text"])

        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual(case["measurement_definitions"][new_measurement_id], "Synthetic freshness measurement")
        self.assertEqual(case["guidance"][new_measurement_id], "Investigate the observed freshness signal.")
        self.assertEqual(mcp.search_calls[0]["query"], "AWS data freshness monitoring guidance")
        self.assertNotIn("enum", TOOLS["tools"][0]["toolSpec"]["inputSchema"]["json"]["properties"]["measurement_id"])

    def test_unregistered_tool_arguments_and_source_ids_are_rejected(self):
        cases = [
            ("document_search", {"measurement_id": "PRIVATE-CUSTOMER-TEXT", "query": "Amazon S3 encryption"}),
            ("document_search", {"measurement_id": "SEG-04", "topic": "security"}),
            ("document_search", {"query": "   "}),
            ("document_read", {"source_id": "src_not_consulted"}),
        ]
        for index, (name, args) in enumerate(cases):
            with self.subTest(name=name, index=index):
                runtime = _Runtime([
                    _response("tool_use", [_tool(f"invalid-{index}", name, args)]),
                    _response("end_turn", [{"text": _empty_result()}]),
                ])
                mcp = _MCP()
                result = self.run_engine(runtime, mcp)
                self.assertEqual(result["status"], "completed_empty")
                self.assertEqual(result["research_trace"]["rejections"][0]["code"], "MCPArgumentsRejected")
                self.assertEqual(mcp.search_calls, [])
                self.assertEqual(mcp.read_calls, [])
                self.assertFalse(mcp.initialized)

    def test_document_errors_allow_correction_and_bound_rejections_without_user_limits(self):
        query = "Amazon S3 lifecycle management"
        rounds = [
            _response("tool_use", [_tool("first", "document_search", {"query": query, "limit": 999})]),
            _response("tool_use", [_tool("second", "document_search", {"query": query})]),
            _response("end_turn", [{"text": _empty_result()}]),
        ]

        def reject_limit(query, *, limit, topics):
            if limit:
                raise OperationError("MCPArgumentsRejected", "Untrusted diagnostic from server", 502)
            return []

        mcp = _MCP(search_handler=reject_limit)
        runtime = _Runtime(rounds)
        result = self.run_engine(runtime, mcp)
        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual(result["queries"], 1)
        self.assertNotIn("Untrusted diagnostic from server", json.dumps(runtime.requests))

        runtime = _Runtime([_response("tool_use", [_tool("first", "document_search", {"query": "  "})])] * 5)
        mcp = _MCP()
        result = self.run_engine(runtime, mcp, execution_settings=ExecutionSettings(mode="unbounded"))
        self.assertEqual(result["error"]["code"], "MCPRecoveryLimit")
        self.assertEqual(result["queries"], 0)
        self.assertEqual(len(runtime.requests), 3)
        self.assertFalse(mcp.initialized)

    def test_optional_topics_and_source_paths_receive_privacy_checks(self):
        runtime = _Runtime([
            _response("tool_use", [_tool("q1", "document_search", {
                "query": "Amazon S3 encryption", "topics": ["documents-fixture"],
            })]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        mcp = _MCP()
        result = self.run_engine(runtime, mcp)
        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual(result["research_trace"]["rejections"][0]["code"], "MCPPrivacyRejected")
        self.assertFalse(mcp.initialized)
        self.assertNotIn("documents-fixture", json.dumps(runtime.requests[1]))

        sources = [{
            "id": SOURCE_ID, "url": "https://docs.aws.amazon.com/s3/documents%2dfixture.html",
            "title": "Public documentation", "context": "Public excerpt",
        }]
        runtime = _Runtime([_response("tool_use", [_tool("q2", "document_search", {"query": "Amazon S3 encryption"})])])
        mcp = _MCP(search_result=sources)
        blocked = self.run_engine(runtime, mcp)
        self.assertEqual(blocked["error"]["code"], "SensitiveDataLeakBlocked")
        self.assertEqual(blocked["sources"], [])
        self.assertEqual(mcp.read_calls, [])

    def test_limits_accumulate_usage_and_bound_tool_queries_rounds_cost_and_time(self):
        runtime = _Runtime([
            _response("tool_use", [_tool("q1", "document_search", {
                "query": "IAM least privilege Bedrock", "measurement_id": "SEG-04",
            })], tokens=5),
            _response("tool_use", [_tool("q2", "document_search", {
                "query": "IAM condition keys Bedrock", "measurement_id": "SEG-04",
            })], tokens=64000),
        ])
        mcp = _MCP()
        result = self.run_engine(runtime, mcp)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "RecommendationTokenLimit")
        self.assertEqual(result["usage_detail"]["total_tokens"], 64015)
        self.assertEqual(len(result["attempts"]), 2)

        runtime = _Runtime([_response("tool_use", [
            _tool("q1", "document_search", {"query": "IAM least privilege", "measurement_id": "SEG-04"}),
            _tool("q2", "document_search", {"query": "IAM policy conditions", "measurement_id": "SEG-04"}),
        ])])
        limited = self.run_engine(
            runtime, _MCP(),
            execution_settings=ExecutionSettings(
                mode="custom", max_rounds=5, max_queries=1,
                max_seconds=90, max_total_tokens=None, max_estimated_cost_usd=None,
                read_timeout_seconds=30, max_output_tokens=4096,
            ),
        )
        self.assertEqual(limited["error"]["code"], "MCPQueryLimit")
        self.assertEqual(len(runtime.requests), 1)

        # max_rounds=1 rejects tool_use on round 1.
        runtime = _Runtime([_response("tool_use", [
            _tool("q1", "document_search", {"query": "IAM least privilege"}),
        ])])
        round_limited = self.run_engine(
            runtime, _MCP(),
            execution_settings=ExecutionSettings(
                mode="custom", max_rounds=1, max_queries=6,
                max_seconds=90, max_total_tokens=None, max_estimated_cost_usd=None,
                read_timeout_seconds=30, max_output_tokens=4096,
            ),
        )
        self.assertEqual(round_limited["error"]["code"], "RecommendationRoundLimit")
        self.assertEqual(round_limited["execution_status"], "limit_reached")

        # Pre-call token budget blocks before calling Bedrock.
        runtime = _Runtime([_response("tool_use", [_tool("q1", "document_search", {
            "query": "IAM least privilege", "measurement_id": "SEG-04",
        })])])
        before_call = self.run_engine(
            runtime, _MCP(),
            execution_settings=ExecutionSettings(
                mode="custom", max_rounds=5, max_queries=6,
                max_seconds=90, max_total_tokens=1, max_estimated_cost_usd=None,
                read_timeout_seconds=30, max_output_tokens=4096,
            ),
        )
        self.assertEqual(before_call["error"]["code"], "RecommendationTokenLimit")
        self.assertEqual(runtime.requests, [])
        self.assertEqual(before_call["usage_status"], "unknown")

        # Cost budget blocks when projected cost exceeds max_estimated_cost_usd.
        runtime = _Runtime([_response("end_turn", [{"text": _empty_result()}])])
        cost_limited = self.run_engine(
            runtime, _MCP(),
            execution_settings=ExecutionSettings(
                mode="custom", max_rounds=5, max_queries=6,
                max_seconds=90, max_total_tokens=None, max_estimated_cost_usd=0.0001,
                read_timeout_seconds=30, max_output_tokens=4096,
            ),
        )
        self.assertEqual(cost_limited["error"]["code"], "RecommendationCostLimit")
        self.assertEqual(cost_limited["execution_status"], "limit_reached")

    def test_more_than_30_recommendations_accepted_and_disallowed_source_rejected(self):
        adapted = adapt_e6_report(self.report)
        finding_ref, _ = next(
            (ref, meta)
            for ref, meta in adapted.reference_map.finding_by_ref.items()
            if adapted.reference_map.finding_evidence_refs.get(ref)
        )
        evidence_ref = next(iter(adapted.reference_map.finding_evidence_refs[finding_ref]))
        recs = [
            {
                "action": f"Acción técnica verificable número {i + 1}.",
                "finding": f"Hallazgo observado número {i + 1}.",
                "reason": "Justificación técnica basada en documentación pública.",
                "priority": "medium",
                "finding_refs": [finding_ref],
                "evidence_refs": [evidence_ref],
                "source_ids": [SOURCE_ID],
                "type": "EVIDENCE_CHECK",
            }
            for i in range(35)
        ]
        payload = json.dumps({
            "recommendations": recs,
            "limitations": [],
            "no_recommendations_reason": "",
        })
        sources = {SOURCE_ID: {"id": SOURCE_ID, "title": "Amazon S3 documentation", "url": SOURCE_URL}}
        items, limitations, reason = validate_output(payload, adapted, sources, self.report)
        self.assertEqual(len(items), 35)
        self.assertEqual(items[34]["id"], "rec_034")
        self.assertEqual(limitations, [])
        self.assertEqual(reason, "")

        # Disallowed public_url (e.g. AWS Marketplace or repost questions) must be rejected.
        for bad_url in (
            "https://aws.amazon.com/marketplace/pp/prodview-123",
            "https://repost.aws/questions/QU123/some-question",
        ):
            with self.subTest(bad_url=bad_url):
                bad_sources = {SOURCE_ID: {"id": SOURCE_ID, "title": "Disallowed", "url": bad_url}}
                with self.assertRaises(OperationError) as raised:
                    validate_output(payload, adapted, bad_sources, self.report)
                self.assertEqual(raised.exception.code, "InvalidRecommendationSources")

    def test_custom_settings_allow_more_rounds_queries_and_output_tokens(self):
        tool_responses = [
            _response("tool_use", [_tool(f"q{i}", "document_search", {
                "query": f"Amazon IAM security policy pattern {i}",
                "measurement_id": "SEG-04",
            })], tokens=20)
            for i in range(1, 8)
        ]
        runtime = _Runtime([*tool_responses, _response("end_turn", [{"text": _empty_result()}], tokens=20)])
        settings = ExecutionSettings(
            mode="custom", max_rounds=12, max_queries=18,
            max_seconds=180, max_total_tokens=None, max_estimated_cost_usd=None,
            read_timeout_seconds=60, max_output_tokens=8192,
        )
        result = self.run_engine(runtime, _MCP(), execution_settings=settings)
        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual((result["rounds"], result["queries"]), (8, 7))
        self.assertEqual((result["usage_detail"]["input_tokens"], result["usage_detail"]["output_tokens"]), (160, 40))
        self.assertTrue(all(request["inferenceConfig"]["maxTokens"] == 8192 for request in runtime.requests))
        self.assertEqual(result["effective_limits"]["max_rounds"], 12)
        self.assertEqual(result["effective_limits"]["max_queries"], 18)

    def test_output_above_4096_is_accepted_when_custom_limit_allows_it(self):
        long_output = json.dumps({
            "recommendations": [],
            "limitations": ["a" * 1800, "b" * 1800, "c" * 1800],
            "no_recommendations_reason": "Sin recomendaciones.",
        })
        self.assertGreater(len(long_output), 4096)
        runtime = _Runtime([_response("end_turn", [{"text": long_output}], tokens=50, output_tokens=5000)])
        result = run_mcp_recommendations(
            self.report, self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: _Session(runtime), execution_settings=ExecutionSettings(
                mode="custom", max_rounds=12, max_queries=18, max_seconds=180,
                max_total_tokens=None, max_estimated_cost_usd=None,
                read_timeout_seconds=60, max_output_tokens=8192),
        )
        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual(len(result["limitations"][0]), 1800)
        self.assertEqual(runtime.requests[0]["inferenceConfig"]["maxTokens"], 8192)
        self.assertGreater(result["usage_detail"]["output_tokens"], 4096)

    def test_unbounded_output_requests_documented_provider_max_tokens(self):
        runtime = _Runtime([_response("end_turn", [{"text": _empty_result()}])])
        result = run_mcp_recommendations(
            self.report, self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: _Session(runtime), execution_settings=ExecutionSettings(
                mode="unbounded", max_rounds=None, max_queries=None, max_seconds=None,
                max_total_tokens=None, max_estimated_cost_usd=None,
                read_timeout_seconds=None, max_output_tokens=None),
        )
        self.assertEqual(result["status"], "completed_empty")
        self.assertEqual(runtime.requests[0]["inferenceConfig"]["maxTokens"], 64000)
        self.assertEqual(result["effective_limits"]["effective_max_output_tokens"], 64000)
        self.assertIsNone(result["requested_settings"]["max_output_tokens"])

    def test_provider_max_tokens_stop_is_reported_without_reading_mcp(self):
        runtime = _Runtime([_response("max_tokens", [{"text": "{"}], tokens=10)])
        mcp = _MCP()
        result = run_mcp_recommendations(
            self.report, self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: _Session(runtime), mcp_client_factory=lambda: mcp,
            execution_settings=ExecutionSettings(
                mode="custom", max_rounds=12, max_queries=18,
                max_seconds=180, max_total_tokens=None, max_estimated_cost_usd=None,
                read_timeout_seconds=60, max_output_tokens=8192),
        )
        self.assertEqual(result["error"]["code"], "RecommendationOutputTokenLimit")
        self.assertEqual(result["execution_status"], "limit_reached")
        self.assertEqual(result["usage_detail"]["output_tokens"], 5)
        self.assertFalse(mcp.entered)
        self.assertEqual(runtime.requests[0]["inferenceConfig"]["maxTokens"], 8192)

    def test_cancel_after_bedrock_keeps_known_usage_and_does_not_call_mcp(self):
        cancelled = {"value": False}

        class CancellingRuntime(_Runtime):
            def converse(self, **request):
                response = super().converse(**request)
                cancelled["value"] = True
                return response

        runtime = CancellingRuntime([_response("tool_use", [_tool("q1", "document_search", {
            "query": "IAM least privilege Bedrock", "measurement_id": "SEG-04",
        })], tokens=37)])
        mcp = _MCP()
        result = run_mcp_recommendations(
            self.report, self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: _Session(runtime), mcp_client_factory=lambda: mcp,
            execution_settings=ExecutionSettings(
                mode="custom", max_rounds=12, max_queries=18,
                max_seconds=180, max_total_tokens=None, max_estimated_cost_usd=None,
                read_timeout_seconds=60, max_output_tokens=8192),
            cancel_requested=lambda: cancelled["value"],
        )
        self.assertEqual(result["error"]["code"], "RecommendationCancelled")
        self.assertEqual(result["execution_status"], "cancelled")
        self.assertEqual((result["rounds"], result["queries"]), (1, 0))
        self.assertEqual((result["usage_detail"]["input_tokens"], result["usage_detail"]["output_tokens"]), (37, 5))
        self.assertEqual(len(runtime.requests), 1)
        self.assertFalse(mcp.entered)

    def test_mcp_failures_are_controlled_and_cost_remains_reported(self):
        runtime = _Runtime([_response("tool_use", [_tool("q1", "document_search", {
            "query": "IAM least privilege Bedrock", "measurement_id": "SEG-04",
        })])])
        mcp = _MCP(failure=OperationError("MCPUnavailable", "synthetic MCP failure", 502))
        result = self.run_engine(runtime, mcp)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "MCPUnavailable")
        self.assertEqual(result["usage"]["input_tokens"], 10)
        self.assertIn("status", result["cost_estimate"])
        self.assertTrue(mcp.exited)

    def test_custom_read_timeout_is_capped_by_the_global_execution_deadline(self):
        runtime = _Runtime([_response("end_turn", [{"text": _empty_result()}])])
        session = _Session(runtime)
        no_global_deadline = run_mcp_recommendations(
            self.report, self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: session,
            execution_settings=ExecutionSettings(mode="custom", read_timeout_seconds=20),
        )
        self.assertEqual(no_global_deadline["status"], "completed_empty")
        configured = session.runtime_configs[-1]
        self.assertEqual(configured.read_timeout, 20)

        runtime = _Runtime([_response("end_turn", [{"text": _empty_result()}])])
        session = _Session(runtime)
        bounded_total = run_mcp_recommendations(
            self.report, self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: session,
            execution_settings=ExecutionSettings(mode="custom", max_seconds=8, read_timeout_seconds=20),
        )
        self.assertEqual(bounded_total["status"], "completed_empty")
        self.assertEqual(bounded_total["effective_limits"]["read_timeout_seconds"], 20)
        configured = session.runtime_configs[-1]
        self.assertGreater(configured.connect_timeout, 0)
        self.assertLess(configured.connect_timeout, 8)
        self.assertGreater(configured.read_timeout, 0)
        self.assertLess(configured.read_timeout, 20)
        self.assertLessEqual(configured.connect_timeout + configured.read_timeout, 8)

    def test_mcp_public_doc_examples_allowed_but_evaluated_account_leaks_blocked(self):
        class _DocExampleMCP(_MCP):
            def __init__(self, context_text):
                super().__init__()
                self._context_text = context_text

            def search(self, query, *, limit=None, topics=None):
                self.search_calls.append({"query": query, "limit": limit, "topics": topics})
                return [{
                    "id": SOURCE_ID,
                    "url": SOURCE_URL,
                    "title": "AWS Tagging Guide",
                    "context": self._context_text,
                }]

        # Generic AWS doc examples (sample ARN, sample s3:// URI) must not trigger false positives.
        runtime = _Runtime([
            _response("tool_use", [_tool("q1", "document_search", {
                "query": "AWS resource tagging strategy and limitations",
                "measurement_id": "RES-01-M01",
            })]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        ok_result = self.run_engine(
            runtime,
            _DocExampleMCP("Example ARN arn:aws:s3:::amzn-s3-demo-bucket and s3://example-bucket/prefix"),
        )
        self.assertEqual(ok_result["status"], "completed_empty")

        # Real evaluated-account ID leaking in MCP result must still be blocked.
        evaluated_account = self.report["scope"]["account_ref"]
        runtime_leak = _Runtime([
            _response("tool_use", [_tool("q2", "document_search", {
                "query": "AWS resource tagging strategy and limitations",
                "measurement_id": "RES-01-M01",
            })]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        blocked = self.run_engine(
            runtime_leak,
            _DocExampleMCP(f"Leaked account {evaluated_account}"),
        )
        self.assertEqual(blocked["status"], "failed")
        self.assertEqual(blocked["error"]["code"], "SensitiveDataLeakBlocked")

    def test_mcp_query_blocks_lowercase_refs_case_variant_prefixes_and_unix_paths(self):
        from backend.recommendations.evidence_adapter import SensitiveLeakError, assert_safe_mcp_query

        report = deepcopy(self.report)
        report["resources"][0].setdefault("attributes", {})["objectPrefixes"] = ["Clients/AcmeSecretPrefix/"]
        blocked_queries = [
            "Amazon S3 encryption best practices for r-001",
            "AWS Bedrock security guidance for f-001",
            "Policy boundary pb-001 remediation",
            "Amazon S3 lifecycle rules for clients/acmesecretprefix/ data",
            "ARN:AWS:S3:::some-customer-bucket encryption",
            "AWS CLI credentials in /Users/alice/.aws/credentials",
            "AWS CLI config in /root/.aws/config",
        ]
        for query in blocked_queries:
            with self.subTest(query=query):
                with self.assertRaises(SensitiveLeakError):
                    assert_safe_mcp_query({"query": query}, report)

        # Also verify end-to-end blocking via the engine without touching MCP.
        runtime = _Runtime([
            _response("tool_use", [_tool("q-lower", "document_search", {"query": "Amazon S3 encryption for r-001"})]),
            _response("end_turn", [{"text": _empty_result()}]),
        ])
        mcp = _MCP()
        res = run_mcp_recommendations(
            report, self.config, evaluated_account=None, provenance=self.provenance,
            session_factory=lambda _settings: _Session(runtime), mcp_client_factory=lambda: mcp,
        )
        self.assertEqual(res["status"], "completed_empty")
        self.assertEqual(res["research_trace"]["rejections"][0]["code"], "MCPPrivacyRejected")
        self.assertEqual(mcp.search_calls, [])

    def test_mcp_query_allows_legitimate_docs_terms_with_short_resource_names(self):
        from backend.recommendations.evidence_adapter import SensitiveLeakError, assert_safe_mcp_query

        report = deepcopy(self.report)
        short_names = ("data", "keys", "access", "meta")
        for idx, short_name in enumerate(short_names):
            base = deepcopy(report["resources"][0])
            base["resource_id"] = f"res-short-extra-{idx}"
            base["name"] = short_name
            base["arn"] = f"arn:aws:s3:::acme-short-resource-{idx}"
            report["resources"].append(base)

        legitimate_queries = [
            "Amazon Bedrock Knowledge Bases metadata filtering best practices",
            "Amazon S3 bucket keys SSE-KMS cost optimization",
            "Amazon S3 Block Public Access account and bucket settings",
        ]
        for query in legitimate_queries:
            with self.subTest(allowed_query=query):
                assert_safe_mcp_query({"query": query}, report)

        # Standalone short non-generic resource name ("meta") must still be blocked as a token.
        with self.assertRaises(SensitiveLeakError):
            assert_safe_mcp_query({"query": "Amazon S3 meta configuration"}, report)

