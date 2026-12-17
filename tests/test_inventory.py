"""E1: contrato de inventario con respuestas SDK controladas; nunca llama AWS."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import boto3
from botocore.stub import Stubber

from backend.discovery.inventory import collect_inventory
import backend.main as backend_main


REGION = "us-east-1"
AGENT_ID = "ABCDEFGHIJ"
HARNESS_ID = "harness-1234567890"
RUNTIME_ID = "runtime-1234567890"
TOKEN = "cursor-secret-sentinel"
CLIENT_CONFIG = backend_main.CLIENT_CONFIG
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
SECTIONS = ("agents_classic", "harnesses", "runtimes", "knowledge_bases", "gateways")


def offline_session():
    """Sesión con credenciales ficticias; Stubber impide cualquier llamada de red."""
    return boto3.Session(
        region_name=REGION,
        aws_access_key_id="FAKE_ACCESS_KEY",
        aws_secret_access_key="FAKE_SECRET_KEY",
        aws_session_token="FAKE_SESSION_TOKEN",
    )


def collect_with_stubs(responses):
    session = offline_session()
    clients = {
        "bedrock-agent": session.client("bedrock-agent", region_name=REGION),
        "bedrock-agentcore-control": session.client("bedrock-agentcore-control", region_name=REGION),
    }
    stubbers = [Stubber(client) for client in clients.values()]
    for index, (service, operation, value) in enumerate(responses, start=1):
        value = {**value, "ResponseMetadata": {
            "RequestId": f"stub-request-{index}", "HTTPStatusCode": 200,
        }}
        stubbers[0 if service == "bedrock-agent" else 1].add_response(operation, value)
    with stubbers[0], stubbers[1], patch.object(
        session, "client", side_effect=lambda service, **kwargs: clients[service]
    ):
        result = collect_inventory(session, REGION, CLIENT_CONFIG)
        for stubber in stubbers:
            stubber.assert_no_pending_responses()
    return result


def empty_responses(knowledge_bases=None):
    """Respuestas de listados vacíos en las cuatro APIs raíz."""
    return [
        ("bedrock-agent", "list_agents", {"agentSummaries": []}),
        ("bedrock-agentcore-control", "list_harnesses", {"harnesses": []}),
        ("bedrock-agentcore-control", "list_agent_runtimes", {"agentRuntimes": []}),
        ("bedrock-agentcore-control", "list_gateways", {"items": []}),
        ("bedrock-agent", "list_knowledge_bases",
         knowledge_bases if knowledge_bases is not None else {"knowledgeBaseSummaries": []}),
    ]


def strings_in(value):
    if isinstance(value, dict):
        return [str(part) for pair in value.items() for part in (*strings_in(pair[0]), *strings_in(pair[1]))]
    if isinstance(value, (list, tuple)):
        return [text for part in value for text in strings_in(part)]
    return [str(value)]


class InventoryTests(unittest.TestCase):
    def test_normalizes_classic_alias_version_harness_runtime_and_kb(self):
        responses = [
            ("bedrock-agent", "list_agents", {"agentSummaries": [{
                "agentId": AGENT_ID, "agentName": "classic-agent", "agentStatus": "PREPARED",
                "latestAgentVersion": "7", "updatedAt": NOW,
            }]}),
            ("bedrock-agent", "list_agent_aliases", {"agentAliasSummaries": [{
                "agentAliasId": "ALIAS12345", "agentAliasName": "production",
                "agentAliasStatus": "PREPARED", "routingConfiguration": [{"agentVersion": "7"}],
                "createdAt": NOW, "updatedAt": NOW,
            }]}),
            ("bedrock-agent", "list_agent_versions", {"agentVersionSummaries": [{
                "agentName": "classic-agent", "agentStatus": "PREPARED", "agentVersion": "7",
                "createdAt": NOW, "updatedAt": NOW,
            }]}),
            ("bedrock-agentcore-control", "list_harnesses", {"harnesses": [{
                "harnessId": HARNESS_ID, "harnessName": "harness-one", "harnessVersion": "3",
                "arn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:harness/" + HARNESS_ID,
                "status": "READY", "createdAt": NOW, "updatedAt": NOW,
            }]}),
            ("bedrock-agentcore-control", "list_harness_versions", {"harnessVersions": [{
                "harnessId": HARNESS_ID, "harnessName": "harness-one", "harnessVersion": "3",
                "arn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:harness/" + HARNESS_ID,
                "status": "READY", "createdAt": NOW, "updatedAt": NOW,
            }]}),
            ("bedrock-agentcore-control", "list_harness_endpoints", {"endpoints": [{
                "harnessId": HARNESS_ID, "endpointName": "live", "liveVersion": "3",
                "harnessName": "harness-one",
                "arn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:harness-endpoint/live",
                "status": "READY", "targetVersion": "3", "createdAt": NOW, "updatedAt": NOW,
            }]}),
            ("bedrock-agentcore-control", "list_agent_runtimes", {"agentRuntimes": [{
                "agentRuntimeId": RUNTIME_ID,
                "agentRuntimeArn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/" + RUNTIME_ID,
                "agentRuntimeName": "runtime-one",
                "agentRuntimeVersion": "2", "status": "READY", "description": "test runtime",
                "lastUpdatedAt": NOW,
            }]}),
            ("bedrock-agentcore-control", "list_agent_runtime_versions", {"agentRuntimes": [{
                "agentRuntimeId": RUNTIME_ID,
                "agentRuntimeArn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/" + RUNTIME_ID,
                "agentRuntimeName": "runtime-one",
                "agentRuntimeVersion": "2", "status": "READY", "description": "test runtime",
                "lastUpdatedAt": NOW,
            }]}),
            ("bedrock-agentcore-control", "list_agent_runtime_endpoints", {"runtimeEndpoints": [{
                "agentRuntimeArn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/" + RUNTIME_ID,
                "agentRuntimeEndpointArn": "arn:aws:bedrock-agentcore:us-east-1:123456789012:endpoint/live",
                "id": "endpoint-id", "name": "live", "liveVersion": "2", "targetVersion": "2",
                "status": "READY", "createdAt": NOW, "lastUpdatedAt": NOW,
            }]}),
            ("bedrock-agent", "list_knowledge_bases", {"knowledgeBaseSummaries": [{
                "knowledgeBaseId": "KB12345678", "name": "documents", "status": "ACTIVE", "updatedAt": NOW,
            }]}),
        ]
        responses.append(("bedrock-agentcore-control", "list_gateways", {"items": []}))
        result = collect_with_stubs(responses)

        self.assertEqual(result["status"], "complete")
        for section in SECTIONS:
            self.assertEqual(result[section]["status"], "complete", section)
            self.assertIsInstance(result[section]["items"], list)
        agent = next(item for item in result["agents_classic"]["items"] if item.get("id") == AGENT_ID)
        self.assertEqual(agent["name"], "classic-agent")
        self.assertEqual(agent["latest_version"], "7")
        agent_text = " ".join(strings_in(agent)).lower()
        self.assertIn("production", agent_text)
        self.assertIn("7", agent_text)
        self.assertIn("harness-one", " ".join(strings_in(result["harnesses"])))
        self.assertIn("live", " ".join(strings_in(result["runtimes"])))
        self.assertIn("documents", " ".join(strings_in(result["knowledge_bases"])))

        self.assertGreaterEqual(len(result["evidence"]), 10)
        for event in result["evidence"]:
            for field in ("service", "operation", "region", "parameters", "timestamp_utc", "ok"):
                self.assertIn(field, event)
            self.assertEqual(event["region"], REGION)
            datetime.fromisoformat(event["timestamp_utc"].replace("Z", "+00:00"))
            self.assertNotIn("nextToken", event["parameters"])
            if event["ok"]:
                self.assertTrue(event.get("request_id"))
                self.assertEqual(event.get("http_status"), 200)

    def test_empty_knowledge_base_listing_is_complete_and_distinct_from_denied(self):
        empty = collect_with_stubs(empty_responses())
        self.assertEqual(empty["knowledge_bases"], {"status": "complete", "items": []})
        self.assertEqual(empty["status"], "complete")

        # Replace the success response with a controlled AccessDenied service error.
        session = offline_session()
        agent = session.client("bedrock-agent", region_name=REGION)
        control = session.client("bedrock-agentcore-control", region_name=REGION)
        agent_stubber, control_stubber = Stubber(agent), Stubber(control)
        for service, operation, response in empty_responses()[:4]:
            (agent_stubber if service == "bedrock-agent" else control_stubber).add_response(operation, response)
        agent_stubber.add_client_error(
            "list_knowledge_bases", service_error_code="AccessDeniedException", http_status_code=403,
        )
        clients = {"bedrock-agent": agent, "bedrock-agentcore-control": control}
        with agent_stubber, control_stubber, patch.object(
            session, "client", side_effect=lambda service, **kwargs: clients[service]
        ):
            result = collect_inventory(session, REGION, CLIENT_CONFIG)
            agent_stubber.assert_no_pending_responses()
            control_stubber.assert_no_pending_responses()
        self.assertIn(result["status"], {"partial", "unavailable"})
        self.assertEqual(result["knowledge_bases"]["status"], "unavailable")
        kb_events = [e for e in result["evidence"] if e.get("operation") == "list_knowledge_bases"]
        self.assertEqual(len(kb_events), 1)
        self.assertFalse(kb_events[0]["ok"])
        self.assertEqual(kb_events[0].get("code"), "AccessDeniedException")
        self.assertEqual(kb_events[0].get("category"), "access")
        self.assertEqual(kb_events[0].get("http_status"), 403)

    def test_later_page_error_keeps_first_page_items_and_marks_partial(self):
        session = offline_session()
        agent = session.client("bedrock-agent", region_name=REGION)
        control = session.client("bedrock-agentcore-control", region_name=REGION)
        agent_stubber, control_stubber = Stubber(agent), Stubber(control)
        for service, operation, response in empty_responses()[:4]:
            (agent_stubber if service == "bedrock-agent" else control_stubber).add_response(operation, response)
        agent_stubber.add_response("list_knowledge_bases", {
            "knowledgeBaseSummaries": [{"knowledgeBaseId": "KB12345678", "name": "first-page",
                                         "status": "ACTIVE", "updatedAt": NOW}],
            "nextToken": TOKEN,
        }, expected_params={"maxResults": 100})
        agent_stubber.add_client_error(
            "list_knowledge_bases", service_error_code="ThrottlingException", http_status_code=429,
            expected_params={"maxResults": 100, "nextToken": TOKEN},
        )
        clients = {"bedrock-agent": agent, "bedrock-agentcore-control": control}
        with agent_stubber, control_stubber, patch.object(
            session, "client", side_effect=lambda service, **kwargs: clients[service]
        ):
            result = collect_inventory(session, REGION, CLIENT_CONFIG)
            agent_stubber.assert_no_pending_responses()
            control_stubber.assert_no_pending_responses()

        section = result["knowledge_bases"]
        self.assertEqual(section["status"], "partial")
        self.assertEqual(len(section["items"]), 1)
        self.assertIn("first-page", " ".join(strings_in(section["items"])))
        self.assertEqual(result["status"], "partial")
        events = [e for e in result["evidence"] if e.get("operation") == "list_knowledge_bases"]
        self.assertEqual([event["ok"] for event in events], [True, False])
        self.assertTrue(all("nextToken" not in event.get("parameters", {}) for event in events))
        self.assertNotIn(TOKEN, json.dumps(result))


class DiscoverCliTests(unittest.TestCase):
    def run_cli(self, *args):
        output = StringIO()
        with redirect_stdout(output):
            code = backend_main.main(["discover", "--inventory-only", *args])
        return code, json.loads(output.getvalue())

    def test_discover_reuses_connection_session_and_cli_parameters(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.yaml"
            config.write_text("aws:\n  profile: null\n  region: null\n")
            session = offline_session()
            connection = {
                "status": "connected",
                "region": REGION,
                "identity": {"account_id": "123456789012", "arn": "arn:aws:iam::123456789012:user/test"},
                "evidence": [],
                "error": None,
            }
            inventory = {"status": "complete", "evidence": [], **{
                key: {"status": "complete", "items": []} for key in SECTIONS
            }}
            with patch.object(backend_main, "connect_session", return_value=(connection, session)) as connect_session, \
                    patch.object(backend_main, "collect_inventory", return_value=inventory) as collect:
                code, result = self.run_cli("--config", str(config), "--profile", "qa-profile", "--region", REGION)

        self.assertEqual(code, 0)
        self.assertEqual(result["stage"], "E1")
        self.assertEqual(result["status"], "complete")
        connect_session.assert_called_once()
        settings = connect_session.call_args.args[0]
        self.assertEqual((settings.profile, settings.region), ("qa-profile", REGION))
        collect.assert_called_once()
        passed_session, passed_region, passed_config = collect.call_args.args
        self.assertIsInstance(passed_session, backend_main.DiagnosticSession)
        self.assertIs(passed_session._session, session)
        self.assertEqual(passed_session._account, "123456789012")
        self.assertEqual((passed_region, passed_config), (REGION, backend_main.CLIENT_CONFIG))

    def test_discover_stops_after_sts_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.yaml"
            config.write_text("aws:\n  profile: null\n  region: null\n")
            connection = {"status": "error", "region": REGION, "evidence": [],
                          "error": {"category": "access", "code": "AccessDenied"}}
            with patch.object(backend_main, "connect_session", return_value=(connection, None)), \
                    patch.object(backend_main, "collect_inventory") as collect:
                code, result = self.run_cli("--config", str(config), "--region", REGION)
        self.assertEqual(code, 1)
        self.assertEqual(result["stage"], "E1")
        self.assertEqual(result["status"], "unavailable")
        collect.assert_not_called()

    def test_discover_exit_codes_for_partial_and_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.yaml"
            config.write_text("aws:\n  profile: null\n  region: null\n")
            connection = {
                "status": "connected",
                "region": REGION,
                "identity": {"account_id": "123456789012", "arn": "arn:aws:iam::123456789012:user/test"},
                "evidence": [],
                "error": None,
            }
            for status, expected_code in (("partial", 1), ("unavailable", 1)):
                inventory = {"status": status, "evidence": [], **{
                    key: {"status": status, "items": []} for key in SECTIONS
                }}
                with self.subTest(status=status), \
                        patch.object(backend_main, "connect_session", return_value=(connection, offline_session())), \
                        patch.object(backend_main, "collect_inventory", return_value=inventory):
                    code, result = self.run_cli("--config", str(config), "--region", REGION)
                self.assertEqual(code, expected_code)
                self.assertEqual(result["status"], status)

    def test_discover_invalid_configuration_exits_two_without_sts(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.yaml"
            config.write_text("aws:\n  region: 'not a region'\n")
            with patch.object(backend_main, "connect_session") as connect_session, \
                    patch.object(backend_main, "collect_inventory") as collect:
                code, result = self.run_cli("--config", str(config))
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["category"], "configuration")
        connect_session.assert_not_called()
        collect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
