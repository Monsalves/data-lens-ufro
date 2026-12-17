"""Offline tests for on-demand diagnostic evidence and grounded recommendations."""

from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest import TestCase

from backend.assessment.e6_model import MEASURED, PARTIAL, UNKNOWN
from backend.api.integration_schemas import RecommendationRun
from backend.storage.integration_storage import _recommendation_run
from backend.reporting.recommendation_history import render_recommendation_history
from backend.recommendations.diagnostic_evidence import DiagnosticEvidence
from backend.recommendations.execution import ExecutionSettings
from backend.recommendations.inference import DiagnosticProvenance, InferenceConfig, OperationError
from backend.recommendations.mcp_e6_adapter import prepare_e6_input, run_mcp_recommendations
from backend.recommendations.mcp_grounding import GROUNDED_SCHEMA, Grounding
from test_e6_evidence import fixture_scan
from test_mcp_engine import MODEL, SOURCE_ID, SOURCE_URL, _MCP, _Runtime, _Session, _response, _tool


MULTILINE_PAGE = "First verified line.\nSecond exact line with <source> & context.\n"


def _passage_id(source_id, origin, text, *, start=None, end=None, after=None, total=None):
    key = json.dumps([source_id, origin, start, end, after, total, text], ensure_ascii=False, separators=(",", ":"))
    return "psg_" + sha256(key.encode()).hexdigest()[:24]


def _base_grounding(*, observation_value=0, observation_status=MEASURED, evidence_refs=None,
                    observation_path=None, passage_id="psg_fixture0000000000000000", source_id="src_public"):
    return {
        "observations": [{
            "finding_ref": "F-001", "ref": "F-001", "path": observation_path or ["values", "facts", "count"],
            "value": observation_value, "status": observation_status,
            "evidence_refs": ["E-001"] if evidence_refs is None and observation_status == MEASURED else evidence_refs or [],
        }],
        "technical_claims": [{"statement": "La documentación respalda el control indicado.",
                              "passage_ids": [passage_id]}],
        "associations": [], "interpretations": [], "conditions": [], "limitations": [],
    }


def _fake_diagnostic(status=MEASURED):
    evidence_outcome = "success" if status == MEASURED else "access_denied"
    diagnostic = {
        "facts": [{"finding_ref": "F-001", "status": status, "scope_refs": ["R-001"],
                   "evidence_refs": ["E-001"], "values": {
                       "facts": {"count": 0, "enabled": False},
                       "indicators": [{"key": "events", "value": 0, "status": status, "evidence_refs": ["E-001"]}],
                   }}],
        "evidence": [{"evidence_ref": "E-001", "outcome": evidence_outcome}],
        "resources": [
            {"resource_ref": "R-001", "evidence_refs": ["E-001"], "attributes": {"count": 0, "enabled": False}},
            {"resource_ref": "R-002", "evidence_refs": ["E-001"], "attributes": {}},
        ],
        "architecture": [{"relationship_ref": "REL-001", "from_ref": "R-001", "to_ref": "R-002",
                           "relation_type": "uses", "certainty": "confirmed"}],
    }

    def resolve(ref, path):
        sections = {"F-": ("facts", "finding_ref"), "E-": ("evidence", "evidence_ref"),
                    "R-": ("resources", "resource_ref"), "REL-": ("architecture", "relationship_ref")}
        section, key = next((v for prefix, v in sections.items() if ref.startswith(prefix)))
        value = next(row for row in diagnostic[section] if row[key] == ref)
        for part in path:
            value = value[part]
        return value

    return SimpleNamespace(diagnostic=diagnostic, resolve=resolve)


def _case(orientation="grounded"):
    report, _ = fixture_scan("MANAGED")
    return report, prepare_e6_input(report, guidance_enabled=orientation == "guides", orientation=orientation,
                                    origin="synthetic_scenario")


def _case_refs(case):
    finding_ref, finding = next((ref, item) for ref, item in case.reference_map.finding_by_ref.items()
                                if case.reference_map.finding_evidence_refs.get(ref))
    evidence_refs = case.reference_map.finding_evidence_refs[finding_ref]
    evidence_by_ref = {row["evidence_ref"]: row for row in case.full_diagnostic["evidence"]}
    evidence_ref = next(ref for ref in evidence_refs if evidence_by_ref[ref].get("outcome") == "success")
    fact = next(row for row in case.full_diagnostic["facts"] if row["finding_ref"] == finding_ref)
    return finding_ref, finding, evidence_ref, fact


def _raw_grounded(case, passage_id, *, observation_value=None, quote=None, association=None):
    finding_ref, finding, evidence_ref, fact = _case_refs(case)
    value = fact["status"] if observation_value is None else observation_value
    grounding = {
        "observations": [{"finding_ref": finding_ref, "ref": finding_ref, "path": ["status"],
                          "value": value, "status": fact["status"], "evidence_refs": [evidence_ref]}],
        "technical_claims": [{"statement": "La documentación pública describe el control.",
                              "passage_ids": [passage_id], **({"quote": quote} if quote else {})}],
        "associations": [association] if association else [],
        "interpretations": [], "conditions": [], "limitations": [],
    }
    return json.dumps({
        "recommendations": [{"action": "Revisar el control observado.",
                             "finding": "La evidencia requiere contexto adicional.",
                             "reason": "Se verificó la medición y la documentación citada.",
                             "priority": "undetermined", "finding_refs": [finding_ref],
                             "evidence_refs": [evidence_ref], "source_ids": [SOURCE_ID],
                             "type": "EVIDENCE_CHECK", "grounding": grounding}],
        "limitations": [], "no_recommendations_reason": "",
    }, ensure_ascii=False)


class GroundingContractTests(TestCase):
    def setUp(self):
        self.passages = {"psg_fixture0000000000000000": {
            "id": "psg_fixture0000000000000000", "source_id": "src_public",
            "text": "A technical claim.\nA second line.", "origin": "read",
        }}

    def verify(self, status=MEASURED, **kwargs):
        verifier = Grounding(_fake_diagnostic(status), deepcopy(self.passages))
        raw = _base_grounding(observation_status=status, **kwargs)
        evidence_refs = ["E-001"] if status == MEASURED else []
        return verifier.verify(raw, "$.grounding", ["F-001"], evidence_refs, ["src_public"])

    def test_exact_zero_and_false_values_preserve_json_types(self):
        cases = (
            (0, "F-001", ["values", "facts", "count"], "recorded_fact"),
            (False, "F-001", ["values", "facts", "enabled"], "recorded_fact"),
            (False, "R-001", ["attributes", "enabled"], "configuration"),
            (0, "F-001", ["values", "indicators", 0, "value"], "indicator"),
        )
        for value, ref, path, basis in cases:
            with self.subTest(path=path):
                verifier = Grounding(_fake_diagnostic(), deepcopy(self.passages))
                row = _base_grounding(observation_value=value, observation_path=path)
                row["observations"][0]["ref"] = ref
                checked = verifier.verify(row, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
                self.assertEqual(checked["observations"][0]["value_json"], json.dumps(value))
                self.assertEqual(checked["observations"][0]["basis"], basis)
        for value, path in ((False, ["values", "facts", "count"]), (0, ["values", "facts", "enabled"])):
            with self.subTest(mismatched=value):
                verifier = Grounding(_fake_diagnostic(), deepcopy(self.passages))
                with self.assertRaises(OperationError) as caught:
                    verifier.verify(_base_grounding(observation_value=value, observation_path=path),
                                    "$.grounding", ["F-001"], ["E-001"], ["src_public"])
                self.assertEqual(caught.exception.code, "InvalidRecommendationOutput")

    def test_partial_and_unknown_statuses_are_retained_without_claiming_measurement(self):
        for status in (PARTIAL, UNKNOWN):
            with self.subTest(status=status):
                checked = self.verify(status=status)
                self.assertEqual(checked["observations"][0]["status"], status)
                self.assertEqual(checked["observations"][0]["evidence_refs"], [])

    def test_nonexistent_passage_quote_and_unlinked_association_are_rejected(self):
        verifier = Grounding(_fake_diagnostic(), deepcopy(self.passages))
        row = _base_grounding()
        row["technical_claims"][0].update(quote={"passage_id": "psg_missing0000000000000000", "text": "A technical claim."})
        with self.assertRaises(OperationError):
            verifier.verify(row, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
        verifier = Grounding(_fake_diagnostic(), deepcopy(self.passages))
        row = _base_grounding()
        row["associations"] = [{"relationship_ref": "REL-404", "from_ref": "R-001", "to_ref": "R-002",
                                "relation_type": "uses", "certainty": "confirmed"}]
        with self.assertRaises(OperationError):
            verifier.verify(row, "$.grounding", ["F-001"], ["E-001"], ["src_public"])

    def test_observed_association_and_multiline_quote_return_exact_offsets(self):
        verifier = Grounding(_fake_diagnostic(), deepcopy(self.passages))
        row = _base_grounding()
        row["technical_claims"][0]["quote"] = {
            "passage_id": "psg_fixture0000000000000000", "text": "A technical claim.\nA second line.",
        }
        row["associations"] = [{"relationship_ref": "REL-001", "from_ref": "R-001", "to_ref": "R-002",
                                "relation_type": "uses", "certainty": "confirmed"}]
        checked = verifier.verify(row, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
        self.assertEqual(checked["technical_claims"][0]["quote"], {
            "passage_id": "psg_fixture0000000000000000", "start": 0, "end": len("A technical claim.\nA second line."),
        })
        self.assertEqual(checked["associations"][0]["relationship_ref"], "REL-001")

    def test_quote_offsets_are_validated_as_an_exact_passage_slice(self):
        verifier = Grounding(_fake_diagnostic(), deepcopy(self.passages))
        row = _base_grounding()
        row["technical_claims"][0]["quote"] = {
            "passage_id": "psg_fixture0000000000000000", "start": 0, "end": 18}
        checked = verifier.verify(row, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
        self.assertEqual(checked["technical_claims"][0]["quote"], row["technical_claims"][0]["quote"])
        for quote in (
            {"passage_id": "psg_fixture0000000000000000", "start": -1, "end": 18},
            {"passage_id": "psg_missing0000000000000000", "start": 0, "end": 18},
        ):
            with self.subTest(quote=quote), self.assertRaises(OperationError):
                row = _base_grounding()
                row["technical_claims"][0]["quote"] = quote
                verifier.verify(row, "$.grounding", ["F-001"], ["E-001"], ["src_public"])

    def test_indicator_key_selector_defaults_to_value_and_rejects_ambiguous_or_conflicting_values(self):
        diagnostic = _fake_diagnostic()
        verifier = Grounding(diagnostic, deepcopy(self.passages))
        for field in (None, "value"):
            observation = {"finding_ref": "F-001", "indicator_key": "events", "value": 0,
                          "status": MEASURED, "evidence_refs": ["E-001"]}
            if field is not None:
                observation["field"] = field
            raw = _base_grounding()
            raw["observations"] = [observation]
            checked = verifier.verify(raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
            self.assertEqual(checked["observations"][0]["value_json"], "0")
            self.assertEqual(checked["observations"][0]["basis"], "indicator")
        for observation in (
            {"finding_ref": "F-001", "indicator_key": "absent", "value": 0,
             "status": MEASURED, "evidence_refs": ["E-001"]},
            {"finding_ref": "F-001", "indicator_key": "events", "field": "value", "value": 1,
             "status": MEASURED, "evidence_refs": ["E-001"]},
        ):
            with self.subTest(observation=observation), self.assertRaises(OperationError):
                raw = _base_grounding()
                raw["observations"] = [observation]
                Grounding(_fake_diagnostic(), deepcopy(self.passages)).verify(
                    raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
        ambiguous = _fake_diagnostic()
        ambiguous.diagnostic["facts"][0]["values"]["indicators"].append(
            {"key": "events", "value": 1, "status": MEASURED, "evidence_refs": ["E-001"]})
        raw = _base_grounding()
        raw["observations"] = [{"finding_ref": "F-001", "indicator_key": "events", "value": 0,
                                "status": MEASURED, "evidence_refs": ["E-001"]}]
        with self.assertRaises(OperationError):
            Grounding(ambiguous, deepcopy(self.passages)).verify(raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])

    def test_relationship_ref_selector_resolves_only_in_scope_relationships(self):
        verifier = Grounding(_fake_diagnostic(), deepcopy(self.passages))
        raw = _base_grounding()
        raw["associations"] = [{"relationship_ref": "REL-001"}]
        checked = verifier.verify(raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
        self.assertEqual(checked["associations"][0]["relation_type"], "uses")
        raw["associations"] = [{"relationship_ref": "REL-404"}]
        with self.assertRaises(OperationError):
            verifier.verify(raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])

    def test_indicator_value_without_successful_evidence_is_rejected(self):
        diagnostic = _fake_diagnostic()
        diagnostic.diagnostic["evidence"][0]["outcome"] = "access_denied"
        raw = _base_grounding()
        raw["observations"] = [{"finding_ref": "F-001", "indicator_key": "events", "value": 0,
                                "status": MEASURED, "evidence_refs": ["E-001"]}]
        with self.assertRaises(OperationError):
            Grounding(diagnostic, deepcopy(self.passages)).verify(
                raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])

    def test_measured_values_need_successful_evidence_and_resources_must_be_in_scope(self):
        diagnostic = _fake_diagnostic()
        diagnostic.diagnostic["evidence"][0]["outcome"] = "access_denied"
        observation = {"finding_ref": "F-001", "ref": "F-001", "path": ["values", "facts", "count"],
                       "value": 0, "status": MEASURED, "evidence_refs": ["E-001"]}
        raw = _base_grounding()
        raw["observations"] = [observation]
        with self.assertRaises(OperationError):
            Grounding(diagnostic, deepcopy(self.passages)).verify(
                raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])
        observation.update(ref="R-002", path=["attributes", "count"])
        with self.assertRaises(OperationError):
            Grounding(_fake_diagnostic(), deepcopy(self.passages)).verify(
                raw, "$.grounding", ["F-001"], ["E-001"], ["src_public"])


class LocalEvidencePagingTests(TestCase):
    def test_local_evidence_returns_bounded_pages_that_reconstruct_the_exact_value(self):
        original = "línea con acento\n" + ("evidence-data-" * 900)
        evidence = DiagnosticEvidence({"case_ref": "CASE-12345678", "scope": {"long_value": original}})
        offset = 0
        chunks = []
        while True:
            result = evidence.tool(ref="CASE-12345678", path=["scope", "long_value"], offset=offset)
            self.assertEqual(result["status"], "success")
            page = result["content"][0]["json"]
            chunks.append(page["serialized"])
            if page["next_offset"] is None:
                break
            self.assertGreater(page["next_offset"], offset)
            offset = page["next_offset"]
        self.assertGreater(len(chunks), 1)
        self.assertEqual(json.loads("".join(chunks)), original)


class StrandsGroundedTests(TestCase):
    def setUp(self):
        self.config = InferenceConfig(profile="mcp-test", region="us-east-1", model_id=MODEL)
        self.provenance = DiagnosticProvenance(None, None, "synthetic_scenario", True)

    def invoke(self, runtime, *, mcp=None, report=None, orientation="grounded", execution_settings=None,
               event_callback=None, cancel_requested=None):
        mcp = mcp or _MCP()
        session = _Session(runtime)
        report = report if report is not None else _case(orientation)[0]
        result = run_mcp_recommendations(report, self.config, provenance=self.provenance,
            evaluated_account=None, orientation=orientation, guidance_enabled=orientation == "guides",
            session_factory=lambda _config: session, mcp_client_factory=lambda: mcp,
            execution_settings=execution_settings, event_callback=event_callback,
            cancel_requested=cancel_requested)
        return result, runtime, mcp

    def test_on_demand_uses_local_converse_tool_and_keeps_guidance_disabled(self):
        report, case = _case("on_demand")
        finding_ref, _, _, fact = _case_refs(case)
        runtime = _Runtime([
            _response("tool_use", [_tool("evidence-1", "inspect_diagnostic_evidence",
                                          {"ref": finding_ref, "path": ["status"]})]),
            _response("end_turn", [{"text": json.dumps({"recommendations": [], "limitations": [],
                                                          "no_recommendations_reason": "No hay evidencia suficiente."})}]),
        ])
        result, runtime, mcp = self.invoke(runtime, report=report, orientation="on_demand")
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertEqual((result["orientation"], result["guidance_enabled"]), ("on_demand", False))
        self.assertEqual(result["context_breakdown"]["initial_diagnostic_bytes"] > 0, True)
        calls = result["inference_config"]["local_evidence_calls"]
        self.assertEqual((calls[0]["ref"], calls[0]["status"]), (finding_ref, "success"))
        self.assertIn("inspect_diagnostic_evidence", [t["toolSpec"]["name"] for t in runtime.requests[0]["toolConfig"]["tools"]])
        self.assertIn('"value": "MEASURED"', json.dumps(runtime.requests[1]["messages"]))
        self.assertFalse(mcp.search_calls)
        self.assertTrue(all("inspect_diagnostic_evidence" not in t["toolSpec"]["name"] for t in runtime.requests[0]["toolConfig"]["tools"]
                            if t["toolSpec"]["name"].startswith("aws___")))

    def test_grounded_converse_research_and_local_lookup_archive_passages_and_verification(self):
        report, case = _case("grounded")
        finding_ref, _, _, fact = _case_refs(case)
        next_page = "Third page: preserve the exact source text.\n"
        pages = {0: MULTILINE_PAGE, len(MULTILINE_PAGE): next_page}
        mcp = _MCP(search_result=[{"id": SOURCE_ID, "url": SOURCE_URL, "title": "AWS reference",
                                   "context": "Search excerpt with a public claim."}],
                   read_result={"id": SOURCE_ID, "url": SOURCE_URL, "title": "AWS reference",
                                "document": MULTILINE_PAGE, "start_index": 0, "requested_max_length": 10000,
                                "returned_length": len(MULTILINE_PAGE), "next_start_index": len(MULTILINE_PAGE)},
                   read_handler=lambda sid, *, max_length=None, start_index=0: {
                       "id": sid, "url": SOURCE_URL, "title": "AWS reference", "document": pages[start_index],
                       "start_index": start_index, "requested_max_length": max_length,
                       "returned_length": len(pages[start_index]), "next_start_index": start_index+len(pages[start_index])})
        search_pid = _passage_id(SOURCE_ID, "search", "Search excerpt with a public claim.")
        pid = _passage_id(SOURCE_ID, "read", MULTILINE_PAGE, start=0, end=len(MULTILINE_PAGE),
                          after=len(MULTILINE_PAGE), total=10_000_000)
        next_pid = _passage_id(SOURCE_ID, "read", next_page, start=len(MULTILINE_PAGE),
                               end=len(MULTILINE_PAGE)+len(next_page),
                               after=len(MULTILINE_PAGE)+len(next_page), total=10_000_000)
        output = _raw_grounded(case, pid, quote={"passage_id": pid, "text": "First verified line.\nSecond exact line"})
        runtime = _Runtime([
            _response("tool_use", [_tool("evidence-1", "inspect_diagnostic_evidence",
                                          {"ref": finding_ref, "path": ["status"]})]),
            _response("tool_use", [_tool("search-1", "document_search", {"query": "Amazon S3 public encryption guidance"})]),
            _response("tool_use", [_tool("read-1", "document_read", {"source_id": SOURCE_ID,
                                                                        "start_index": 0, "max_length": 10000})]),
            _response("tool_use", [_tool("read-2", "document_read", {"source_id": SOURCE_ID,
                                                                        "start_index": len(MULTILINE_PAGE), "max_length": 10000})]),
            _response("end_turn", [{"text": output}]),
        ])
        result, runtime, mcp = self.invoke(runtime, mcp=mcp, report=report, orientation="grounded")
        self.assertEqual(result["status"], "completed", result.get("error"))
        self.assertEqual((result["orientation"], result["guidance_enabled"]), ("grounded", False))
        self.assertEqual([c["source_id"] for c in mcp.read_calls], [SOURCE_ID, SOURCE_ID])
        self.assertEqual([c["start_index"] for c in mcp.read_calls], [0, len(MULTILINE_PAGE)])
        self.assertIn("Third page: preserve the exact source text.", json.dumps(runtime.requests[4]["messages"]))
        self.assertEqual(result["research_trace"]["passages"][0]["source_id"], SOURCE_ID)
        archived_passages = {row["id"] for row in result["research_trace"]["passages"]}
        self.assertEqual(archived_passages, {search_pid, pid, next_pid})
        self.assertEqual(result["research_trace"]["searches"][0]["returned_passage_ids"], [search_pid])
        self.assertEqual(result["research_trace"]["grounding"][0]["recommendation_id"], result["items"][0]["id"])
        checked = result["research_trace"]["grounding"][0]["grounding"]
        self.assertEqual(checked["observations"][0]["value_json"], json.dumps(fact["status"]))
        quote_start = MULTILINE_PAGE.index("First verified line.\nSecond exact line")
        self.assertEqual(checked["technical_claims"][0]["quote"], {"passage_id": pid, "start": quote_start,
                                                                   "end": quote_start+len("First verified line.\nSecond exact line")})
        archived = _recommendation_run({**result, "account_id": "210987654321",
                                        "scan_id": "fixture", "run_id": "rr_grounded_fixture"})
        saved = next(row for row in archived["research_trace"]["passages"] if row["id"] == pid)
        self.assertEqual(saved["text"], MULTILINE_PAGE)
        self.assertIn("grounding", GROUNDED_SCHEMA["properties"]["recommendations"]["items"]["properties"])
        self.assertIn("grounding", GROUNDED_SCHEMA["properties"]["recommendations"]["items"]["required"])
        self.assertIn("inspect_diagnostic_evidence", [t["toolSpec"]["name"] for t in runtime.requests[0]["toolConfig"]["tools"]])
        self.assertEqual(result["inference_config"]["local_evidence_calls"][0]["ref"], finding_ref)

    def test_invalid_local_selector_or_instruction_is_sanitized_before_replay(self):
        marker = "PRIVATE-INSTRUCTION-DO-NOT-RETAIN"
        events = []
        runtime = _Runtime([
            _response("tool_use", [_tool("evidence-1", "inspect_diagnostic_evidence",
                {"ref": "CASE-AAAAAAAA", "path": ["status"], "instruction": marker})]),
            _response("end_turn", [{"text": json.dumps({"recommendations": [], "limitations": [],
                                                          "no_recommendations_reason": "No hay evidencia suficiente."})}]),
        ])
        result, runtime, _ = self.invoke(runtime, orientation="on_demand", event_callback=events.append)
        self.assertEqual(result["status"], "completed_empty", result.get("error"))
        self.assertNotIn(marker, json.dumps([runtime.requests, result, events]))
        self.assertEqual(result["inference_config"]["local_evidence_calls"][0]["status"], "error")

    def test_grounding_error_gets_one_directed_retry_then_archives_checked_result(self):
        report, case = _case("grounded")
        finding_ref, _, _, _ = _case_refs(case)
        pid = _passage_id(SOURCE_ID, "search", "Search excerpt with a public claim.")
        mcp = _MCP(search_result=[{"id": SOURCE_ID, "url": SOURCE_URL, "title": "AWS reference",
                                   "context": "Search excerpt with a public claim."}])
        bad = json.loads(_raw_grounded(case, pid))
        bad["recommendations"][0]["grounding"]["observations"][0]["path"] = ["values", "indicators", 999, "value"]
        good = json.loads(_raw_grounded(case, pid))
        good["recommendations"][0]["recommendation_id"] = "rec_000"
        good = json.dumps(good, ensure_ascii=False)
        runtime = _Runtime([
            _response("tool_use", [_tool("evidence-1", "inspect_diagnostic_evidence",
                                          {"ref": finding_ref, "path": ["status"]})]),
            _response("tool_use", [_tool("search-1", "document_search", {"query": "Amazon S3 public encryption guidance"})]),
            _response("end_turn", [{"text": json.dumps(bad)}]),
            _response("tool_use", [_tool("repair-evidence", "inspect_diagnostic_evidence",
                                          {"ref": finding_ref, "path": ["status"]})]),
            _response("end_turn", [{"text": good}]),
        ])
        result, runtime, _ = self.invoke(runtime, mcp=mcp, report=report, orientation="grounded")
        self.assertEqual(result["status"], "completed", result.get("error"))
        recovery = result["research_trace"]["grounding_recovery"]
        batch = recovery["batches"][0]
        self.assertEqual(batch["initial_validation"]["rejected"]["rec_000"]["errors"][0]["code"],
                         "InvalidRecommendationGrounding")
        self.assertEqual(batch["accepted_ids"], ["rec_000"])
        self.assertEqual(batch["corrections"][0]["validation"]["accepted_ids"], ["rec_000"])
        self.assertEqual(batch["corrections"][0]["local_evidence_queries"], 1)
        self.assertEqual(batch["corrections"][0]["rounds"], 2)
        correction_request = json.dumps(runtime.requests[-2]["messages"], ensure_ascii=False)
        self.assertNotIn("search-1", correction_request)
        self.assertIn("corrections", correction_request)
        self.assertIn("rec_000", correction_request)

    def test_exhausted_repairs_preserve_original_and_record_all_grounding_errors(self):
        report, case = _case("grounded")
        pid = _passage_id(SOURCE_ID, "search", "Public documentation context.")
        good = json.loads(_raw_grounded(case, pid))
        bad = deepcopy(good["recommendations"][0])
        bad["action"] = "Contrastar el alcance del control."
        bad["grounding"]["observations"][0]["evidence_refs"] = []
        bad["grounding"]["technical_claims"][0]["quote"] = {"passage_id": pid, "text": "Cita no publicada."}
        bad["grounding"]["associations"] = [{"relationship_ref": "REL-999"}]
        first = {**good, "recommendations": [good["recommendations"][0], bad]}
        repair = {**good, "recommendations": [{**bad, "recommendation_id": "rec_001"}]}
        runtime = _Runtime([
            _response("tool_use", [_tool("search-1", "document_search", {"query": "Amazon S3 public encryption guidance"})]),
            *[_response("end_turn", [{"text": json.dumps(row)}]) for row in (first, repair, repair)],
        ])
        result, runtime, _ = self.invoke(runtime, report=report)
        self.assertEqual(result["status"], "partial", result.get("error"))
        self.assertEqual([(row["id"], row["action"]) for row in result["items"]],
                         [("rec_000", good["recommendations"][0]["action"])])
        trace = result["research_trace"]["grounding_recovery"]
        batch = trace["batches"][0]
        self.assertEqual([e["field"] for e in batch["excluded"]["rec_001"]["errors"]], [
            "$.recommendations[0].grounding.observations[0].evidence_refs",
            "$.recommendations[0].grounding.technical_claims[0].quote.text",
            "$.recommendations[0].grounding.associations[0]",
        ])
        self.assertEqual(batch["excluded"]["rec_001"]["finding_refs"], bad["finding_refs"])
        self.assertEqual(trace["totals"]["correction_attempts"], 2)
        self.assertEqual(trace["totals"]["correction_rounds"], 2)
        self.assertEqual(len(runtime.requests), 4)
        for request in runtime.requests[2:]:
            self.assertEqual(len(request["messages"]), 1)
            self.assertNotIn(good["recommendations"][0]["action"], request["messages"][0]["content"][0]["text"])
        archived = _recommendation_run({**result, "account_id": "210987654321",
                                        "scan_id": "fixture", "run_id": "rr_grounded_partial"})
        self.assertEqual(archived["research_trace"]["grounding_recovery"]["batches"][0]["excluded"]["rec_001"]["proposal"], bad)

    def test_local_lookup_respects_cancellation_and_round_limit(self):
        report, case = _case("on_demand")
        finding_ref, _, _, _ = _case_refs(case)
        local = lambda tid: _tool(tid, "inspect_diagnostic_evidence", {"ref": finding_ref, "path": ["status"]})
        cancelled = {"value": False}
        runtime = _Runtime([_response("tool_use", [local("evidence-1")]), _response("end_turn", [{"text": "{}"}])])

        def event(event):
            if event["kind"] == "local_evidence":
                cancelled["value"] = True

        result, runtime, _ = self.invoke(runtime, report=report, orientation="on_demand", event_callback=event,
                                         cancel_requested=lambda: cancelled["value"])
        self.assertEqual(result["execution_status"], "cancelled")
        self.assertEqual(len(runtime.requests), 1)

        runtime = _Runtime([_response("tool_use", [local("evidence-1")]),
                            _response("tool_use", [local("evidence-2")]),
                            _response("end_turn", [{"text": "{}"}])])
        result, runtime, _ = self.invoke(runtime, report=report, orientation="on_demand",
            execution_settings=ExecutionSettings(mode="custom", max_rounds=1))
        self.assertEqual(result["error"]["code"], "RecommendationRoundLimit")
        self.assertEqual(len(runtime.requests), 1)
        self.assertEqual(result["rounds"], 1)

    def test_previous_autonomous_and_guides_modes_keep_their_prior_wire_behavior(self):
        for orientation, guidance in (("autonomous", False), ("guides", True)):
            with self.subTest(orientation=orientation):
                report, _ = _case(orientation)
                runtime = _Runtime([_response("end_turn", [{"text": json.dumps({"recommendations": [],
                    "limitations": [], "no_recommendations_reason": "No hay oportunidades."})}])])
                result, runtime, _ = self.invoke(runtime, report=report, orientation=orientation)
                self.assertEqual(result["guidance_enabled"], guidance)
                names = [tool["toolSpec"]["name"] for tool in runtime.requests[0]["toolConfig"]["tools"]]
                self.assertNotIn("inspect_diagnostic_evidence", names)


class GroundedHistoryHtmlTests(TestCase):
    def test_history_html_preserves_multiline_passage_and_escapes_untrusted_text(self):
        passage = "Line one.\n<script>alert('x')</script> & line two.\n"
        run = RecommendationRun(run_id="rr_fixture", scan_id="scan_fixture", account_id="123456789012",
            status="completed_empty", generated_at="2026-12-11T12:00:00Z", orientation="grounded",
            result={"enabled": True, "status": "completed_empty", "model_id": MODEL, "generated_at":"2026-12-11T12:00:00Z",
                    "items": [], "context_breakdown": {"initial_diagnostic_bytes": 123},
                    "inference_config": {"local_evidence_calls": [{"ref":"F-001", "status":"success"}]},
                    "sources": [], "research_trace": {"passages": [{"id":"psg_fixture0000000000000000",
                      "source_id": SOURCE_ID, "text": passage, "origin":"read", "start_index":0, "end_index":len(passage)}],
                      "grounding": []}})
        html = "".join(render_recommendation_history(run, lambda _after: run))
        self.assertIn("Autónomo con fundamentación verificable", html)
        self.assertIn("Line one.\n&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt; &amp; line two.\n", html)
        self.assertNotIn("<script>alert('x')</script>", html)
        self.assertIn("Diagnóstico inicial bajo demanda", html)
        self.assertIn("Consultas de evidencia local", html)
