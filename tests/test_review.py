"""Offline E4 review, including persistence and CLI interaction."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import backend.main as main
from backend.discovery.review import Review, ReviewError, apply_batch


def snapshot():
    classic = {"agent_id": "classic", "agent_name": "Classic", "alias_id": "production", "version": "2"}
    runtime = {"agent_id": "runtime", "agent_name": "Runtime", "endpoint": "DEFAULT", "version": "3"}
    gateway = {"agent_id": "harness", "agent_name": "Harness", "endpoint": "DEFAULT", "version": "1",
               "harness_tool": "docs", "gateway_arn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:gateway/docs",
               "target_id": "target", "lambda_arn": "arn:aws:lambda:us-east-1:123456789012:function:docs", "lambda_version": "4"}
    kb1, kb2 = {"id": "KB1", "name": "One"}, {"id": "KB2", "name": "Two"}

    def section(items, status="complete"):
        return {"items": items, "status": status}

    def case(items, observations=(), status="complete"):
        return {**section(items, status), "observations": list(observations)}

    return {
        "stage": "E3", "schema_version": "1.0", "scan_id": "test-snapshot", "region": "us-east-1",
        "identity": {"account_id": "123456789012"}, "status": "partial",
        "agents_classic": section([
            {"id": "classic", "name": "Classic", "aliases": [
                {"id": "production", "versions": ["2"]}, {"id": "staging", "versions": ["3"]},
            ]},
        ]),
        "harnesses": section([{"id": "harness", "endpoints": [{"name": "DEFAULT", "live_version": "1"}]}]),
        "runtimes": section([{"id": "runtime", "endpoints": [{"name": "DEFAULT", "live_version": "3"}]}]),
        "knowledge_bases": section([kb1, kb2, {"id": "KB3", "name": "Independent"}]),
        "relations": {
            "status": "partial",
            "C01": case([{**classic, "knowledge_base": kb1, "discovery_status": "VERIFIED_CONFIG",
                          "association_state": "ENABLED", "evidence_indices": [0]}], [
                {**classic, "knowledge_base_id": "KB2", "association_state": "DISABLED",
                 "reason": "association_not_enabled", "evidence_indices": [0]},
            ]),
            "C02": case([]),
            "C03": case([{**runtime, "knowledge_base": kb1, "discovery_status": "SUGGESTED", "evidence_indices": [1]}]),
            "C04": case([{**runtime, "knowledge_base": kb1, "discovery_status": "SUGGESTED", "evidence_indices": [2]}]),
            "C05": case([{**gateway, "knowledge_base": kb2, "discovery_status": "SUGGESTED", "evidence_indices": [2]}]),
        },
        "evidence": [
            {"service": "bedrock-agent", "operation": "get_agent_alias",
             "parameters": {"agentId": "classic", "agentAliasId": "staging"}, "ok": True},
            {"service": "bedrock-agent", "operation": "list_agent_knowledge_bases",
             "parameters": {"agentId": "classic", "agentVersion": "3"}, "ok": True},
            {"service": "iam", "operation": "get_role", "parameters": {}, "ok": True},
            {"service": "iam", "operation": "list_attached_role_policies", "parameters": {},
             "ok": False, "code": "AccessDenied"},
        ],
    }


class ReviewTests(TestCase):
    def setUp(self):
        self.source = snapshot()
        self.review = Review(self.source)

    def scope(self, family, alias=None):
        return next(row for row in self.review.agents.values()
                    if row["family"] == family and row.get("alias_id") == alias)

    def link(self, family, alias=None):
        scope_id = self.scope(family, alias)["id"]
        return next(link for link in self.review.links.values() if link["agent_scope_id"] == scope_id)

    def act(self, action, **fields):
        self.review.apply({"action": action, "reason": "Verificado por el operador", **fields}, "Operador QA")

    def test_groups_suggestions_by_scope_and_reports_coverage_and_native_absence(self):
        state = self.review.result()["review"]
        self.assertEqual(len(state["links"]), 3)
        link = self.link("Runtime")
        self.assertEqual(link["evidence_indices"], [1, 2])
        self.assertEqual({row["rule_id"] for row in link["findings"]}, {"C03", "C04"})
        self.assertEqual([row["id"] for row in state["C07"]], ["KB3"])
        absence, = state["C06"]
        self.assertEqual(absence["status"], "NO_ENABLED_NATIVE_ASSOCIATION_OBSERVED")
        self.assertEqual(absence["native_evidence_indices"], [0, 1])
        self.assertEqual(state["C08"]["failed_evidence_indices"], [3])
        self.assertEqual(state["C08"]["status"], "partial")
        harness = self.link("Harness")
        edge = next(row for row in state["graph"]["edges"] if row["id"] == harness["id"])
        self.assertEqual(len(edge["routes"][0]), 5)
        self.assertTrue(all(not row["eligibility_for_scan"] for row in state["links"]))

    def test_confirm_reject_and_manual_keep_state_history_and_contradictions(self):
        classic = self.link("Classic", "production")
        runtime = self.link("Runtime")
        self.act("confirm", link_id=classic["id"])
        self.act("reject", link_id=runtime["id"])
        self.act("manual", agent_scope_id=classic["agent_scope_id"], knowledge_base_id="KB3")
        self.act("manual", agent_scope_id=classic["agent_scope_id"], knowledge_base_id="KB2")
        result = self.review.result()
        state = result["review"]
        self.assertEqual(classic["discovery_status"], "VERIFIED_CONFIG")
        self.assertEqual(classic["user_confirmation"]["actor"], "Operador QA")
        self.assertTrue(classic["eligibility_for_scan"])
        self.assertEqual(runtime["discovery_status"], "SUGGESTED")
        self.assertFalse(runtime["eligibility_for_scan"])
        manual = [row for row in state["links"] if row["discovery_status"] == "MANUAL"]
        self.assertEqual({row["knowledge_base_id"] for row in manual}, {"KB2", "KB3"})
        contradicted = next(row for row in manual if row["knowledge_base_id"] == "KB2")
        self.assertEqual(contradicted["contradictions"][0]["reason"], "association_not_enabled")
        self.assertFalse(contradicted["eligibility_for_scan"])
        self.assertEqual(len(state["events"]), 4)
        self.assertEqual(Review(json.loads(json.dumps(result))).result(), result)

    def test_declaration_is_reversible_and_excludes_confirmed_links(self):
        runtime = self.link("Runtime")
        scope = runtime["agent_scope_id"]
        self.act("no_rag", agent_scope_id=scope)
        with self.assertRaises(ReviewError):
            self.act("confirm", link_id=runtime["id"])
        result = self.review.result()
        self.assertIn("DECLARED_NO_RAG", [item["status"] for item in result["review"]["C06"]])
        self.act("reopen", agent_scope_id=scope)
        self.act("confirm", link_id=runtime["id"])
        with self.assertRaises(ReviewError):
            self.act("no_rag", agent_scope_id=scope)
        self.assertTrue(self.review.result()["review"]["links"])

    def test_incomplete_association_list_stays_unresolved(self):
        self.source["evidence"].append({"service": "bedrock-agent",
            "operation": "list_agent_knowledge_bases", "parameters": {"agentId": "classic", "agentVersion": "3"},
            "ok": False, "code": "AccessDenied"})
        item, = Review(self.source).result()["review"]["C06"]
        self.assertEqual(item["status"], "UNRESOLVED")

    def test_decision_file_is_tied_to_discovery(self):
        link = self.link("Runtime")
        batch = {"scan_id": "another-snapshot", "decisions": [
            {"action": "confirm", "link_id": link["id"], "reason": "Motivo"},
        ]}
        with self.assertRaises(ReviewError):
            apply_batch(self.review, batch, "Operador QA")
        self.assertEqual(self.review.events, [])
        batch["scan_id"] = self.source["scan_id"]
        apply_batch(self.review, batch, "Operador QA")
        self.assertEqual(link["user_confirmation"]["status"], "CONFIRMED")

    def test_cli_keeps_json_stdout_separate_and_never_loads_aws_settings(self):
        link = self.link("Runtime")
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.json"
            source.write_text(json.dumps(self.source), encoding="utf-8")
            prompts = StringIO()
            output = StringIO()
            choices = StringIO(f'ver {link["id"]}\nconfirmar {link["id"]} "Evidencia revisada"\nterminar\n')
            with patch.object(main, "load_settings") as aws_settings, patch("sys.stdin", choices), \
                    redirect_stdout(output), redirect_stderr(prompts):
                code = main.main(["review", str(source), "--interactive", "--actor", "Operador QA"])
            aws_settings.assert_not_called()
            self.assertEqual(code, 0)
            self.assertIn("Decisión registrada", prompts.getvalue())
            report = json.loads(output.getvalue())
            self.assertEqual(report["stage"], "E4")
            self.assertEqual(report["review"]["events"][0]["reason"], "Evidencia revisada")
            self.assertEqual(json.loads(source.read_text()), self.source)
