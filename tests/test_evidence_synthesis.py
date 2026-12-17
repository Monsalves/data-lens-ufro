"""Offline contracts for clean-context synthesis and localized repair."""

import json
from types import SimpleNamespace
from unittest import TestCase

from backend.recommendations.diagnostic_evidence import DiagnosticEvidence, compact_diagnostic
from backend.recommendations.evidence_preflight import STAGE_POLICY
from backend.recommendations.evidence_preparation import prepare_evidence
from backend.recommendations.evidence_synthesis import (
    CORRECTION_SCHEMA, SYNTHESIS_SCHEMA, repair_mechanical, synthesize, validate_synthesis_text,
)
from backend.recommendations.mcp_grounding import Grounding
from test_strands_grounded import _case, _case_refs
from test_mcp_engine import SOURCE_ID, SOURCE_URL


PASSAGE_ID = "psg_fixture0000000000000000"
PASSAGE_TEXT = "The service supports the documented setting when this condition applies."


def _run():
    _report, case = _case()
    finding_ref, _metadata, evidence_ref, fact = _case_refs(case)
    local = DiagnosticEvidence(case.full_diagnostic)
    sources = {SOURCE_ID: {"id": SOURCE_ID, "url": SOURCE_URL, "title": "Public AWS documentation",
                           "excerpt": "A short public excerpt."}}
    passages = {PASSAGE_ID: {"id": PASSAGE_ID, "source_id": SOURCE_ID, "origin": "read",
                             "text": PASSAGE_TEXT}}
    ledger = prepare_evidence(case.full_diagnostic)
    run = SimpleNamespace(
        case=case, sources=sources, passages=passages, grounding=Grounding(local, passages),
        local_evidence=local, evidence_ledger=ledger, diagnostic_index=compact_diagnostic(case.payload),
        config=SimpleNamespace(model_id="fixture-model"), synthesizer_model_id="fixture-model", limits={},
    )
    return run, finding_ref, evidence_ref, fact


def _recommendation(finding_ref, evidence_ref, fact, *, bad_passage=False, recommendation_id=None, action=None):
    row = {
        "action": action or "Revisar la configuración observada según la condición documentada.",
        "finding": "El diagnóstico contiene una observación vinculada.",
        "reason": "La observación y la documentación aportan contexto para la revisión.",
        "expected_benefit": "Mejorar la trazabilidad de la configuración.",
        "priority": "undetermined", "type": "EVIDENCE_CHECK",
        "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "source_ids": [SOURCE_ID],
        "claims": [
            {"claim_id": "observed", "type": "observed", "text": "El estado observado es el registrado.",
             "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "passage_ids": [],
             "observation": {"finding_ref": finding_ref, "ref": finding_ref, "path": ["status"],
                             "value": fact["status"], "status": fact["status"],
                             "evidence_refs": [evidence_ref]}},
            {"claim_id": "documented", "type": "documented", "text": "La documentación describe una condición.",
             "finding_refs": [finding_ref], "evidence_refs": [],
             "passage_ids": ["psg_unknown"] if bad_passage else [PASSAGE_ID]},
        ],
        "conditions": ["Aplicar tras confirmar la modalidad."], "limitations": [],
    }
    if recommendation_id:
        row["recommendation_id"] = recommendation_id
    return row


def _response(rows, *, research_needs=None):
    return json.dumps({"recommendations": rows, "limitations": [], "no_recommendations_reason": "",
                       "research_needs": research_needs or []})


class EvidenceSynthesisTests(TestCase):
    def test_synthesis_uses_one_clean_direct_call_and_hydrates_valid_claims(self):
        run, finding_ref, evidence_ref, fact = _run()
        calls = []
        run.direct = lambda *args, **kwargs: (calls.append((args, kwargs)) or
                                               _response([_recommendation(finding_ref, evidence_ref, fact)]))
        research = {"research_status": "complete", "families": [], "findings": [
            {"finding_ref": finding_ref, "status": "investigated", "source_ids": [SOURCE_ID],
             "passage_ids": [PASSAGE_ID], "gaps": []}], "limitations": []}

        batch = synthesize(run, research)

        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        self.assertEqual(args[0], "evidence_synthesis")
        self.assertEqual(args[2]["passages"][0]["text"], PASSAGE_TEXT)
        self.assertEqual(args[3], SYNTHESIS_SCHEMA)
        self.assertEqual(kwargs["model_id"], "fixture-model")
        # The ceiling is resolved by the stage policy (user value first), not by a per-call literal.
        self.assertNotIn("max_tokens", kwargs)
        self.assertEqual(STAGE_POLICY["evidence_synthesis"]["output"], 24576)
        self.assertEqual(set(batch["accepted"]), {"rec_000"})
        accepted = batch["accepted"]["rec_000"]
        self.assertEqual(accepted["item"]["grounding"]["observations"][0]["value_json"],
                         json.dumps(fact["status"]))
        self.assertEqual(accepted["proposal"]["claims"][0]["observation"]["basis"], "diagnostic_status")
        self.assertEqual(accepted["item"]["practices"][0]["url"], SOURCE_URL)
        self.assertEqual(batch["research_needs"], [])

    def test_one_bad_candidate_is_rejected_without_discarding_valid_candidate(self):
        run, finding_ref, evidence_ref, fact = _run()
        text = _response([_recommendation(finding_ref, evidence_ref, fact),
                          _recommendation(finding_ref, evidence_ref, fact, bad_passage=True)])

        batch = validate_synthesis_text(run, text)

        self.assertEqual(set(batch["accepted"]), {"rec_000"})
        self.assertEqual(set(batch["rejected"]), {"rec_001"})
        self.assertEqual(batch["proposals"]["rec_001"]["recommendation_id"], "rec_001")

    def test_focused_repair_preserves_acceptance_and_uses_only_pending_id(self):
        run, finding_ref, evidence_ref, fact = _run()
        initial = _response([_recommendation(finding_ref, evidence_ref, fact),
                             _recommendation(finding_ref, evidence_ref, fact, bad_passage=True)])
        batch = validate_synthesis_text(run, initial)
        repair_text = _response([_recommendation(finding_ref, evidence_ref, fact,
                                                  recommendation_id="rec_001",
                                                  action="Confirmar la aplicabilidad y registrar el resultado.")])
        calls = []

        def direct(stage, system, payload, schema=None, **kwargs):
            calls.append((stage, payload, schema, kwargs))
            return repair_text

        run.direct = direct
        fixed = repair_mechanical(run, batch, {"research_status": "partial", "families": [],
            "findings": [{"finding_ref": finding_ref, "status": "investigated", "source_ids": [SOURCE_ID],
                          "passage_ids": [PASSAGE_ID], "gaps": []}], "limitations": []})

        self.assertEqual(set(fixed["accepted"]), {"rec_000", "rec_001"})
        self.assertEqual(fixed["rejected"], {})
        self.assertEqual(calls[0][0], "evidence_mechanical_repair")
        self.assertEqual(calls[0][2], CORRECTION_SCHEMA)
        self.assertNotIn("max_tokens", calls[0][3])
        self.assertEqual(STAGE_POLICY["evidence_mechanical_repair"]["output"], 16384)
        self.assertEqual(calls[0][1]["rejected_recommendations"].keys(), {"rec_001"})

    def test_invalid_research_needs_are_discarded_without_losing_recommendations(self):
        run, finding_ref, evidence_ref, fact = _run()
        invalid = _response([_recommendation(finding_ref, evidence_ref, fact)],
                            research_needs=["F-999", "texto libre", 3, finding_ref])

        batch = validate_synthesis_text(run, invalid, finding_scope=[finding_ref])
        self.assertEqual(batch["research_needs"], [finding_ref])
        self.assertEqual(len(batch["accepted"]), 1)
        self.assertTrue(any("3 necesidades" in text for text in batch["limitations"]))


if __name__ == "__main__":
    import unittest
    unittest.main()
