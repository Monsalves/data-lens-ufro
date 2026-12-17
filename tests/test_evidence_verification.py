"""Offline tests for Evidence-First claim verification and localized semantic repair."""

import json
from copy import deepcopy
from unittest import TestCase

from backend.recommendations.evidence_synthesis import validate_synthesis_text
from backend.recommendations.evidence_verification import (
    VERDICT_SCHEMA, validate_verdict, verification_payload, verify_recommendations,
)
from test_evidence_synthesis import PASSAGE_ID, PASSAGE_TEXT, SOURCE_ID, _recommendation, _response, _run


def _candidate_batch(run, finding_ref, evidence_ref, fact):
    return validate_synthesis_text(run, _response([_recommendation(finding_ref, evidence_ref, fact)]))


def _review(candidate, *, observed="SUPPORTED", documented="SUPPORTED", coherence="COHERENT",
            applicability="SUPPORTED", omit_claim=None):
    proposal = candidate["proposal"]
    claims = []
    for claim in proposal["claims"]:
        if claim["claim_id"] == omit_claim:
            continue
        claims.append({
            "claim_id": claim["claim_id"],
            "verdict": observed if claim["type"] == "observed" else documented,
            "reason": "El registro observado y el pasaje original sustentan el claim.",
            "finding_refs": claim["finding_refs"], "evidence_refs": claim["evidence_refs"],
            "passage_ids": claim["passage_ids"],
        })
    refs = {"finding_refs": proposal["finding_refs"], "evidence_refs": proposal["evidence_refs"],
            "passage_ids": [PASSAGE_ID]}
    return {
        "recommendation_id": proposal["recommendation_id"], "claims": claims,
        "coherence": coherence, "coherence_reason": "La propuesta conserva una secuencia consistente.",
        "coherence_refs": refs,
        "applicability": applicability, "applicability_reason": "La documentación coincide con el alcance.",
        "applicability_refs": refs,
    }


class EvidenceVerificationTests(TestCase):
    def setUp(self):
        self.run, self.finding_ref, self.evidence_ref, self.fact = _run()
        self.run.verifier_model_id = "us.amazon.nova-lite-v1:0"
        self.run.synthesizer_model_id = "us.anthropic.claude-sonnet-5-5"
        self.batch = _candidate_batch(self.run, self.finding_ref, self.evidence_ref, self.fact)
        self.rec_id, self.candidate = next(iter(self.batch["accepted"].items()))
        self.research = {"research_status": "complete", "families": [{
            "family": "test_family", "finding_refs": [self.finding_ref], "questions": ["¿Aplica?"],
            "source_ids": [SOURCE_ID], "passage_ids": [PASSAGE_ID], "conditions": [], "exceptions": [],
            "contradictions": [], "gaps": [], "status": "investigated"}], "findings": [], "limitations": []}

    def test_payload_is_single_recommendation_and_keeps_exact_original_passage(self):
        payload = verification_payload(self.run, self.batch, self.rec_id, research=self.research)

        self.assertEqual(payload["recommendation_id"], self.rec_id)
        self.assertEqual(payload["recommendation"]["recommendation_id"], self.rec_id)
        self.assertEqual(len(payload["recommendation"]["claims"]), 2)
        self.assertEqual(payload["document_passages"][0]["text"], PASSAGE_TEXT)
        self.assertEqual(payload["research_families"][0]["questions"], ["¿Aplica?"])

    def test_acceptance_requires_complete_supported_claims_and_global_checks(self):
        checked = validate_verdict(_review(self.candidate), self.candidate["proposal"], self.run.case,
                                   self.run.passages, recommendation_id=self.rec_id)
        self.assertEqual(checked["recommendation_id"], self.rec_id)
        self.assertEqual({row["verdict"] for row in checked["claims"]}, {"SUPPORTED"})
        self.assertEqual(set(VERDICT_SCHEMA["required"]), set(checked))
        with self.assertRaises(Exception):
            validate_verdict(_review(self.candidate, omit_claim="rec_000:documented"),
                             self.candidate["proposal"], self.run.case, self.run.passages,
                             recommendation_id=self.rec_id)

    def test_supported_verifier_result_accepts_and_checkpoints_candidate(self):
        calls, checkpoints = [], []
        self.run.direct = lambda stage, system, payload, schema=None, **kwargs: (
            calls.append((stage, payload, schema, kwargs)) or json.dumps(_review(self.candidate)))
        self.run.verification_progress = lambda *args: checkpoints.append(deepcopy(args))

        result = verify_recommendations(self.run, self.batch, self.research)

        self.assertEqual(set(result["accepted"]), {self.rec_id})
        self.assertEqual(result["rejected"], {})
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "evidence_verification")
        self.assertEqual(calls[0][2], VERDICT_SCHEMA)
        self.assertEqual(calls[0][3]["model_id"], self.run.verifier_model_id)
        self.assertEqual(calls[0][1]["document_passages"][0]["text"], PASSAGE_TEXT)
        self.assertTrue(checkpoints)

    def test_uncertain_result_is_recorded_without_regeneration(self):
        uncertain = _review(self.candidate, documented="UNCERTAIN")
        calls = []
        self.run.direct = lambda stage, system, payload, schema=None, **kwargs: (
            calls.append(stage) or json.dumps(uncertain))

        result = verify_recommendations(self.run, self.batch, self.research)

        self.assertEqual(result["accepted"], {})
        self.assertEqual(result["rejected"][self.rec_id]["status"], "uncertain")
        self.assertEqual(calls, ["evidence_verification"])
        self.assertEqual(result["corrections"], {})

    def test_contradicted_claim_gets_one_correction_and_reverification(self):
        first = _review(self.candidate, documented="CONTRADICTED")
        corrected_raw = _recommendation(self.finding_ref, self.evidence_ref, self.fact,
            recommendation_id=self.rec_id, action="Confirmar primero la condición documentada.")
        corrected_text = _response([corrected_raw])
        calls = []

        def direct(stage, system, payload, schema=None, **kwargs):
            calls.append((stage, payload, kwargs))
            if stage == "evidence_verification":
                return json.dumps(first)
            if stage == "evidence_semantic_repair":
                return corrected_text
            return json.dumps(_review(self.candidate))

        self.run.direct = direct
        result = verify_recommendations(self.run, self.batch, self.research)

        self.assertEqual(set(result["accepted"]), {self.rec_id})
        self.assertEqual(result["corrections"][self.rec_id]["status"], "accepted_after_reverification")
        self.assertEqual([row[0] for row in calls], [
            "evidence_verification", "evidence_semantic_repair", "evidence_reverification"])
        self.assertEqual(result["reviews"][self.rec_id]["initial"]["claims"][1]["verdict"], "CONTRADICTED")

    def test_invalid_verifier_contract_gets_only_one_format_retry(self):
        malformed = _review(self.candidate, omit_claim="rec_000:documented")
        valid = _review(self.candidate)
        calls = []
        self.run.direct = lambda stage, system, payload, schema=None, **kwargs: (
            calls.append((stage, payload)) or json.dumps(malformed if len(calls) == 1 else valid))

        result = verify_recommendations(self.run, self.batch, self.research)

        self.assertEqual(set(result["accepted"]), {self.rec_id})
        self.assertEqual([stage for stage, _ in calls], ["evidence_verification"] * 2)
        self.assertIn("contract_feedback", calls[1][1])


if __name__ == "__main__":
    import unittest
    unittest.main()
