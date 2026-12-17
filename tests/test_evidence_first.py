"""Evidence-First integration with offline AWS service doubles."""

import json
from hashlib import sha256
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from backend.storage.integration_storage import StorageError, _recommendation_run
from backend.recommendations.diagnostic_evidence import DiagnosticEvidence, compact_diagnostic
from backend.recommendations.evidence_first import EvidenceFirstRun
from backend.recommendations.execution import ExecutionSettings
from backend.recommendations.inference import InferenceConfig, OperationError
from backend.recommendations.mcp_e6_adapter import prepare_e6_input
from backend.recommendations.mcp_grounding import Grounding
from scripts.v2_int_01.freeze import FIXTURES
from test_mcp_engine import SOURCE_ID, SOURCE_URL, _MCP, _Runtime, _Session, _response, _tool
from test_strands_grounded import _case_refs
from mcp.types import Tool
from strands.tools.mcp import MCPAgentTool


PUBLIC_SECTION = "Public documentation text.\nPreserve the next line exactly.\n"
PASSAGE_ID = "psg_public_fixture"


def synthesis_fixture(case, passage_id=PASSAGE_ID):
    finding_ref, _, evidence_ref, fact = _case_refs(case)
    draft = {
        "action": "Revisar la configuración documentada.",
        "finding": "El diagnóstico registró el estado de la unidad.",
        "reason": "La documentación describe la opción de configuración.",
        "expected_benefit": "Aclarar el alcance de la configuración observada.",
        "priority": "medium", "type": "CONDITIONAL_IMPROVEMENT",
        "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "source_ids": [SOURCE_ID],
        "claims": [
            {"claim_id": "observacion", "type": "observed", "text": "El estado de la unidad está registrado.",
             "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "passage_ids": [],
             "observation": {"finding_ref": finding_ref, "ref": finding_ref, "path": ["status"],
                             "status": fact["status"], "value": fact["status"], "evidence_refs": [evidence_ref]}},
            {"claim_id": "documento", "type": "documented", "text": "El documento describe la opción evaluada.",
             "finding_refs": [], "evidence_refs": [], "passage_ids": [passage_id]},
        ],
        "conditions": ["Comprueba la modalidad del recurso."], "limitations": [],
    }
    return finding_ref, {"recommendations": [draft], "limitations": [], "no_recommendations_reason": "",
                         "research_needs": []}


class EvidenceScenarioRuntime(_Runtime):
    """Five simulated calls from topic search through verification of one candidate."""

    def __init__(self, case, *, selector_enabled=False):
        super().__init__([])
        self.case = case
        self.passage_id = None
        self.selector_enabled = selector_enabled

    def converse(self, **request):
        self.requests.append(request)
        round_number = len(self.requests)
        if round_number == 1:
            return _response("tool_use", [_tool("search", "document_search", {"query": "Amazon S3 documentation"})])
        if round_number == 2:
            return _response("tool_use", [_tool("read", "document_read", {"source_id": SOURCE_ID, "max_length": 4000})])
        if round_number == 3:
            result = request["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
            self.passage_id = result["passage_id"]
            finding, _ = synthesis_fixture(self.case, self.passage_id)
            basis = {"source_ids": [SOURCE_ID], "passage_ids": [self.passage_id], "gaps": []}
            result = {
                "research_status": "partial",
                "families": [{"family": "responsibility_metadata", "finding_refs": [finding],
                              "questions": ["¿Qué permite el servicio?"], "conditions": [], "exceptions": [],
                              "contradictions": [], "status": "investigated", **basis}],
                "findings": [{"finding_ref": finding, "status": "investigated", **basis}],
                "limitations": [],
            }
        elif round_number == 4 and self.selector_enabled:
            finding, _, _, _ = _case_refs(self.case)
            result = {"passages": [{"passage_id": self.passage_id, "assessments": [{
                "finding_ref": finding, "direct_answer": "answers", "compatibility": "conditional",
                "sufficiency": "partial", "conditions": ["Cuando se habilita la opción."],
                "exceptions": [], "contradictions": [], "relevance": "uncertain",
                "reason": "El pasaje contiene una condición aplicable.",
            }]}], "limitations": []}
        elif round_number == 4 + int(self.selector_enabled):
            _, result = synthesis_fixture(self.case, self.passage_id)
        elif round_number == 5 + int(self.selector_enabled):
            finding, _, evidence, _ = _case_refs(self.case)
            refs = {"finding_refs": [finding], "evidence_refs": [evidence], "passage_ids": [self.passage_id]}
            result = {
                "recommendation_id": "rec_000",
                "claims": [
                    {"claim_id": "rec_000:observacion", "verdict": "SUPPORTED",
                     "reason": "El estado se conserva.", "finding_refs": [finding],
                     "evidence_refs": [evidence], "passage_ids": []},
                    {"claim_id": "rec_000:documento", "verdict": "SUPPORTED",
                     "reason": "El pasaje respalda la afirmación.", "finding_refs": [],
                     "evidence_refs": [], "passage_ids": [self.passage_id]},
                ],
                "coherence": "COHERENT", "coherence_reason": "La acción es coherente con el hallazgo.",
                "coherence_refs": refs,
                "applicability": "SUPPORTED", "applicability_reason": "La condición queda explícita.",
                "applicability_refs": refs,
            }
        else:
            raise AssertionError(f"Ronda adicional inesperada: {round_number}")
        return _response("end_turn", [{"text": json.dumps(result)}])


class EvidenceLedgerTests(TestCase):
    def test_local_lab_seed_loads_the_frozen_case_idempotently(self):
        from backend.storage.integration_storage import MemoryStore
        from scripts.evidence_first.seed_lab import seed

        store = MemoryStore()
        summary = seed(store)
        self.assertEqual(summary, seed(store))
        self.assertEqual(summary.id, "V2-INT-01")
        saved = json.loads(store.get_scan(summary.account_id, summary.id))["report"]
        self.assertEqual(len(saved["measurements"]), 18)
        self.assertEqual(sum(row["type"] == "knowledge_base" for row in saved["resources"]), 2)

    def test_frozen_diagnostic_and_exact_ledger_are_retained(self):
        report = json.loads((FIXTURES / "e6-report.json").read_text())
        case = prepare_e6_input(report, origin="sanitized_import", orientation="grounded")
        archived = []
        run = EvidenceFirstRun(
            InferenceConfig(profile="fixture", region="us-east-1", model_id="us.anthropic.claude-sonnet-5-5"),
            ExecutionSettings(mode="unbounded"), None, None, "evidence_first", "none",
        )
        run.checkpoint_callback = lambda raw: archived.append(_recommendation_run({
            **raw, "account_id": "123456789012", "scan_id": "scan", "run_id": "run",
        }))
        run.local_evidence = DiagnosticEvidence(case.full_diagnostic)
        run.inference["local_evidence_calls"] = []
        run.research["grounding_recovery"] = {"diagnostic_sha256": "known", "batches": []}
        run.case = case

        run.prepare_ledger()

        ledger = archived[0]["evidence_ledger"]
        self.assertEqual(ledger["observations"], case.full_diagnostic["facts"])
        self.assertEqual(ledger["evidence"], case.full_diagnostic["evidence"])
        self.assertEqual(len(ledger["coverage"]), 73)
        self.assertEqual(ledger["stages"][0]["stage"], "evidence_preparation")
        self.assertEqual(archived[0]["status"], "failed")
        ledger["observations"][0]["exact"] = "  Line one.\nLine two.  "
        exact = _recommendation_run(archived[0])["evidence_ledger"]["observations"][0]["exact"]
        self.assertEqual(exact, "  Line one.\nLine two.  ")
        ledger["observations"][0]["exact"] = "password: example-secret"
        with self.assertRaises(StorageError):
            _recommendation_run(archived[0])

    def test_strands_investigates_with_the_compact_index_and_archives_exact_passages(self):
        report = json.loads((FIXTURES / "e6-report.json").read_text())
        case = prepare_e6_input(report, origin="sanitized_import", orientation="grounded")
        finding = case.payload["facts"][0]["finding_ref"]
        config = InferenceConfig(profile="fixture", region="us-east-1", model_id="us.anthropic.claude-sonnet-5-5")
        mcp = _MCP(read_handler=lambda *_args, **_kwargs: {"document": PUBLIC_SECTION})
        initial = (
            _response("tool_use", [_tool("search", "document_search", {"query": "Amazon S3 documentation"})]),
            _response("tool_use", [_tool("repeat", "document_search", {"query": "Amazon S3 documentation"})]),
            _response("tool_use", [_tool("read", "document_read", {"source_id": SOURCE_ID, "max_length": 4000})]),
        )

        class ResearchRuntime(_Runtime):
            def converse(self, **request):
                if self.responses:
                    return super().converse(**request)
                self.requests.append(request)
                tool_result = request["messages"][-1]["content"][0]["toolResult"]["content"][0]["json"]
                question = {"source_ids": [SOURCE_ID], "passage_ids": [tool_result["passage_id"]], "gaps": []}
                result = {
                    "research_status": "partial",
                    "families": [{"family": "responsibility_metadata", "finding_refs": [finding],
                                  "questions": ["¿Qué permite el servicio?"], "conditions": [], "exceptions": [],
                                  "contradictions": [], "status": "investigated", **question}],
                    "findings": [{"finding_ref": finding, "status": "investigated", **question}],
                    "limitations": [],
                }
                return _response("end_turn", [{"text": json.dumps(result)}])

        runtime = ResearchRuntime(initial)
        run = EvidenceFirstRun(config, ExecutionSettings(mode="unbounded"), None, None, "evidence_first", "none")
        run.case = case
        run.local_evidence = DiagnosticEvidence(case.full_diagnostic)
        run.diagnostic_index = compact_diagnostic(case.payload)
        run.grounding = Grounding(run.local_evidence, run.passages)
        run.research["grounding_recovery"] = {"diagnostic_sha256": "known", "batches": []}
        run.inference["local_evidence_calls"] = []
        with run.stack:
            run.prepare_ledger()
            run.investigate(_Session(runtime), lambda: mcp)

        self.assertEqual(len(mcp.search_calls), 1)
        self.assertEqual(len(mcp.read_calls), 1)
        self.assertEqual(run.evidence_ledger["coverage"][finding]["status"], "investigated")
        self.assertIn(PUBLIC_SECTION, [passage["text"] for passage in run.research["passages"]])
        self.assertEqual(len(runtime.requests), 4)
        initial_payload = json.loads(runtime.requests[0]["messages"][0]["content"][0]["text"])
        self.assertEqual(len(initial_payload["diagnostic_index"]["facts"]), 73)
        self.assertNotIn("observations", initial_payload)

    def direct_run(self, runtime, settings=None, cancelled=None):
        report = json.loads((FIXTURES / "e6-report.json").read_text())
        run = EvidenceFirstRun(
            InferenceConfig(profile="fixture", region="us-east-1", model_id="us.anthropic.claude-sonnet-5-5"),
            settings or ExecutionSettings(mode="unbounded"), None, cancelled, "evidence_first", "none",
        )
        run.case = prepare_e6_input(report, origin="sanitized_import", orientation="grounded")
        run.inference["local_evidence_calls"] = []
        run.session = _Session(runtime)
        return run

    def test_direct_converse_uses_a_clean_context_and_prices_each_configured_model(self):
        runtime = _Runtime([_response("end_turn", [{"text": '{"status":"ok"}'}], tokens=1000, output_tokens=200)] * 2)
        run = self.direct_run(runtime)
        schema = {"type": "object", "properties": {"status": {"type": "string"}},
                  "required": ["status"], "additionalProperties": False}
        run.direct("evidence_synthesis", "Comprueba la evidencia.", {"finding_refs": []}, schema)
        run.direct("evidence_synthesis", "Comprueba la evidencia.", {"finding_refs": []}, schema,
                   model_id="us.amazon.nova-lite-v1:0")

        sonnet, nova = runtime.requests
        self.assertEqual(sonnet["modelId"], "us.anthropic.claude-sonnet-5-5")
        self.assertIn("textFormat", sonnet["outputConfig"])
        self.assertEqual(nova["modelId"], "us.amazon.nova-lite-v1:0")
        self.assertNotIn("outputConfig", nova)
        for request in runtime.requests:
            self.assertEqual(len(request["messages"]), 1)
            self.assertNotIn("toolConfig", request)
            self.assertNotIn("temperature", request["inferenceConfig"])
        self.assertNotEqual(run.attempts[0].estimated_cost_usd, run.attempts[1].estimated_cost_usd)
        self.assertAlmostEqual(run.execution_cost(run.usage)["estimated_cost_usd"],
                               sum(attempt.estimated_cost_usd for attempt in run.attempts))

    def test_direct_call_counts_truncation_and_respects_round_limit(self):
        runtime = _Runtime([_response("max_tokens", [{"text": '{"status":'}], tokens=100)])
        run = self.direct_run(runtime, ExecutionSettings(mode="custom", max_rounds=1))
        with self.assertRaises(OperationError) as error:
            run.direct("evidence_synthesis", "Comprueba la evidencia.", {})
        self.assertEqual(error.exception.code, "RecommendationOutputTokenLimit")
        self.assertEqual(run.usage["input_tokens"], 100)
        with self.assertRaises(OperationError) as error:
            run.direct("evidence_synthesis", "Comprueba la evidencia.", {})
        self.assertEqual(error.exception.code, "RecommendationRoundLimit")
        self.assertEqual(len(runtime.requests), 1)

    def test_direct_cancellation_keeps_usage_for_the_sent_call(self):
        cancelled = Event()

        class CancelledRuntime(_Runtime):
            def converse(self, **request):
                cancelled.set()
                return super().converse(**request)

        runtime = CancelledRuntime([_response("end_turn", [{"text": '{"status":"ok"}'}], tokens=100)])
        run = self.direct_run(runtime, cancelled=cancelled.is_set)
        with self.assertRaises(OperationError) as error:
            run.direct("evidence_synthesis", "Comprueba la evidencia.", {})
        self.assertEqual(error.exception.code, "RecommendationCancelled")
        self.assertEqual(run.usage["input_tokens"], 100)

    def test_one_focused_investigation_preserves_previously_validated_items(self):
        run = self.direct_run(_Runtime([]))
        initial = {
            "proposals": {"rec_000": {}}, "accepted": {"rec_000": {"item": {"finding_refs": ["F-001"]}}},
            "rejected": {}, "limitations": [], "reason": "", "research_needs": ["F-002"],
        }
        focused = {"findings": [{"finding_ref": "F-002", "passage_ids": ["psg_focused"]}]}
        followup = {
            "proposals": {"rec_001": {}}, "accepted": {"rec_001": {"item": {"finding_refs": ["F-002"]}}},
            "rejected": {}, "limitations": [], "reason": "", "research_needs": ["F-002"],
        }
        with (
            patch.object(run, "synthesize_and_validate", side_effect=[initial, followup]) as synthesize,
            patch.object(run, "investigate", return_value=focused) as investigate,
        ):
            result = run.synthesize_case(None, None, {"findings": []})
        investigate.assert_called_once_with(None, None, focus=["F-002"], prior={"findings": []})
        self.assertEqual(synthesize.call_count, 2)
        self.assertEqual(list(result["accepted"]), ["rec_000", "rec_001"])
        self.assertEqual(result["accepted"]["rec_000"], initial["accepted"]["rec_000"])
        self.assertEqual(result["research_needs"], ["F-002"])

    def test_clean_synthesis_receives_the_original_passage_and_reuses_grounding(self):
        from backend.recommendations.evidence_synthesis import synthesize

        runtime = _Runtime([])
        run = self.direct_run(runtime)
        run.local_evidence = DiagnosticEvidence(run.case.full_diagnostic)
        run.diagnostic_index = compact_diagnostic(run.case.payload)
        run.grounding = Grounding(run.local_evidence, run.passages)
        run.research["grounding_recovery"] = {"diagnostic_sha256": "known", "batches": []}
        run.sources[SOURCE_ID] = {"id": SOURCE_ID, "title": "Public documentation", "url": SOURCE_URL}
        run.passages[PASSAGE_ID] = {"id": PASSAGE_ID, "source_id": SOURCE_ID, "text": PUBLIC_SECTION}
        run.prepare_ledger()
        finding_ref, draft = synthesis_fixture(run.case)
        runtime.responses.append(_response("end_turn", [{"text": json.dumps(draft)}]))
        batch = synthesize(run, {"findings": [{"finding_ref": finding_ref, "source_ids": [SOURCE_ID],
                                               "passage_ids": [PASSAGE_ID]}]}, focus=[finding_ref])

        self.assertEqual(list(batch["accepted"]), ["rec_000"], batch["rejected"])
        recommendation = batch["accepted"]["rec_000"]["item"]
        self.assertEqual(recommendation["finding_refs"], [finding_ref])
        self.assertEqual(recommendation["practices"][0]["url"], SOURCE_URL)
        self.assertEqual([row["type"] for row in recommendation["claims"]], ["observed", "documented"])
        request, = runtime.requests
        self.assertEqual(len(request["messages"]), 1)
        self.assertNotIn("toolConfig", request)
        self.assertIn(PUBLIC_SECTION, json.loads(request["messages"][0]["content"][0]["text"])["passages"][0]["text"])

    def test_frozen_scenario_passes_the_point_verification_without_tools_or_agent_history(self):
        run = self.direct_run(_Runtime([]))
        run.local_evidence = DiagnosticEvidence(run.case.full_diagnostic)
        run.diagnostic_index = compact_diagnostic(run.case.payload)
        run.grounding = Grounding(run.local_evidence, run.passages)
        run.research["grounding_recovery"] = {"diagnostic_sha256": "known", "batches": []}
        runtime = EvidenceScenarioRuntime(run.case)
        run.verifier_model_id = "us.amazon.nova-lite-v1:0"

        with run.stack:
            run.invoke(_Session(runtime), lambda: _MCP(read_handler=lambda *_a, **_k: {"document": PUBLIC_SECTION}), None)

        self.assertEqual(list(run.verified_candidates), ["rec_000"], run.evidence_ledger["verification"])
        self.assertEqual(len(runtime.requests), 5)
        last = runtime.requests[-1]
        self.assertEqual(last["modelId"], "us.amazon.nova-lite-v1:0")
        self.assertEqual(len(last["messages"]), 1)
        self.assertNotIn("toolConfig", last)
        self.assertNotIn("outputConfig", last)
        self.assertEqual(json.loads(last["messages"][0]["content"][0]["text"])["document_passages"][0]["text"],
                         PUBLIC_SECTION)

    def test_global_budget_stop_preserves_verified_work_and_cancellation_stays_terminal(self):
        run = self.direct_run(_Runtime([]))
        run.evidence_ledger["coverage"] = {"F-001": {"status": "investigated"}}
        item = {"id": "rec_000", "finding_refs": ["F-001"], "practices": []}
        run.verification_progress({"rec_000": {"item": item, "grounding": {}}}, {}, [], [])

        run.fail(OperationError("RecommendationTokenLimit", "Se alcanzó el límite."))

        self.assertEqual(run.result["status"], "partial")
        self.assertEqual(run.result["items"], [item])
        self.assertEqual(run.evidence_ledger["coverage"]["F-001"]["status"], "recommendation_generated")

        run.fail(OperationError("RecommendationCancelled", "Cancelada."))

        self.assertEqual(run.result["execution_status"], "cancelled")
        self.assertEqual(run.result["items"], [])

    def test_optional_document_selector_is_executed_between_research_and_synthesis(self):
        from backend.recommendations.inference import DiagnosticProvenance
        from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations

        report = json.loads((FIXTURES / "e6-report.json").read_text())
        case = prepare_e6_input(report, origin="sanitized_import", orientation="evidence_first")
        runtime = EvidenceScenarioRuntime(case, selector_enabled=True)

        result = run_mcp_recommendations(
            report, InferenceConfig(profile="fixture", region="us-east-1", model_id="us.anthropic.claude-sonnet-5-5"),
            evaluated_account=None, provenance=DiagnosticProvenance(None, None, "sanitized_import", False),
            orientation="evidence_first", allow_unverified_import=True, document_selector_enabled=True,
            execution_settings={"mode": "unbounded"}, session_factory=lambda _settings: _Session(runtime),
            mcp_client_factory=lambda: _MCP(read_handler=lambda *_a, **_k: {"document": PUBLIC_SECTION}),
        )

        self.assertEqual(result["status"], "partial", result.get("error"))
        self.assertEqual(result["evidence_ledger"]["document_selection"]["status"], "completed")
        phases = [row["stage"] for row in result["evidence_ledger"]["stages"]]
        self.assertLess(phases.index("evidence_research"), phases.index("evidence_document_selection"))
        self.assertLess(phases.index("evidence_document_selection"), phases.index("evidence_synthesis"))
        self.assertEqual(runtime.requests[3]["modelId"], "us.amazon.nova-lite-v1:0")
        self.assertNotIn("toolConfig", runtime.requests[3])
        self.assertEqual([item["id"] for item in result["items"]], ["rec_000"])

    def test_document_options_are_validated_only_for_the_evidence_orientation(self):
        from pydantic import ValidationError
        from backend.api.integration_schemas import RecommendationRequest

        config = {"confirm": True, "orientation": "evidence_first", "documentation_mcp": "both",
                  "document_selector_enabled": True, "document_selector_model_id": "us.amazon.nova-lite-v1:0"}
        self.assertEqual(RecommendationRequest.model_validate(config).documentation_mcp, "both")
        for invalid in ({"orientation": "grounded"}, {"document_selector_enabled": False},
                        {"documentation_mcp": "unknown"}, {"document_selector_enabled": "true"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                RecommendationRequest.model_validate({**config, **invalid})

    def test_documentation_mcp_tools_run_through_strands_alone_and_with_knowledge(self):
        source_id = "src_doc_" + sha256(SOURCE_URL.encode()).hexdigest()[:16]

        class DocClient(_MCP):
            def list_tools_sync(self):
                schemas = {"search_documentation": {"search_phrase": {}, "limit": {}},
                           "read_documentation": {"url": {}, "max_length": {}, "start_index": {}}}
                return [MCPAgentTool(Tool(name=name, inputSchema={"type": "object", "properties": props}), self)
                        for name, props in schemas.items()]

            async def call_tool_async(self, *, name, arguments, tool_use_id, **kwargs):
                if name == "search_documentation":
                    self.search_calls.append(arguments)
                    content = {"search_results": [{"url": SOURCE_URL, "title": "S3 documentation",
                                                   "snippet": "An exact search result."}]}
                else:
                    self.read_calls.append(arguments)
                    content = {"content": PUBLIC_SECTION}
                return {"toolUseId": tool_use_id, "content": [], "status": "success", "structuredContent": content}

        for mode in ("documentation", "both"):
            with self.subTest(mode=mode):
                doc, knowledge = DocClient(), _MCP()
                initial = [
                    _response("tool_use", [_tool("doc-search", "documentation_search",
                                                {"search_phrase": "S3 encryption configuration guide"})]),
                ]
                if mode == "both":
                    initial.append(_response("tool_use", [_tool("knowledge", "document_search",
                                                              {"query": "AWS Well-Architected data protection"})]))
                initial.extend([
                    _response("tool_use", [_tool("doc-read", "documentation_read", {"source_id": source_id})]),
                    _response("end_turn", [{"text": json.dumps({
                        "research_status": "partial", "families": [], "findings": [], "limitations": [],
                    })}]),
                ])
                runtime = _Runtime(initial)
                run = self.direct_run(runtime)
                run.documentation_mcp, run.documentation_client_factory = mode, lambda: doc
                run.local_evidence = DiagnosticEvidence(run.case.full_diagnostic)
                run.diagnostic_index = compact_diagnostic(run.case.payload)
                run.grounding = Grounding(run.local_evidence, run.passages)
                run.research["grounding_recovery"] = {"diagnostic_sha256": "known", "batches": []}
                with run.stack:
                    run.prepare_ledger()
                    run.investigate(_Session(runtime), lambda: knowledge)

                self.assertEqual(len(doc.search_calls), 1)
                self.assertEqual(len(doc.read_calls), 1)
                self.assertEqual(len(knowledge.search_calls), int(mode == "both"))
                self.assertTrue(any(row.get("server") == "documentation" and row["text"] == PUBLIC_SECTION
                                    for row in run.research["passages"]))
