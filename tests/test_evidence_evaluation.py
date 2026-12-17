"""Offline tests for verifier-evaluation dataset, scoring and mocked execution."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.evidence_first.evaluate_verifiers import (
    DEFAULT_DATASET, _case_objects, _read_jsonl, execute_real, load_frozen_case,
    score_results, validate_dataset,
)


MODEL = "us.amazon.nova-lite-v1:0"


def _verdict(row, case, *, actual="SUPPORTED", coherence="COHERENT", applicability="SUPPORTED"):
    proposal, _payload, _run = _case_objects(row, case)
    claim = proposal["claims"][0]
    refs = {"finding_refs": claim["finding_refs"], "evidence_refs": claim["evidence_refs"],
            "passage_ids": claim["passage_ids"]}
    return {
        "recommendation_id": row["id"],
        "claims": [{"claim_id": claim["claim_id"], "verdict": actual,
                    "reason": "Comparé con las referencias asignadas.",
                    **refs}],
        "coherence": coherence, "coherence_reason": "La decisión conserva consistencia.",
        "coherence_refs": refs, "applicability": applicability,
        "applicability_reason": "La base pertenece al alcance del hallazgo.",
        "applicability_refs": refs,
    }


class EvidenceEvaluationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case, cls.fixture = load_frozen_case()
        raw, cls.dataset_sha = _read_jsonl(DEFAULT_DATASET)
        cls.dataset = validate_dataset(raw, cls.case)

    def test_default_dataset_is_bound_to_frozen_canonical_v2_findings(self):
        self.assertEqual(self.fixture["name"], "V2-INT-01")
        self.assertEqual(len(self.dataset), 40)
        self.assertTrue(all(row["finding_ref"] in self.case.reference_map.finding_by_ref
                            for row in self.dataset))
        self.assertEqual({row["expected"] for row in self.dataset},
                         {"SUPPORTED", "CONTRADICTED", "INSUFFICIENT", "UNCERTAIN"})

    def test_scores_exact_verdicts_and_distinguishes_real_from_mock_and_uncertainty(self):
        supported = next(row for row in self.dataset if row["expected"] == "SUPPORTED")
        severe_not_supported = next(row for row in self.dataset
                                    if row["severity"] == "grave" and row["expected"] == "CONTRADICTED")
        regular_supported = next(row for row in self.dataset
                                 if row["severity"] == "regular" and row["expected"] == "SUPPORTED")
        results = [
            {"id": supported["id"], "model_id": MODEL, "origin": "mock", "status": "completed",
             "configuration": {"profile": "test", "region": "us-east-1", "max_tokens": 700},
             "response": _verdict(supported, self.case), "invocations": 1,
             "input_tokens": 120, "output_tokens": 80, "latency_ms": 15, "cost_usd": 0.001},
            {"id": severe_not_supported["id"], "model_id": MODEL, "origin": "real", "status": "completed",
             "configuration": {"profile": "qa", "region": "us-east-1", "max_tokens": 900},
             "response": _verdict(severe_not_supported, self.case, actual="INSUFFICIENT"),
             "invocations": 1, "input_tokens": 150, "output_tokens": 90, "latency_ms": 20, "cost_usd": 0.002},
            {"id": severe_not_supported["id"], "model_id": MODEL, "origin": "real", "status": "completed",
             "configuration": {"profile": "qa", "region": "us-east-1", "max_tokens": 901},
             "response": _verdict(severe_not_supported, self.case, actual="UNCERTAIN"),
             "invocations": 1, "input_tokens": 150, "output_tokens": 90, "latency_ms": 21, "cost_usd": 0.002},
            {"id": regular_supported["id"], "model_id": MODEL, "origin": "real", "status": "completed",
             "configuration": {"profile": "qa", "region": "us-east-1", "max_tokens": 900},
             "response": _verdict(regular_supported, self.case, actual="INSUFFICIENT"),
             "invocations": 1},
        ]

        score = score_results(self.dataset, results, self.case)

        mock = next(row for row in score["summary"] if row["origin"] == "mock")
        real = [row for row in score["summary"] if row["origin"] == "real"]
        self.assertEqual(mock["correct_supported_accepted"], 1)
        self.assertEqual(mock["severe_expected_supported_accepted"], 0)
        self.assertEqual(mock["invocations"], 1)
        self.assertEqual(sum(row["severe_unsupported_detected"] for row in real), 1)
        self.assertEqual(sum(row["severe_uncertain"] for row in real), 1)
        self.assertEqual(sum(row["severe_false_accepts"] for row in real), 0)
        self.assertEqual(sum(row["rejections_of_expected_supported"] for row in real), 1)
        self.assertEqual(sum(row["execution_failures"] for row in real), 0)

    def test_execution_failures_and_malformed_verdicts_are_not_counted_as_predictions(self):
        row = next(item for item in self.dataset if item["expected"] == "SUPPORTED")
        results = [
            {"id": row["id"], "model_id": MODEL, "origin": "real", "status": "execution_failure",
             "error_code": "BedrockThrottled", "invocations": 1},
            {"id": row["id"] + "-invalid", "model_id": MODEL, "origin": "mock", "status": "completed",
             "response": {"claim_verdict": "SUPPORTED"}, "invocations": 1},
        ]
        # The invalid row ID is not in the dataset; retain the same case and use a distinct configuration.
        results[1]["id"] = row["id"]
        results[1]["configuration"] = {"test_case": "malformed"}
        score = score_results(self.dataset, results, self.case)

        statuses = {item["score_status"] for item in score["cases"]}
        self.assertEqual(statuses, {"execution_failure", "validation_failure"})
        self.assertTrue(all(group["validated"] == 0 for group in score["summary"]))
        real = next(group for group in score["summary"] if group["origin"] == "real")
        mock = next(group for group in score["summary"] if group["origin"] == "mock")
        self.assertEqual(real["execution_failures"], 1)
        self.assertEqual(mock["validation_failures"], 1)

    def test_evidence_paths_resolve_nearby_canonical_refs_and_public_passages_only(self):
        row = next(item for item in self.dataset if item["evidence_paths"])
        proposal, payload, run = _case_objects(row, self.case)
        self.assertTrue(proposal["evidence_refs"])
        self.assertEqual(payload["recommendation"]["claims"][0]["finding_refs"], [row["finding_ref"]])
        self.assertEqual(run.evidence_ledger["observations"][0]["finding_ref"], row["finding_ref"])

    def test_execute_path_uses_mocked_converse_and_marks_result_as_mock(self):
        row = next(item for item in self.dataset if item["claim_type"] == "observed" and item["evidence_paths"])
        proposal, _payload, _run = _case_objects(row, self.case)
        captured = {}
        verdict = _verdict(row, self.case)

        class Client:
            def converse(self, **kwargs):
                captured["request"] = kwargs
                return {"stopReason": "end_turn", "usage": {"inputTokens": 80, "outputTokens": 35},
                        "output": {"message": {"role": "assistant", "content": [
                            {"text": json.dumps(verdict)}]}}}

            def close(self):
                captured["closed"] = True

        class Session:
            def __init__(self, **kwargs):
                captured["session"] = kwargs

            def client(self, *args, **kwargs):
                captured["client"] = (args, kwargs)
                return Client()

        results = execute_real([row], self.case, profile="offline-test", region="us-east-1",
                               models=[(MODEL, 777)], session_factory=Session)

        result = results[0]
        request = captured["request"]
        self.assertEqual(result["origin"], "mock")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["configuration"]["max_tokens"], 777)
        self.assertEqual(request["modelId"], MODEL)
        self.assertEqual(request["inferenceConfig"]["maxTokens"], 777)
        self.assertNotIn("outputConfig", request)  # Nova Lite is not in the configured structured-output set.
        self.assertEqual(captured["session"], {"profile_name": "offline-test", "region_name": "us-east-1"})
        self.assertTrue(captured["closed"])
        scored = score_results(self.dataset, results, self.case)
        self.assertEqual(scored["cases"][0]["score_status"], "scored")


if __name__ == "__main__":
    import unittest
    unittest.main()
