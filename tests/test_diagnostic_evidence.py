"""Focused offline checks for bounded local diagnostic access."""

from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase

from backend.recommendations.diagnostic_evidence import (
    EVIDENCE_TOOL_NAME, PAGE_BYTES, DiagnosticEvidence, compact_diagnostic,
)
from backend.recommendations.mcp_context import payload_text
from backend.recommendations.mcp_e6_adapter import prepare_e6_input
from test_f32_evidence_survival import _build_full_18_measurement_report


class DiagnosticEvidenceTests(TestCase):
    def setUp(self):
        self.diagnostic = {
            "case_ref": "CASE-0123456789AB",
            "diagnostic_origin": "synthetic_scenario",
            "scope": {"resource_refs": ["R-001"]},
            "facts": [{"finding_ref": "F-001", "status": "NOT_MEASURED", "values": {
                "facts": {"zero": 0, "false": False, "none": None}, "indicators": []}}],
            "evidence": [{"evidence_ref": "E-001", "status": "UNKNOWN"}],
            "resources": [{"resource_ref": "R-001", "state": False}],
            "architecture": [{"relationship_ref": "REL-001", "coverage": 0}],
        }
        self.evidence = DiagnosticEvidence(self.diagnostic)

    def test_native_tool_and_reference_shortcuts_preserve_falsy_values(self):
        self.assertEqual(self.evidence.tool.tool_name, EVIDENCE_TOOL_NAME)
        self.assertEqual(self.evidence.resolve("CASE-0123456789AB", ["scope", "resource_refs", 0]), "R-001")
        self.assertIs(self.evidence.resolve("F-001", ["values", "facts", "false"]), False)
        self.assertEqual(self.evidence.resolve("F-001", ["values", "facts", "zero"]), 0)
        self.assertIsNone(self.evidence.resolve("F-001", ["values", "facts", "none"]))
        self.assertIs(self.evidence.resolve("R-001", ["state"]), False)
        self.assertEqual(self.evidence.resolve("REL-001", ["coverage"]), 0)
        self.assertEqual(self.evidence.resolve("E-001", ["status"]), "UNKNOWN")

    def test_arguments_are_allowlisted_and_invalid_calls_return_fixed_error(self):
        self.assertEqual(self.evidence.safe_arguments({"ref": "F-001", "path": ["status"]}),
                         {"ref": "F-001", "path": ["status"], "offset": 0})
        for args in (
            {}, {"ref": "F-001", "unexpected": "secret"}, {"ref": "F-001", "offset": True},
            {"ref": "F-001", "path": ["missing"]}, {"ref": "F-001", "path": [False]},
            {"ref": "F-001", "offset": 2**100}, {"ref": "NOPE"},
        ):
            with self.subTest(args=args):
                self.assertIsNone(self.evidence.safe_arguments(args))
        result = self.evidence.tool()
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["content"][0]["json"], {"error": "Solicitud inválida o evidencia no disponible."})

    def test_large_values_page_complete_json_and_bound_full_tool_result(self):
        diagnostic = {"case_ref": "CASE-0123456789AB", "facts": [{
            "finding_ref": "F-001", "large": ['"\nñ' * 1500, False, 0, None],
        }]}
        evidence = DiagnosticEvidence(diagnostic)
        expected = json.dumps(evidence.resolve("F-001", ["large"]), ensure_ascii=False,
                              separators=(",", ":"), allow_nan=False)
        chunks, offset = [], 0
        while True:
            result = evidence.tool(ref="F-001", path=["large"], offset=offset)
            self.assertEqual(result["status"], "success")
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False).encode()), PAGE_BYTES)
            content = result["content"][0]["json"]
            self.assertIn("serialized", content)
            chunks.append(content["serialized"])
            next_offset = content["next_offset"]
            if next_offset is None:
                break
            self.assertGreater(next_offset, offset)
            offset = next_offset
        self.assertEqual("".join(chunks), expected)
        with self.assertRaises((KeyError, ValueError)):
            evidence.resolve("CASE-0123456789AB", ["facts", True])

    def test_compact_projection_keeps_decision_fields_and_moves_detail_to_lookup(self):
        payload = {
            "case_ref": "CASE-0123456789AB", "diagnostic_origin": "synthetic_scenario",
            "scope": {"resource_refs": ["R-001"]}, "architecture": [{"relationship_ref": "REL-001"}],
            "measurement_definitions": {"M-1": "Definition"}, "limitations": ["limited"],
            "evidence": [{"evidence_ref": "E-001", "service": "s3", "operation": "List", "status": "UNKNOWN"}],
            "facts": [{"finding_ref": "F-001", "measurement_id": "M-1", "status": "UNKNOWN",
                       "omission_reason": "not_measured", "coverage": {"observed": 0},
                       "evidence_refs": ["E-001"], "values": {"facts": {"large": "details"},
                           "indicators": [{"key": "ratio", "status": "MEASURED", "value": 0,
                                           "numerator": 0, "denominator": 0, "coverage": False}]}}],
        }
        compact = compact_diagnostic(payload)
        self.assertEqual(compact["architecture"], payload["architecture"])
        self.assertEqual(compact["measurement_definitions"], payload["measurement_definitions"])
        self.assertEqual(compact["facts"][0]["omission_reason"], "not_measured")
        self.assertEqual(compact["facts"][0]["indicators"][0]["coverage"], False)
        self.assertEqual(compact["facts"][0]["indicators"][0]["value"], 0)
        self.assertEqual(compact["evidence"][0]["status"], "UNKNOWN")
        self.assertNotIn("values", compact["facts"][0])

    def test_full_sanitized_diagnostic_only_attached_for_on_demand_modes(self):
        report = _build_full_18_measurement_report()
        original = deepcopy(report)
        default_case = prepare_e6_input(report)
        on_demand = prepare_e6_input(report, orientation="on_demand")
        self.assertIsNone(default_case.full_diagnostic)
        self.assertIsNotNone(on_demand.full_diagnostic)
        self.assertEqual(report, original)
        self.assertEqual(len(on_demand.full_diagnostic["measurement_results"]), len(report["measurements"]))
        self.assertEqual(on_demand.full_diagnostic["diagnostic_origin"], "unverified")
        self.assertGreaterEqual(len(on_demand.full_diagnostic["evidence"]), len(on_demand.payload["evidence"]))

    def test_new_fixture_compact_context_is_measured_without_printing_values(self):
        path = Path(__file__).parent / "scenarios" / "v2_int_01" / "e6-report.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        original = deepcopy(report)
        case = prepare_e6_input(report, orientation="on_demand")
        compact = compact_diagnostic(case.payload)
        size_bytes = len(payload_text(compact).encode())
        compact_facts = {fact["finding_ref"]: fact for fact in compact["facts"]}
        full_facts = {fact["finding_ref"]: fact for fact in case.full_diagnostic["facts"]}
        compact_evidence = {row["evidence_ref"]: row for row in compact["evidence"]}
        full_evidence = {row["evidence_ref"]: row for row in case.full_diagnostic["evidence"]}
        self.assertLess(size_bytes, len(payload_text(case.full_diagnostic).encode()))
        self.assertEqual(report, original)
        self.assertEqual(compact["scope"], case.payload["scope"])
        self.assertEqual(compact["architecture"], case.payload["architecture"])
        self.assertEqual(compact["resources"], case.payload["resources"])
        self.assertEqual(compact["measurement_definitions"], case.measurement_definitions)
        self.assertEqual(len(compact["measurement_results"]), len(case.full_diagnostic["measurement_results"]))
        for finding_ref, full in full_facts.items():
            brief = compact_facts[finding_ref]
            for field in ("measurement_id", "unit_ref", "scope_refs", "status", "reason_codes", "evidence_refs"):
                if field in full and (field not in ("reason_codes", "evidence_refs") or full[field]):
                    self.assertEqual(brief[field], full[field])
        for evidence_ref, full in full_evidence.items():
            if evidence_ref not in compact_evidence:
                continue
            brief = compact_evidence[evidence_ref]
            for field in ("service", "operation", "region", "outcome", "status", "error_code", "omission_reason", "scope_refs"):
                if field in full:
                    self.assertEqual(brief[field], full[field])
        self.assertGreater(size_bytes, 0)
        self.assertEqual(compact["case_ref"], case.payload["case_ref"])
