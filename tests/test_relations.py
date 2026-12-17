"""Exercise E2 against the installed SDK using synthetic control-plane replies."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from botocore.stub import Stubber

import backend.main as main
from backend.discovery.relations import CLASSIC, CORE, relationship_report
from test_inventory import offline_session


ACCOUNT = "123456789012"
REGION = "us-east-1"
AGENT, ALIAS = "ABCDEF0123", "ALIAS12345"
HARNESS, GATEWAY, TARGET = "assistant-1234567890", "my-gateway-1234567890", "TARGET1234"
KB_1, KB_2, KB_3 = "KB00000001", "KB00000002", "KB00000003"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/test"
CORE_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}"
HARNESS_ARN = f"{CORE_ARN}:harness/{HARNESS}"
GATEWAY_ARN = f"{CORE_ARN}:gateway/{GATEWAY}"
DATES = dict.fromkeys(("createdAt", "updatedAt"), datetime(2026, 11, 27, tzinfo=timezone.utc))


def inventory(*, classic=False, harness=False):
    agents = [{"id": AGENT, "name": "Classic", "aliases": [{"id": ALIAS, "name": "prod"}]}] if classic else []
    harnesses = [{"id": HARNESS, "name": "Harness", "endpoints": [{"name": "DEFAULT", "live_version": "1"}]}] if harness else []
    return {"status": "complete", "evidence": [],
            "agents_classic": {"status": "complete", "items": agents},
            "harnesses": {"status": "complete", "items": harnesses},
            "runtimes": {"status": "complete", "items": []},
            "gateways": {"status": "complete", "items": [{"id": GATEWAY, "name":"Gateway"}] if harness else []},
            "knowledge_bases": {"status": "complete", "items": [{"id": x} for x in (KB_1, KB_2)]}}


class RelationshipTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.session = offline_session()
        clients = {service: self.session.client(service) for service in ("sts", CLASSIC, CORE)}
        self.stubs = {service: stack.enter_context(Stubber(client)) for service, client in clients.items()}
        stack.enter_context(patch.object(self.session, "client", side_effect=lambda service, **_: clients[service]))
        for stub in self.stubs.values():
            self.addCleanup(stub.assert_no_pending_responses)

    def resolve(self, **options):
        report = {**inventory(**options), "identity": {"account_id": ACCOUNT}, "region": REGION}
        report["relations"] = relationship_report(report, session=self.session, config=main.CLIENT_CONFIG)
        return report

    def kb(self, kb_id, kb_type):
        self.stubs[CLASSIC].add_response("get_knowledge_base", {"knowledgeBase": {
            "knowledgeBaseId": kb_id, "knowledgeBaseArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{kb_id}",
            "name": kb_id, "roleArn": ROLE, "knowledgeBaseConfiguration": {"type": kb_type},
            "status": "ACTIVE", **DATES,
        }}, {"knowledgeBaseId": kb_id})

    def classic_route(self, associations):
        stub = self.stubs[CLASSIC]
        stub.add_response("get_agent_alias", {"agentAlias": {
            "agentId": AGENT, "agentAliasId": ALIAS, "agentAliasName": "prod",
            "agentAliasArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:agent-alias/{AGENT}/{ALIAS}",
            "routingConfiguration": [{"agentVersion": "2"}], "agentAliasStatus": "PREPARED", **DATES,
        }}, {"agentId": AGENT, "agentAliasId": ALIAS})
        stub.add_response("list_agent_knowledge_bases", {"agentKnowledgeBaseSummaries": [
            {"knowledgeBaseId": kb_id, "knowledgeBaseState": state, "description": "synthetic",
             "updatedAt": DATES["updatedAt"]} for kb_id, state in associations
        ]}, {"agentId": AGENT, "agentVersion": "2", "maxResults": 100})

    def gateway_route(self, tools):
        stub = self.stubs[CORE]
        stub.add_response("get_gateway", {"gatewayArn": GATEWAY_ARN, "gatewayId": GATEWAY,
            "name": "gateway", "status": "READY", "protocolType": "MCP", "authorizerType": "AWS_IAM", **DATES,
        }, {"gatewayIdentifier": GATEWAY})
        stub.add_response("list_gateway_targets", {"items": [
            {"targetId": TARGET, "name": "docs", "status": "READY", "targetType": "CONNECTOR", **DATES},
        ]}, {"gatewayIdentifier": GATEWAY, "maxResults": 100})
        stub.add_response("get_gateway_target", {"gatewayArn": GATEWAY_ARN, "targetId": TARGET,
            "name": "docs", "status": "READY", **DATES,
            "targetConfiguration": {"mcp": {"connector": {
                "source": {"connectorId": "bedrock-knowledge-bases"}, "configurations": tools,
            }}},
            "credentialProviderConfigurations": [{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
        }, {"gatewayIdentifier": GATEWAY, "targetId": TARGET})

    def test_classic_verifies_multiple_enabled_bases_and_shows_disabled_association(self):
        self.classic_route([(KB_1, "ENABLED"), (KB_2, "ENABLED"), (KB_3, "DISABLED")])
        for kb_id in (KB_1, KB_2):
            self.kb(kb_id, "VECTOR")
        report = self.resolve(classic=True)
        case = report["relations"]["C01"]
        self.assertEqual(case["status"], "complete")
        self.assertEqual([item["knowledge_base"]["id"] for item in case["items"]], [KB_1, KB_2])
        first = case["items"][0]
        self.assertEqual((first["version"], first["discovery_status"]), ("2", "VERIFIED_CONFIG"))
        self.assertEqual([report["evidence"][i]["operation"] for i in first["evidence_indices"]],
                         ["get_agent_alias", "list_agent_knowledge_bases", "get_knowledge_base"])
        self.assertEqual(case["observations"][0]["reason"], "association_not_enabled")

    def test_classic_nonexistent_enabled_kb_stays_unresolved(self):
        self.classic_route([(KB_1, "ENABLED"), (KB_3, "ENABLED")])
        self.kb(KB_1, "VECTOR")
        report = self.resolve(classic=True)
        case = report["relations"]["C01"]
        self.assertEqual(case["status"], "partial")
        self.assertEqual([item["knowledge_base"]["id"] for item in case["items"]], [KB_1])
        self.assertEqual(case["observations"][0]["knowledge_base_id"], KB_3)
        self.assertEqual(case["observations"][0]["reason"], "knowledge_base_unresolved")

    def test_gateway_verifies_both_fixed_tools_without_claiming_harness(self):
        self.gateway_route([
            {"name": "Retrieve", "parameterValues": json.dumps({"knowledgeBaseId": KB_1})},
            {"name": "AgenticRetrieveStream", "parameterValues": {
                "retrievers": [{"configuration": {"knowledgeBase": {"knowledgeBaseId": KB_2}}}],
                "agenticRetrieveConfiguration": {},
            }},
        ])
        for kb_id in (KB_1, KB_2):
            self.kb(kb_id, "MANAGED")
        report = self.resolve(harness=True)
        items = report["relations"]["C02"]["items"]
        self.assertEqual([(row["operation"], row["agent_type"], row["knowledge_base"]["id"]) for row in items],
                         [("Retrieve", "Gateway", KB_1), ("AgenticRetrieveStream", "Gateway", KB_2)])
        self.assertNotIn("DO_NOT_SERIALIZE", json.dumps(report))

    def test_gateway_dynamic_and_missing_kb_stay_unresolved(self):
        self.gateway_route([
            {"name": "Retrieve", "parameterValues": {"knowledgeBaseId": KB_1},
             "parameterOverrides": [{"path": "$.knowledgeBaseId", "visible": True}]},
            {"name": "AgenticRetrieveStream"},
        ])
        case = self.resolve(harness=True)["relations"]["C02"]
        self.assertEqual(case["items"], [])
        self.assertEqual([row["reason"] for row in case["observations"]],
                         ["knowledge_base_not_fixed", "knowledge_base_not_fixed"])

    def test_default_cli_keeps_inventory_when_kb_read_is_denied(self):
        stub = self.stubs[CLASSIC]
        stub.add_response("list_agents", {"agentSummaries": [
            {"agentId": AGENT, "agentName": "Classic", "agentStatus": "PREPARED", "updatedAt": DATES["updatedAt"]},
        ]}, {"maxResults": 100})
        stub.add_response("list_agent_aliases", {"agentAliasSummaries": [
            {"agentAliasId": ALIAS, "agentAliasName": "prod", "agentAliasStatus": "PREPARED", **DATES},
        ]}, {"agentId": AGENT, "maxResults": 100})
        stub.add_response("list_agent_versions", {"agentVersionSummaries": []},
                          {"agentId": AGENT, "maxResults": 100})
        stub.add_response("list_knowledge_bases", {"knowledgeBaseSummaries": [{"knowledgeBaseId": KB_1,
                          "name": "docs", "status": "ACTIVE", "updatedAt": DATES["updatedAt"]}]}, {"maxResults": 100})
        self.stubs[CORE].add_response("list_harnesses", {"harnesses": []}, {"maxResults": 100})
        self.stubs[CORE].add_response("list_agent_runtimes", {"agentRuntimes": []}, {"maxResults": 100})
        self.stubs[CORE].add_response("list_gateways", {"items": []}, {"maxResults": 100})
        self.classic_route([(KB_1, "ENABLED")])
        stub.add_client_error("get_knowledge_base", service_error_code="AccessDeniedException",
                              http_status_code=403, expected_params={"knowledgeBaseId": KB_1})
        self.stubs["sts"].add_response("get_caller_identity", {
            "Account": ACCOUNT, "Arn": f"arn:aws:iam::{ACCOUNT}:user/test", "UserId": "test-id",
        }, {})
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            path.write_text("aws:\n  profile: fixture\n  region: us-east-1\n", encoding="utf-8")
            output = StringIO()
            with patch.object(main, "create_session", return_value=self.session), redirect_stdout(output):
                code = main.main(["discover", "--explicit-only", "--config", str(path)])
        report = json.loads(output.getvalue())
        self.assertEqual((code, report["stage"], report["status"]), (1, "E2", "partial"))
        self.assertEqual(report["agents_classic"]["items"][0]["id"], AGENT)
        case = report["relations"]["C01"]
        self.assertEqual(case["items"], [])
        observation = case["observations"][0]
        evidence = [report["evidence"][i] for i in observation["evidence_indices"]]
        self.assertEqual([call["operation"] for call in evidence],
                         ["get_agent_alias", "list_agent_knowledge_bases", "get_knowledge_base"])
        self.assertEqual(observation["reason"], "knowledge_base_unresolved")
        self.assertEqual(evidence[-1]["http_status"], 403)
