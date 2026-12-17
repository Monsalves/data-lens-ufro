"""Offline contract checks for deterministic evidence preparation."""

from copy import deepcopy
from unittest import TestCase

from backend.recommendations.evidence_preparation import prepare_evidence


class EvidencePreparationTests(TestCase):
    def test_groups_every_finding_and_relation_without_losing_original_rows(self):
        diagnostic = {
            "resources": [
                {"resource_ref": "R-001", "service": "bedrock"},
                {"resource_ref": "R-002", "service": "s3"},
            ],
            "facts": [
                {"finding_ref": "F-001", "measurement_id": "CAL-02-M01", "unit_ref": "U-001",
                 "scope_refs": ["R-001"], "status": "MEASURED", "evidence_refs": ["E-001"],
                 "values": {"indicators": [{"key": "age", "value": 3, "unit": "days"}]}},
                {"finding_ref": "F-002", "measurement_id": "SEG-03-M01", "unit_ref": "U-002",
                 "scope_refs": ["R-001", "R-002"], "status": "NOT_MEASURED",
                 "reason_codes": ["ACCESS_DENIED"], "evidence_refs": []},
                {"finding_ref": "F-003", "measurement_id": "CUM-02-M01", "unit_ref": "U-003",
                 "scope_refs": ["R-002"], "status": "MEASURED", "evidence_refs": []},
            ],
            "architecture": [
                {"relationship_ref": "REL-001", "from_ref": "R-001", "to_ref": "R-002",
                 "relation_type": "uses", "certainty": "observed", "evidence_refs": ["E-002"]},
                {"relationship_ref": "REL-002", "from_ref": "R-003", "to_ref": "R-004",
                 "relation_type": "candidate", "certainty": "candidate", "evidence_refs": []},
            ],
        }
        before = deepcopy(diagnostic)

        prepared = prepare_evidence(diagnostic)

        self.assertEqual(diagnostic, before)
        self.assertEqual(set(prepared["coverage"]), {"F-001", "F-002", "F-003"})
        self.assertEqual(prepared["observations"], diagnostic["facts"])
        self.assertEqual(prepared["relationships"], diagnostic["architecture"])
        families = {row["family"]: row for row in prepared["families"]}
        self.assertIn("F-001", families["ingestion_freshness_indexing"]["finding_refs"])
        self.assertIn("F-002", families["security_access"]["finding_refs"])
        self.assertIn("F-003", families["privacy_residency_protection"]["finding_refs"])
        self.assertIn("REL-001", families["ingestion_freshness_indexing"]["relationship_refs"])
        self.assertIn("REL-001", families["security_access"]["relationship_refs"])
        self.assertIn("REL-002", families["responsibility_metadata"]["relationship_refs"])
        self.assertEqual(prepared["coverage"]["F-001"]["relationship_refs"], ["REL-001"])
        self.assertEqual(prepared["coverage"]["F-002"]["relationship_refs"], ["REL-001"])

    def test_coverage_starts_pending_and_preserves_distinct_observation_semantics(self):
        diagnostic = {"facts": [
            {"finding_ref": "F-001", "measurement_id": "SEG-03-M01", "status": "UNKNOWN",
             "reason_codes": ["ACCESS_DENIED"], "evidence_refs": []},
            {"finding_ref": "F-002", "measurement_id": "SEG-03-M01", "status": "MEASURED",
             "reason_codes": ["ABSENT_CONFIRMED"], "evidence_refs": ["E-001"]},
            {"finding_ref": "F-003", "measurement_id": "SEG-03-M01", "status": "MEASURED",
             "evidence_refs": []},
        ]}
        coverage = prepare_evidence(diagnostic)["coverage"]

        self.assertEqual([coverage[ref]["status"] for ref in coverage],
                         ["pending", "pending", "pending"])
        self.assertEqual(coverage["F-001"]["semantic_state"], "unknown_or_unobserved")
        self.assertEqual(coverage["F-002"]["semantic_state"], "absence_observed")
        self.assertEqual(coverage["F-003"]["semantic_state"], "no_linked_evidence")
