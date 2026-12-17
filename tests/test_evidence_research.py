"""Offline prompt and research reference-validation checks."""

import json
from types import SimpleNamespace
from unittest import TestCase

from backend.recommendations.evidence_research import (
    EvidenceKnowledge, RESEARCH_PROMPT, RESEARCH_SCHEMA, research_prompt, validate_research,
)
from backend.recommendations.mcp_output import OutputValidationError


class EvidenceResearchTests(TestCase):
    def setUp(self):
        self.ledger = {
            "families": [
                {"family": "security_access", "finding_refs": ["F-001", "F-002"],
                 "relationship_refs": ["REL-001"], "resource_refs": ["R-001", "R-002"]},
                {"family": "privacy_residency_protection", "finding_refs": ["F-003"],
                 "relationship_refs": [], "resource_refs": ["R-003"]},
            ],
            "coverage": {
                "F-001": {"status": "pending", "semantic_state": "unknown_or_unobserved",
                          "family_refs": ["security_access"], "relationship_refs": ["REL-001"],
                          "evidence_refs": ["E-001"],
                          "observation": {"finding_ref": "F-001", "scope_refs": ["R-001"]}},
                "F-002": {"status": "pending", "semantic_state": "observed_or_measured",
                          "family_refs": ["security_access"], "relationship_refs": ["REL-001"],
                          "evidence_refs": ["E-002"],
                          "observation": {"finding_ref": "F-002", "scope_refs": ["R-002"]}},
                "F-003": {"status": "pending", "semantic_state": "unknown_or_unobserved",
                          "family_refs": ["privacy_residency_protection"], "relationship_refs": [],
                          "evidence_refs": ["E-003"],
                          "observation": {"finding_ref": "F-003", "scope_refs": ["R-003"]}},
            },
            "investigations": [],
        }
        self.index = {
            "facts": [{"finding_ref": ref, "measurement_id": "M", "scope_refs": [resource],
                       "evidence_refs": [evidence]}
                      for ref, resource, evidence in (("F-001", "R-001", "E-001"),
                                                      ("F-002", "R-002", "E-002"),
                                                      ("F-003", "R-003", "E-003"))],
            "resources": [{"resource_ref": f"R-00{i}"} for i in range(1, 4)],
            "evidence": [{"evidence_ref": f"E-00{i}"} for i in range(1, 4)],
            "architecture": [{"relationship_ref": "REL-001", "from_ref": "R-001",
                              "to_ref": "R-002", "evidence_refs": ["E-001"]}],
            "measurement_results": [{"measurement_id": "M"}],
        }
        self.report = {}
        self.run = SimpleNamespace(
            evidence_ledger=self.ledger,
            case=SimpleNamespace(original_report=self.report, reference_map=SimpleNamespace(
                finding_by_ref={"F-001": {}, "F-002": {}, "F-003": {}}, evidence_by_ref={})),
            grounding=None,
            sources={"src_1": {"id": "src_1", "url": "https://docs.aws.amazon.com/s3/a.html",
                               "title": "S3", "excerpt": "short"}},
            passages={"psg_1": {"id": "psg_1", "source_id": "src_1", "origin": "read",
                                "text": "Exact original passage."}},
        )

    def test_research_context_is_compact_and_focus_scoped(self):
        context = research_prompt(self.index, self.ledger, focus=["F-001"])

        self.assertEqual([row["finding_ref"] for row in context["diagnostic_index"]["facts"]], ["F-001"])
        self.assertEqual([row["resource_ref"] for row in context["diagnostic_index"]["resources"]],
                         ["R-001", "R-002"])
        self.assertEqual([row["evidence_ref"] for row in context["diagnostic_index"]["evidence"]], ["E-001"])
        self.assertEqual([row["relationship_ref"] for row in context["diagnostic_index"]["architecture"]],
                         ["REL-001"])
        self.assertEqual(context["coverage"], {"F-001": {"status": "pending",
                         "semantic_state": "unknown_or_unobserved", "family_refs": ["security_access"]}})
        self.assertNotIn("observation", json.dumps(context))
        self.assertNotIn("Exact original passage.", json.dumps(context))
        self.assertEqual(context["available_source_ids"], [])
        self.assertIn("no_improvement_identified", RESEARCH_PROMPT)
        self.assertEqual(RESEARCH_SCHEMA["properties"]["research_status"]["enum"], ["complete", "partial"])

    def test_validates_source_and_exact_passage_ids_and_preserves_original_in_shared_store(self):
        output = {
            "research_status": "partial",
            "families": [{
                "family": "security_access", "finding_refs": ["F-001"], "questions": ["Does this apply?"],
                "source_ids": ["src_1"], "passage_ids": ["psg_1"], "conditions": ["If enabled"],
                "exceptions": [], "contradictions": [], "gaps": [], "status": "investigated",
            }],
            "findings": [{
                "finding_ref": "F-001", "status": "investigated", "source_ids": ["src_1"],
                "passage_ids": ["psg_1"], "gaps": [],
            }],
            "limitations": [],
        }

        checked = validate_research(self.run, json.dumps(output), focus=["F-001"])

        self.assertEqual(checked["findings"][0]["status"], "investigated")
        self.assertEqual([row["finding_ref"] for row in checked["findings"]], ["F-001"])
        self.assertEqual(checked["source_records"]["src_1"]["url"], self.run.sources["src_1"]["url"])
        self.assertNotIn("text", checked["passage_records"]["psg_1"])
        self.assertEqual(self.run.passages["psg_1"]["text"], "Exact original passage.")

    def test_rejects_unknown_references_and_unbacked_investigated_findings(self):
        output = {"research_status": "complete", "families": [], "findings": [{
            "finding_ref": "F-001", "status": "investigated", "source_ids": [],
            "passage_ids": [], "gaps": [],
        }], "limitations": []}
        with self.assertRaises(OutputValidationError) as error:
            validate_research(self.run, json.dumps(output), focus=["F-001"])
        self.assertEqual(error.exception.field, "$.findings[0]")

        output["findings"][0].update(source_ids=["src_unknown"], status="documentary_evidence_insufficient")
        with self.assertRaises(OutputValidationError) as error:
            validate_research(self.run, json.dumps(output), focus=["F-001"])
        self.assertEqual(error.exception.field, "$.findings[0].source_ids")

    def test_knowledge_page_and_search_caps_are_fixed(self):
        self.assertEqual(EvidenceKnowledge.DEFAULT_PAGE_CHARS, 6000)
        self.assertEqual(EvidenceKnowledge.MAX_PAGE_CHARS, 10000)
        self.assertEqual(EvidenceKnowledge.MAX_SEARCH_RESULTS, 10)

    def test_complete_is_downgraded_when_findings_are_missing(self):
        output = {
            "research_status": "complete", "families": [],
            "findings": [{"finding_ref": "F-001", "status": "documentary_evidence_insufficient",
                          "source_ids": [], "passage_ids": [], "gaps": ["No section found."]}],
            "limitations": [],
        }
        checked = validate_research(self.run, json.dumps(output))
        self.assertEqual(checked["research_status"], "partial")
        self.assertEqual({row["finding_ref"]: row["status"] for row in checked["findings"]},
                         {"F-001": "documentary_evidence_insufficient",
                          "F-002": "pending", "F-003": "pending"})

    def test_passage_citation_requires_its_source_id(self):
        output = {
            "research_status": "partial", "families": [],
            "findings": [{"finding_ref": "F-001", "status": "investigated", "source_ids": [],
                          "passage_ids": ["psg_1"], "gaps": []}],
            "limitations": [],
        }
        with self.assertRaises(OutputValidationError) as error:
            validate_research(self.run, json.dumps(output), focus=["F-001"])
        self.assertEqual(error.exception.field, "$.findings[0].source_ids")

    def test_document_memo_reuses_sanitized_results_across_finding_attribution(self):
        memo_run = SimpleNamespace(
            evidence_document_memo={}, research={"memo_reuses": []}, sources={"src_1": {}},
            passages={"psg_1": {}}, attempts=[], stage="evidence_research", queries=0,
            research_query_start=0, research_query_limit=1,
        )
        knowledge = EvidenceKnowledge.__new__(EvidenceKnowledge)
        knowledge.run = memo_run
        knowledge.call = {"name": "document_search", "input": {
            "finding_ref": "F-001", "measurement_id": "M-1",
        }}
        params = {"search_phrase": "Amazon S3 encryption", "limit": 10}
        self.assertIsNone(knowledge.reuse(params))
        normalized = {"results": [{"id": "src_1", "passage_id": "psg_1"}],
                      "returned_source_ids": ["src_1"], "returned_passage_ids": ["psg_1"]}
        knowledge.remember(params, normalized)
        knowledge.call["input"] = {"finding_ref": "F-099", "measurement_id": "M-9"}

        reused = knowledge.reuse(params)

        self.assertTrue(reused["reused"])
        self.assertEqual(reused["results"], normalized["results"])
        self.assertEqual(memo_run.research["memo_reuses"][0]["finding_ref"], "F-099")
        self.assertEqual(memo_run.research["memo_reuses"][0]["source_ids"], ["src_1"])
        self.assertEqual(memo_run.research["memo_reuses"][0]["passage_ids"], ["psg_1"])

    def test_document_query_budget_is_enforced_only_for_cache_misses(self):
        memo_run = SimpleNamespace(
            evidence_document_memo={}, research={"memo_reuses": []}, sources={}, passages={},
            attempts=[], stage="evidence_research", queries=0, research_query_start=0,
            research_query_limit=1, limit=lambda *args: None,
        )
        knowledge = EvidenceKnowledge.__new__(EvidenceKnowledge)
        knowledge.run = memo_run
        knowledge.call = {"name": "document_search", "input": {"finding_ref": "F-001"}}
        params = {"search_phrase": "S3 encryption", "limit": 10}
        knowledge.remember(params, {"results": []})
        knowledge.reuse(params)
        knowledge.check_query_budget()
        memo_run.queries = 1
        knowledge.call["input"] = {"finding_ref": "F-002"}
        knowledge.reuse({"search_phrase": "new question", "limit": 10})
        with self.assertRaises(Exception) as error:
            knowledge.check_query_budget()
        self.assertEqual(getattr(error.exception, "code", None), "MCPQueryLimit")
