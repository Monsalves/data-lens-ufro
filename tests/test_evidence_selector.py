"""Offline contract tests for conservative document passage selection."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase

from backend.recommendations.evidence_selector import SELECTOR_SCHEMA, select_document_passages
from backend.recommendations.inference import OperationError


SOURCE_ID = "src_1"
FINDING = "F-001"
PASSAGE_1 = "psg_1"
PASSAGE_2 = "psg_2"


def _research(*, family_signals=False, passage_ids=(PASSAGE_1, PASSAGE_2)):
    return {
        "research_status": "complete",
        "families": [{
            "family": "security_access", "finding_refs": [FINDING],
            "questions": ["Does the document answer this finding?"],
            "source_ids": [SOURCE_ID], "passage_ids": list(passage_ids),
            "conditions": ["Only when enabled"] if family_signals else [],
            "exceptions": ["Legacy exception"] if family_signals else [],
            "contradictions": ["Another section differs"] if family_signals else [],
            "gaps": [], "status": "investigated",
        }],
        "findings": [{"finding_ref": FINDING, "status": "investigated", "source_ids": [SOURCE_ID],
                      "passage_ids": list(passage_ids), "gaps": []}],
        "limitations": [],
        "source_records": {SOURCE_ID: {"id": SOURCE_ID, "title": "Public documentation",
                                       "url": "https://docs.aws.amazon.com/example"}},
        "passage_records": {pid: {"id": pid, "source_id": SOURCE_ID} for pid in passage_ids},
    }


def _run(research):
    passage_texts = {PASSAGE_1: "Exact original passage one.", PASSAGE_2: "Exact original passage two."}
    run = SimpleNamespace(
        document_selector_model_id="us.amazon.nova-lite-v1:0",
        sources={SOURCE_ID: {"id": SOURCE_ID, "title": "Public documentation",
                            "url": "https://docs.aws.amazon.com/example"}},
        passages={pid: {"id": pid, "source_id": SOURCE_ID, "text": passage_texts[pid]}
                  for pid in research["passage_records"]},
    )
    return run


def _assessment(*, relevance, conditions=None, exceptions=None, contradictions=None):
    return {
        "finding_ref": FINDING,
        "direct_answer": "answers" if relevance == "relevant" else "does_not_answer",
        "compatibility": "conditional" if conditions else "compatible",
        "sufficiency": "sufficient" if relevance == "relevant" else "insufficient",
        "conditions": conditions or [], "exceptions": exceptions or [],
        "contradictions": contradictions or [], "relevance": relevance,
        "reason": f"Reviewed {FINDING} against the passage.",
    }


def _response(*passages, limitations=None):
    return json.dumps({"passages": list(passages), "limitations": limitations or []})


def _passage(pid, assessment):
    return {"passage_id": pid, "assessments": [assessment]}


class EvidenceSelectorTests(TestCase):
    def test_direct_call_validates_exact_ids_and_excludes_only_explicit_irrelevance(self):
        research = _research()
        original = deepcopy(research)
        run = _run(research)
        calls = []

        def direct(stage, system, payload, schema=None, **kwargs):
            calls.append((stage, system, payload, schema, kwargs))
            self.assertEqual(payload["passages"][0]["passage_id"], PASSAGE_1)
            self.assertEqual(payload["passages"][0]["text"], "Exact original passage one.")
            return _response(
                _passage(PASSAGE_1, _assessment(relevance="relevant", conditions=["If enabled"])),
                _passage(PASSAGE_2, _assessment(relevance="not_relevant")),
                limitations=["One fragment is incomplete."],
            )

        run.direct = direct
        result = select_document_passages(run, research)

        self.assertEqual(len(calls), 1)
        stage, system, _payload, schema, kwargs = calls[0]
        self.assertEqual(stage, "evidence_document_selection")
        self.assertIn("no lo descartes", system)
        self.assertEqual(schema, SELECTOR_SCHEMA)
        # The 8192-token ceiling now comes from the stage policy, not from a per-call literal.
        self.assertEqual(kwargs, {"model_id": run.document_selector_model_id})
        self.assertEqual(result["research_usable"]["findings"][0]["passage_ids"], [PASSAGE_1])
        self.assertEqual(result["research_usable"]["families"][0]["passage_ids"], [PASSAGE_1])
        self.assertEqual(result["selection_record"]["status"], "completed")
        self.assertEqual(result["selection_record"]["excluded_count"], 1)
        self.assertNotIn("Exact original passage one.", json.dumps(result["selection_record"]))
        self.assertEqual(research, original)
        self.assertEqual(run.passages[PASSAGE_1]["text"], "Exact original passage one.")

    def test_family_conditions_exceptions_and_contradictions_protect_passages(self):
        research = _research(family_signals=True)
        run = _run(research)
        run.direct = lambda *_args, **_kwargs: _response(
            _passage(PASSAGE_1, _assessment(relevance="not_relevant")),
            _passage(PASSAGE_2, _assessment(relevance="not_relevant")),
        )

        result = select_document_passages(run, research)

        self.assertEqual(result["research_usable"]["findings"][0]["passage_ids"], [PASSAGE_1, PASSAGE_2])
        self.assertEqual(result["research_usable"]["families"][0]["exceptions"], ["Legacy exception"])
        self.assertEqual(result["research_usable"]["families"][0]["contradictions"], ["Another section differs"])
        self.assertTrue(all(row["retention_reason"] == "conditions_or_contradictions"
                            for row in result["selection_record"]["classifications"]))

    def test_last_candidate_guard_retains_every_candidate_when_all_are_rejected(self):
        research = _research()
        run = _run(research)
        run.direct = lambda *_args, **_kwargs: _response(
            _passage(PASSAGE_1, _assessment(relevance="not_relevant")),
            _passage(PASSAGE_2, _assessment(relevance="not_relevant")),
        )

        result = select_document_passages(run, research)

        self.assertEqual(result["research_usable"]["findings"][0]["passage_ids"], [PASSAGE_1, PASSAGE_2])
        self.assertEqual(result["selection_record"]["warnings"][0]["code"], "all_candidates_rejected")
        self.assertTrue(all(row["retention_reason"] == "last_candidate_guard"
                            for row in result["selection_record"]["classifications"]))

    def test_invalid_response_fails_open_without_classifications(self):
        research = _research()
        original = deepcopy(research)
        run = _run(research)
        run.direct = lambda *_args, **_kwargs: json.dumps({"passages": [], "limitations": []})

        result = select_document_passages(run, research)

        self.assertEqual(result["research_usable"], original)
        self.assertEqual(result["selection_record"]["status"], "unavailable")
        self.assertEqual(result["selection_record"]["excluded_count"], 0)
        self.assertEqual(result["selection_record"]["classifications"], [])

    def test_zero_passages_does_not_call_model(self):
        research = _research(passage_ids=())
        run = _run(research)
        run.direct = lambda *_args, **_kwargs: self.fail("No selection call expected")

        result = select_document_passages(run, research)

        self.assertEqual(result["selection_record"]["status"], "no_passages")
        self.assertEqual(result["research_usable"], research)

    def test_privacy_and_global_budget_errors_remain_terminal(self):
        for code in ("SensitiveDataLeakBlocked", "RecommendationCancelled", "RecommendationTokenLimit"):
            with self.subTest(code=code):
                research = _research()
                run = _run(research)

                def fail(*_args, **_kwargs):
                    raise OperationError(code, "safe")

                run.direct = fail
                with self.assertRaises(OperationError):
                    select_document_passages(run, research)


if __name__ == "__main__":
    import unittest
    unittest.main()
