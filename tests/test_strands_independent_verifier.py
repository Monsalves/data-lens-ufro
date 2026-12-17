"""Offline contract tests for the independent Strands verifier orientation."""

import json
from unittest import TestCase

from backend.recommendations.inference import DiagnosticProvenance, InferenceConfig
from backend.recommendations.mcp_e6_adapter import run_mcp_recommendations
from backend.storage.integration_storage import _recommendation_run
from test_mcp_engine import MODEL, SOURCE_ID, _MCP, _Runtime, _Session, _response, _tool
from test_strands_grounded import _case, _case_refs, _passage_id, _raw_grounded


def _json(value):
    return json.dumps(value, ensure_ascii=False)


_DEFAULT_PASSAGE = _passage_id(SOURCE_ID, "search", "Public documentation context.")


def _recommendation(case, *, passage_id=_DEFAULT_PASSAGE, recommendation_id=None):
    row = json.loads(_raw_grounded(case, passage_id))["recommendations"][0]
    if recommendation_id is not None:
        row["recommendation_id"] = recommendation_id
    return row


def _draft(case, *, recommendation_id=None, count=1):
    rows = [_recommendation(case, recommendation_id=recommendation_id) for _ in range(count)]
    actions = ["Revisar el control observado.", "Contrastar la configuración con el alcance.", "Evaluar la cobertura de evidencia."]
    if recommendation_id:
        rows[0]["action"] = actions[2 if recommendation_id.startswith("OM-") else int(recommendation_id[4:])]
    else:
        for index, row in enumerate(rows):
            row["action"] = actions[index]
    return _json({"recommendations": rows,
                  "limitations": [], "no_recommendations_reason": ""})


def _review(case, verdict="ACCEPT", *, recommendation_id="rec_000", issue=None, omissions=None, reviews=None):
    finding_ref, _, evidence_ref, _ = _case_refs(case)
    if issue:
        issue = {**issue, "finding_refs": issue.get("finding_refs") or [finding_ref],
                 "evidence_refs": issue.get("evidence_refs") or [evidence_ref]}
    if omissions:
        omissions = [{**row, "finding_refs": row.get("finding_refs") or [finding_ref],
                      "evidence_refs": row.get("evidence_refs") or [evidence_ref]} for row in omissions]
    review_rows = reviews or [{"recommendation_id": recommendation_id, "verdict": verdict,
                               "issues": [issue] if issue else []}]
    return _json({"reviews": review_rows, "omissions": omissions or []})


def _research_start():
    return [_response("tool_use", [_tool("search-1", "document_search",
                                           {"query": "Amazon S3 public encryption documentation"})])]


class IndependentVerifierTests(TestCase):
    def setUp(self):
        self.config = InferenceConfig(profile="mcp-test", region="us-east-1", model_id=MODEL)
        self.provenance = DiagnosticProvenance(None, None, "synthetic_scenario", True)
        self.report, self.case = _case("grounded")

    def invoke(self, responses, *, report=None, execution_settings=None, event_callback=None,
               cancel_requested=None, mcp=None):
        runtime = _Runtime(responses)
        session = _Session(runtime)
        result = run_mcp_recommendations(report if report is not None else self.report, self.config,
            provenance=self.provenance, evaluated_account=None, orientation="independent_verifier",
            verifier_model_id="us.anthropic.claude-sonnet-5-5",
            session_factory=lambda _config: session, mcp_client_factory=lambda: mcp or _MCP(),
            execution_settings=execution_settings or {"mode": "unbounded"}, event_callback=event_callback,
            cancel_requested=cancel_requested)
        return result, runtime

    def test_acceptance_records_two_stages_and_separate_agent_telemetry(self):
        result, runtime = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": _review(self.case)}]),
        ])
        self.assertEqual(result["status"], "completed", result.get("error"))
        self.assertEqual(result["orientation"], "independent_verifier")
        trace = result["verification_trace"]
        self.assertEqual(trace["orchestration"], "strands.GraphBuilder")
        self.assertEqual(trace["status"], "verified")
        self.assertEqual([stage["name"] for stage in trace["stages"]],
                         ["investigation", "technical_verification"])
        self.assertEqual(trace["initial_review"]["reviews"][0]["verdict"], "ACCEPT")
        self.assertEqual(len(runtime.requests), 3)  # búsqueda documental y sus dos etapas de inferencia
        self.assertIn("verification_trace", result)
        self.assertEqual(set(trace["agents"]), {"recommender", "verifier"})
        self.assertTrue(all("model_id" in agent and "latency_ms" in agent
                            for agent in trace["agents"].values()))

    def test_verification_and_grounding_recovery_traces_survive_recommendation_persistence(self):
        result, _ = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": _review(self.case)}]),
        ])
        stored = _recommendation_run({**result, "account_id": "210987654321", "scan_id": "fixture",
                                      "run_id": "rr_verification_fixture"})
        self.assertEqual(stored["verification_trace"]["status"], "verified")
        self.assertEqual(stored["items"][0]["id"], result["items"][0]["id"])
        self.assertEqual(stored["orientation"], "independent_verifier")

    def test_verifier_context_is_clean_and_does_not_replay_recommender_history(self):
        report, case = _case("grounded")
        finding_ref, _, _, _ = _case_refs(case)
        marker = "PRIVATE-RECOMMENDER-THOUGHT"
        runtime = _Runtime([*_research_start(),
            _response("tool_use", [_tool("ev1", "inspect_diagnostic_evidence",
                                          {"ref": finding_ref, "path": ["status"]})]),
            _response("end_turn", [{"text": _draft(case)}]),
            _response("end_turn", [{"text": _review(case)}]),
        ])
        session = _Session(runtime)
        result = run_mcp_recommendations(report, self.config, provenance=self.provenance, evaluated_account=None,
            orientation="independent_verifier", verifier_model_id="us.anthropic.claude-sonnet-5-5",
            execution_settings={"mode": "unbounded"},
            session_factory=lambda _config: session, mcp_client_factory=_MCP)
        self.assertEqual(result["status"], "completed", result.get("error"))
        verifier_messages = json.dumps(runtime.requests[-1]["messages"], ensure_ascii=False)
        self.assertNotIn(marker, verifier_messages)
        self.assertNotIn("inspect_diagnostic_evidence", verifier_messages)
        self.assertIn("recommendations", verifier_messages)
        # The verifier receives a fresh compact request, not the tool-use transcript.
        self.assertNotIn("toolUseId", verifier_messages)

    def test_revise_runs_one_correction_and_final_verification_preserving_accepts(self):
        _, case = _case("grounded")
        finding_ref, _, evidence_ref, _ = _case_refs(case)
        issue = {"dimensions": ["documentary_support"],
            "claim": "afirmación amplia", "reason": "El pasaje no respalda causalidad.",
            "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "passage_ids": [],
            "correction": "Acotar la afirmación al alcance documentado.", "severity": "major"}
        first_review = _review(case, reviews=[{"recommendation_id": "rec_000", "verdict": "ACCEPT", "issues": []},
            {"recommendation_id": "rec_001", "verdict": "REVISE", "issues": [issue]}])
        corrected = _draft(case, recommendation_id="rec_001")
        result, runtime = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(case, count=2)}]),
            _response("end_turn", [{"text": first_review}]),
            _response("end_turn", [{"text": corrected}]),
            _response("end_turn", [{"text": _review(case, recommendation_id="rec_001")}]),
        ])
        self.assertEqual(result["status"], "completed", result.get("error"))
        trace = result["verification_trace"]
        self.assertEqual([stage["name"] for stage in trace["stages"]], [
            "investigation", "technical_verification", "recommendation_revision", "final_verification"])
        self.assertEqual(len(trace["original_recommendations"]), 2)
        self.assertEqual(len(trace["revised_recommendations"]), 1)
        self.assertEqual(trace["final_review"]["reviews"][0]["verdict"], "ACCEPT")
        self.assertEqual(len(result["items"]), 2, "la propuesta ACCEPT inicial debe preservarse")
        self.assertEqual(len(runtime.requests), 5)

    def test_omission_gets_stable_id_and_unresolved_rejection_is_incomplete(self):
        omission = {"opportunity": "Evaluar cobertura pendiente.", "reason": "El diagnóstico muestra el hallazgo.",
                    "finding_refs": [], "evidence_refs": [], "passage_ids": [], "severity": "major"}
        result, _ = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": _review(self.case, omissions=[omission])}]),
            _response("end_turn", [{"text": _draft(self.case, recommendation_id="OM-001")}]),
            _response("end_turn", [{"text": _review(self.case, "REJECT", recommendation_id="rec_001", issue={
                "dimensions": ["coverage"], "claim": "oportunidad propuesta", "reason": "No aplica al diagnóstico.",
                "finding_refs": [], "evidence_refs": [], "passage_ids": [],
                "correction": "Descartar la oportunidad.", "severity": "major"})}]),
        ])
        trace = result["verification_trace"]
        self.assertEqual(trace["initial_review"]["omissions"][0]["omission_id"], "OM-001")
        self.assertEqual(trace["status"], "incomplete")
        self.assertEqual(result["status"], "partial")
        self.assertGreaterEqual(len(result["items"]), 1)

    def test_verifier_failure_never_returns_verified_report(self):
        result, _ = self.invoke([
            *_research_start(), _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": "not-json"}]),
        ])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["items"], [])
        self.assertNotEqual(result.get("verification_trace", {}).get("status"), "verified")
        self.assertEqual([row["recommendation_id"] for row in
                          result["verification_trace"]["grounded_pending_recommendations"]], ["rec_000"])

    def test_independent_handoff_excludes_proposals_with_invalid_quotes(self):
        initial = json.loads(_draft(self.case, count=2))
        bad = initial["recommendations"][1]
        bad["grounding"]["technical_claims"][0]["quote"] = {"passage_id": _DEFAULT_PASSAGE, "text": "Cita ausente."}
        repair = {**initial, "recommendations": [{**bad, "recommendation_id": "rec_001"}]}
        result, runtime = self.invoke([*_research_start(),
            *[_response("end_turn", [{"text": _json(row)}]) for row in (initial, repair, repair)],
            _response("end_turn", [{"text": _review(self.case)}]),
        ])
        self.assertEqual(result["status"], "partial", result.get("error"))
        self.assertEqual([row["id"] for row in result["items"]], ["rec_000"])
        handoff = json.loads(runtime.requests[-1]["messages"][0]["content"][0]["text"])
        self.assertEqual([row["recommendation_id"] for row in handoff["recommendations"]], ["rec_000"])
        self.assertEqual(handoff["grounding_exclusions"][0]["recommendation_id"], "rec_001")
        self.assertNotIn(bad["action"], _json(handoff))

    def test_verifier_rejects_unknown_reference_in_review(self):
        bad_review = _json({"reviews": [{"recommendation_id": "rec_000", "verdict": "REVISE",
            "issues": [{"dimensions": ["diagnostic_fidelity"], "claim": "afirmación",
                "reason": "No se puede vincular al diagnóstico.", "correction": "Retirar la afirmación.",
                "severity": "major", "finding_refs": ["F-404"], "evidence_refs": [], "passage_ids": []}]}],
            "omissions": []})
        result, _ = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": bad_review}]),
            _response("end_turn", [{"text": bad_review}]),
        ])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "InvalidRecommendationReferences")
        self.assertEqual(result["verification_trace"]["failure_stage"], "technical_verification")
        self.assertEqual(result["items"], [])

    def test_final_rejection_is_not_returned_as_approved(self):
        finding_ref, _, evidence_ref, _ = _case_refs(self.case)
        revise = {"dimensions": ["applicability"], "claim": "afirmación", "reason": "No aplica al activo.",
                  "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "passage_ids": [],
                  "correction": "Explicitar condiciones de aplicabilidad.", "severity": "major"}
        reject = {"dimensions": ["applicability"], "claim": "afirmación corregida",
                  "reason": "La aplicabilidad sigue sin estar sustentada.",
                  "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "passage_ids": [],
                  "correction": "Retirar la propuesta.", "severity": "major"}
        result, _ = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": _review(self.case, "REVISE", issue=revise)}]),
            _response("end_turn", [{"text": _draft(self.case, recommendation_id="rec_000")}]),
            _response("end_turn", [{"text": _review(self.case, "REJECT", issue=reject)}]),
        ])
        trace = result["verification_trace"]
        self.assertEqual(trace["status"], "incomplete")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["items"], [])
        self.assertEqual(trace["discarded_recommendations"][0]["status"], "rejected")

    def test_empty_revision_skips_final_review_and_preserves_only_initial_accepts(self):
        finding_ref, _, evidence_ref, _ = _case_refs(self.case)
        issue = {"dimensions": ["documentary_support"], "claim": "afirmación", "reason": "Falta alcance.",
                 "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "passage_ids": [],
                 "correction": "Acotar el texto.", "severity": "major"}
        first_review = _review(self.case, reviews=[
            {"recommendation_id": "rec_000", "verdict": "ACCEPT", "issues": []},
            {"recommendation_id": "rec_001", "verdict": "REVISE", "issues": [issue]},
        ])
        empty_revision = _json({"recommendations": [], "limitations": [],
                                "no_recommendations_reason": "No se pudo sostener la corrección."})
        result, runtime = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case, count=2)}]),
            _response("end_turn", [{"text": first_review}]),
            _response("end_turn", [{"text": empty_revision}]),
        ])
        self.assertEqual([item["id"] for item in result["items"]], ["rec_000"])
        self.assertIsNone(result["verification_trace"]["final_review"])
        self.assertEqual(len(runtime.requests), 4)
        self.assertTrue(all("rec_001" not in json.dumps(item) for item in result["items"]))

    def test_failure_after_a_valid_acceptance_returns_partial_approved_items_only(self):
        finding_ref, _, evidence_ref, _ = _case_refs(self.case)
        issue = {"dimensions": ["documentary_support"], "claim": "afirmación", "reason": "Falta alcance.",
                 "finding_refs": [finding_ref], "evidence_refs": [evidence_ref], "passage_ids": [],
                 "correction": "Acotar el texto.", "severity": "major"}
        first_review = _review(self.case, reviews=[
            {"recommendation_id": "rec_000", "verdict": "ACCEPT", "issues": []},
            {"recommendation_id": "rec_001", "verdict": "REVISE", "issues": [issue]},
        ])
        result, runtime = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case, count=2)}]),
            _response("end_turn", [{"text": first_review}]),
            _response("end_turn", [{"text": "not-json"}]),
            _response("end_turn", [{"text": "still-not-json"}]),
            _response("end_turn", [{"text": "respuesta incompleta"}]),
        ])
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["id"] for item in result["items"]], ["rec_000"])
        self.assertTrue(all(item["id"] != "rec_001" for item in result["items"]))
        self.assertGreaterEqual(len(runtime.requests), 4)

    def test_correction_protocol_requires_stable_ids_and_localized_tool_based_research(self):
        finding_ref, _, _, _ = _case_refs(self.case)
        # The correction agent receives a fresh request and can use the local diagnostic tool.
        runtime = _Runtime([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": _review(self.case, "REVISE", issue={
                "dimensions": ["documentary_support"], "claim": "afirmación amplia", "reason": "Falta alcance.",
                "passage_ids": [], "correction": "Acotar la afirmación al documento.", "severity": "major"})}]),
            _response("tool_use", [_tool("correction-evidence", "inspect_diagnostic_evidence",
                {"ref": finding_ref, "path": ["status"]})]),
            _response("end_turn", [{"text": _draft(self.case, recommendation_id="rec_000")}]),
            _response("end_turn", [{"text": _review(self.case, recommendation_id="rec_000")}]),
        ])
        session = _Session(runtime)
        result = run_mcp_recommendations(self.report, self.config, provenance=self.provenance, evaluated_account=None,
            orientation="independent_verifier", verifier_model_id="us.anthropic.claude-sonnet-5-5",
            execution_settings={"mode": "unbounded"}, session_factory=lambda _config: session,
            mcp_client_factory=_MCP)
        self.assertEqual(result["status"], "completed", result.get("error"))
        self.assertEqual(result["items"][0]["id"], "rec_000")
        correction_request = json.dumps(runtime.requests[3]["messages"], ensure_ascii=False)
        self.assertIn("recommendation_id", correction_request)
        self.assertIn("inspect_diagnostic_evidence", {t["toolSpec"]["name"] for t in runtime.requests[3]["toolConfig"]["tools"]})
        self.assertNotIn("toolUseId", correction_request)

    def test_verifier_can_read_evidence_and_documents_with_public_queries(self):
        finding_ref, _, _, _ = _case_refs(self.case)
        mcp = _MCP()
        runtime = _Runtime([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("tool_use", [_tool("verifier-evidence", "inspect_diagnostic_evidence",
                {"ref": finding_ref, "path": ["status"]})]),
            _response("tool_use", [_tool("verifier-read", "document_read",
                {"source_id": SOURCE_ID, "start_index": 0, "max_length": 1000})]),
            _response("end_turn", [{"text": _review(self.case)}]),
        ])
        result, runtime = self.invoke(runtime.responses, mcp=mcp)
        self.assertEqual(result["status"], "completed", result.get("error"))
        verifier = result["verification_trace"]["agents"]["verifier"]
        self.assertEqual(len(verifier["local_evidence_calls"]), 1)
        self.assertEqual(len(verifier["reads"]), 1)
        self.assertEqual(len(mcp.read_calls), 1)
        self.assertTrue(mcp.search_calls)
        self.assertTrue(all(call["query"] == "Amazon S3 public encryption documentation"
                            for call in mcp.search_calls))
        self.assertNotIn(finding_ref, json.dumps(mcp.search_calls))
        verifier_tools = runtime.requests[2]["toolConfig"]["tools"]
        names = {tool["toolSpec"]["name"] for tool in verifier_tools}
        self.assertIn("inspect_diagnostic_evidence", names)
        self.assertIn("document_read", names)

    def test_cancellation_during_verification_stops_before_revision(self):
        cancelled = {"value": False}

        def event(row):
            if row.get("kind") == "technical_verification":
                cancelled["value"] = True

        result, runtime = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
            _response("end_turn", [{"text": _review(self.case, "REVISE", issue={
                "dimensions": ["documentary_support"], "claim": "afirmación",
                "reason": "Falta soporte.", "passage_ids": [], "correction": "Acotar",
                "severity": "major"})}]),
            _response("end_turn", [{"text": _draft(self.case)}]),
        ], event_callback=event, cancel_requested=lambda: cancelled["value"])
        self.assertEqual(result["execution_status"], "cancelled")
        self.assertLessEqual(len(runtime.requests), 2)
        self.assertNotEqual(result.get("verification_trace", {}).get("status"), "verified")

    def test_verifier_model_is_configured_independently(self):
        runtime = _Runtime([*_research_start(), _response("end_turn", [{"text": _draft(self.case)}]),
                            _response("end_turn", [{"text": _review(self.case)}])])
        session = _Session(runtime)
        result = run_mcp_recommendations(self.report, self.config, provenance=self.provenance, evaluated_account=None,
            orientation="independent_verifier", verifier_model_id="us.anthropic.claude-sonnet-5-5",
            execution_settings={"mode": "unbounded"},
            session_factory=lambda _config: session, mcp_client_factory=_MCP)
        self.assertEqual(result["verification_trace"]["agents"]["verifier"]["model_id"], "us.anthropic.claude-sonnet-5-5")
        self.assertEqual(len(runtime.requests), 3)

    def test_global_round_limit_stops_before_verification_inference(self):
        result, runtime = self.invoke([*_research_start(),
            _response("end_turn", [{"text": _draft(self.case)}]),
        ], execution_settings={"mode": "custom", "max_rounds": 2})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "RecommendationRoundLimit")
        self.assertEqual(result["verification_trace"]["failure_stage"], "technical_verification")
        self.assertEqual(len(runtime.requests), 2)
        self.assertEqual(result["verification_trace"]["stages"][-1]["rounds"], 0)

    def test_existing_orientations_keep_current_behavior(self):
        # The new verifier orientation must not add an extra inference request to old modes.
        for orientation in ("autonomous", "grounded", "on_demand", "guides"):
            with self.subTest(orientation=orientation):
                report, _ = _case(orientation)
                runtime = _Runtime([_response("end_turn", [{"text": _json({
                    "recommendations": [], "limitations": [],
                    "no_recommendations_reason": "Sin oportunidades."})}])])
                session = _Session(runtime)
                result = run_mcp_recommendations(report, self.config, provenance=self.provenance, evaluated_account=None,
                    orientation=orientation, guidance_enabled=orientation == "guides",
                    session_factory=lambda _config: session, mcp_client_factory=_MCP)
                self.assertEqual(len(runtime.requests), 1)
                self.assertNotIn("verification_trace", result)
