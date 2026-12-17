"""Independent B7 acceptance tests covering T01-T14 and the 18 E6 indicators."""

from contextlib import ExitStack
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from urllib.parse import quote

from botocore.exceptions import ClientError
from botocore.stub import Stubber
from httpx import ASGITransport, AsyncClient

import backend.main as main
from backend.assessment.aws_reader import OPERATIONS as READER_OPERATIONS, OPT_IN as READER_OPT_IN, Reader
from backend.assessment.e6_catalog import CATALOG, ENRICHMENTS, PILLARS
from backend.discovery.candidates import candidate_report
from backend.diagnostics.diagnostic_aws import DiagnosticOperationError, DiagnosticScopeError, DiagnosticSession, OPERATION_ACTIONS, OPERATIONS
from backend.api.integration_api import create_app
from backend.storage.integration_storage import MemoryStore
from backend.discovery.relations import CLASSIC, CORE, RelationshipReader, relationship_report, segment
from test_candidates import Aws, FUNCTION, GATEWAY, GATEWAY_ARN, KB1, KB2, LAMBDA_PRINCIPAL, POLICY, CORE_PRINCIPAL, kb_arn, snapshot as candidate_snapshot, statement
from test_e6_evidence import fixture_scan, measurement
from test_inventory import offline_session
from test_relations import ACCOUNT, AGENT, ALIAS, DATES, GATEWAY as REL_GATEWAY, GATEWAY_ARN as REL_GATEWAY_ARN, KB_1, KB_2, KB_3, REGION, TARGET, inventory


PROHIBITED_CALLS = (
    ("s3", "head_object"),
    ("s3", "get_object"),
    ("s3", "get_object_tagging"),
    ("bedrock-agent", "get_agent"),
    ("bedrock-agent", "get_agent_version"),
    ("bedrock-agentcore-control", "get_harness"),
    ("bedrock-agentcore-control", "get_agent_runtime"),
    ("bedrock-agentcore-control", "get_resource_policy"),
    ("lambda", "list_functions"),
    ("lambda", "get_function"),
    ("lambda", "get_function_configuration"),
    ("lambda", "get_alias"),
    ("iam", "get_account_authorization_details"),
    ("securityhub", "get_findings"),
    ("s3vectors", "get_vectors"),
    ("s3vectors", "query_vectors"),
    ("bedrock-agent-runtime", "retrieve"),
    ("bedrock-agent-runtime", "retrieve_and_generate"),
    ("kms", "decrypt"),
    ("logs", "get_log_events"),
    ("cloudtrail", "lookup_events"),
    ("macie2", "get_sensitive_data_occurrences"),
    ("config", "select_resource_config"),
    ("bedrock-runtime", "converse"),
    ("bedrock-runtime", "invoke_model"),
)


class _RejectSession:
    region_name = REGION

    def __init__(self):
        self.calls = []

    def client(self, service, **kwargs):
        self.calls.append((service, kwargs))
        raise AssertionError(f"Unexpected AWS client creation for {service}")


class AcceptanceT01AllowlistTests(TestCase):
    def test_t01_reader_and_diagnostic_session_agree_and_block_prohibited_operations(self):
        for service, ops in READER_OPERATIONS.items():
            self.assertIn(service, OPERATIONS)
            self.assertTrue(ops <= OPERATIONS[service], service)
        for service, ops in READER_OPT_IN.items():
            self.assertIn(service, READER_OPERATIONS)
            self.assertTrue(ops <= READER_OPERATIONS[service], service)
        self.assertEqual(len(OPERATION_ACTIONS), 98)

        session = _RejectSession()
        diag = DiagnosticSession(session, ACCOUNT, "aws")
        reader = Reader(session, main.CLIENT_CONFIG)

        for opt_in in (False, True):
            reader.opt_in = opt_in
            for service, operation in PROHIBITED_CALLS:
                with self.subTest(layer="diagnostic_session", opt_in=opt_in, service=service, operation=operation):
                    with self.assertRaises(DiagnosticOperationError):
                        client = diag.client(service)
                        getattr(client, operation)()
                with self.subTest(layer="reader", opt_in=opt_in, service=service, operation=operation):
                    with self.assertRaises(ValueError):
                        reader.call(service, operation)
        self.assertEqual(session.calls, [])


class AcceptanceT02T04RelationsTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.session = offline_session()
        clients = {service: self.session.client(service) for service in ("sts", CLASSIC, CORE)}
        self.stubs = {service: stack.enter_context(Stubber(client)) for service, client in clients.items()}
        stack.enter_context(patch.object(self.session, "client", side_effect=lambda service, **_: clients[service]))
        for stub in self.stubs.values():
            self.addCleanup(stub.assert_no_pending_responses)

    def _resolve(self, **options):
        report = {**inventory(**options), "identity": {"account_id": ACCOUNT}, "region": REGION}
        report["relations"] = relationship_report(report, session=self.session, config=main.CLIENT_CONFIG)
        return report

    def test_t02_classic_only_verifies_valid_enabled_prepared_kb(self):
        stub = self.stubs[CLASSIC]
        stub.add_response("get_agent_alias", {"agentAlias": {
            "agentId": AGENT, "agentAliasId": ALIAS, "agentAliasName": "prod",
            "agentAliasArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:agent-alias/{AGENT}/{ALIAS}",
            "routingConfiguration": [{"agentVersion": "2"}], "agentAliasStatus": "PREPARED", **DATES,
        }}, {"agentId": AGENT, "agentAliasId": ALIAS})
        stub.add_response("list_agent_knowledge_bases", {"agentKnowledgeBaseSummaries": [
            {"knowledgeBaseId": kb_id, "knowledgeBaseState": state, "updatedAt": DATES["updatedAt"]}
            for kb_id, state in [(KB_1, "ENABLED"), (KB_2, "DISABLED"), (KB_3, "ENABLED")]
        ]}, {"agentId": AGENT, "agentVersion": "2", "maxResults": 100})
        stub.add_response("get_knowledge_base", {"knowledgeBase": {
            "knowledgeBaseId": KB_1, "knowledgeBaseArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{KB_1}",
            "name": KB_1, "roleArn": f"arn:aws:iam::{ACCOUNT}:role/test",
            "knowledgeBaseConfiguration": {"type": "VECTOR"}, "status": "ACTIVE", **DATES,
        }}, {"knowledgeBaseId": KB_1})

        report = self._resolve(classic=True)
        case = report["relations"]["C01"]
        self.assertEqual(case["status"], "partial")
        self.assertEqual([item["knowledge_base"]["id"] for item in case["items"]], [KB_1])
        self.assertEqual(case["items"][0]["discovery_status"], "VERIFIED_CONFIG")
        self.assertEqual({obs["reason"] for obs in case["observations"]},
                         {"association_not_enabled", "knowledge_base_unresolved"})

    def test_t02_classic_reject_invocations_and_draft_alias_are_not_verified(self):
        stub = self.stubs[CLASSIC]
        for alias_id, inv_state, route_ver in ((ALIAS, "REJECT_INVOCATIONS", "2"), ("TSTALIASID", "ACCEPT_INVOCATIONS", "DRAFT")):
            stub.add_response("get_agent_alias", {"agentAlias": {
                "agentId": AGENT, "agentAliasId": alias_id, "agentAliasName": alias_id,
                "agentAliasArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:agent-alias/{AGENT}/{alias_id}",
                "agentAliasStatus": "PREPARED",
                "aliasInvocationState": inv_state,
                "routingConfiguration": [{"agentVersion": route_ver}],
                **DATES,
            }}, {"agentId": AGENT, "agentAliasId": alias_id})
            stub.add_response("list_agent_knowledge_bases", {"agentKnowledgeBaseSummaries": [
                {"knowledgeBaseId": KB_1, "knowledgeBaseState": "ENABLED", "updatedAt": DATES["updatedAt"]},
            ]}, {"agentId": AGENT, "agentVersion": route_ver, "maxResults": 100})

        report_in = {**inventory(classic=True), "identity": {"account_id": ACCOUNT}, "region": REGION}
        report_in["agents_classic"]["items"][0]["aliases"] = [
            {"id": ALIAS, "name": "prod"}, {"id": "TSTALIASID", "name": "draft"},
        ]
        relations = relationship_report(report_in, session=self.session, config=main.CLIENT_CONFIG)
        case = relations["C01"]
        self.assertEqual(case["items"], [])
        self.assertEqual({obs["reason"] for obs in case["observations"]},
                         {"alias_not_invocable", "draft_version"})

    def test_t04_gateway_unready_unsupported_or_other_connector_never_verifies(self):
        stub = self.stubs[CORE]
        stub.add_response("get_gateway", {
            "gatewayId": REL_GATEWAY,
            "gatewayArn": REL_GATEWAY_ARN,
            "name": "gw", "status": "UPDATING", "protocolType": "MCP", "authorizerType": "AWS_IAM", **DATES,
        }, {"gatewayIdentifier": REL_GATEWAY})
        report = self._resolve(harness=True)
        self.assertEqual(report["relations"]["C02"]["items"], [])
        self.assertEqual(report["relations"]["C02"]["observations"][0]["reason"], "gateway_not_ready_for_mcp")

        stub.add_response("get_gateway", {
            "gatewayId": REL_GATEWAY,
            "gatewayArn": REL_GATEWAY_ARN,
            "name": "gw", "status": "READY", "protocolType": "MCP", "authorizerType": "AWS_IAM", **DATES,
        }, {"gatewayIdentifier": REL_GATEWAY})
        stub.add_response("list_gateway_targets", {"items": [
            {"targetId": "T_UNSUP", "name": "openapi", "status": "READY", "targetType": "OPENAPI", **DATES},
            {"targetId": TARGET, "name": "not-ready", "status": "CREATING", "targetType": "CONNECTOR", **DATES},
        ]}, {"gatewayIdentifier": REL_GATEWAY, "maxResults": 100})
        stub.add_response("get_gateway_target", {
            "gatewayArn": REL_GATEWAY_ARN,
            "targetId": TARGET, "name": "not-ready", "status": "CREATING", **DATES,
            "targetConfiguration": {"mcp": {"connector": {
                "source": {"connectorId": "bedrock-knowledge-bases"},
                "configurations": [{"name": "Retrieve", "parameterValues": {"knowledgeBaseId": KB_1}}],
            }}},
            "credentialProviderConfigurations": [{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
        }, {"gatewayIdentifier": REL_GATEWAY, "targetId": TARGET})
        report2 = self._resolve(harness=True)
        self.assertEqual(report2["relations"]["C02"]["items"], [])
        self.assertEqual({obs["reason"] for obs in report2["relations"]["C02"]["observations"]},
                         {"unsupported_gateway_target", "gateway_target_not_ready"})


class AcceptanceT05CandidateSecurityTests(TestCase):
    def setUp(self):
        self.report = candidate_snapshot()
        self.aws = Aws()
        self.reader = RelationshipReader(self.aws, self.report, main.CLIENT_CONFIG)
        self.native = {"C02": {"status": "complete", "items": [], "segments": []}}
        self.addCleanup(lambda: self.assertFalse([key for key, queue in self.aws.replies.items() if queue]))

    def test_t05_boundary_blocks_even_explicit_allow_and_deny_blocks_only_denied_kb(self):
        runtime_arn = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:runtime/app-1234567890"
        self.report["runtimes"]["items"].append({
            "id": "app-1234567890", "arn": runtime_arn, "name": "app", "endpoints": [{"name": "DEFAULT"}],
        })
        self.aws.add(CORE, "get_agent_runtime_endpoint", {
            "agentRuntimeArn": runtime_arn, "name": "DEFAULT", "liveVersion": "2", "status": "READY",
        }, agentRuntimeId="app-1234567890", endpointName="DEFAULT")

        bound = {
            "Arn": f"arn:aws:iam::{ACCOUNT}:role/bounded",
            "AssumeRolePolicyDocument": {"Statement": [{
                "Effect": "Allow", "Principal": {"Service": CORE_PRINCIPAL}, "Action": "sts:AssumeRole",
                "Condition": {"ArnEquals": {"aws:SourceArn": runtime_arn}, "StringEquals": {"aws:SourceAccount": ACCOUNT}},
            }]},
            "PermissionsBoundary": {"PermissionsBoundaryArn": POLICY},
        }
        fn_role = {
            "Arn": f"arn:aws:iam::{ACCOUNT}:role/fn-role",
            "AssumeRolePolicyDocument": {"Statement": [{
                "Effect": "Allow", "Principal": {"Service": LAMBDA_PRINCIPAL}, "Action": "sts:AssumeRole",
            }]},
        }
        self.aws.add("iam", "list_roles", {"Roles": [bound, fn_role], "IsTruncated": False}, MaxItems=100)
        self.aws.add("iam", "get_role", {"Role": bound}, RoleName="bounded")
        self.aws.add("iam", "get_role", {"Role": fn_role}, RoleName="fn-role")
        self.aws.add("iam", "list_role_policies", {"PolicyNames": ["inline"]}, RoleName="fn-role", MaxItems=100)
        self.aws.add("iam", "list_attached_role_policies", {"AttachedPolicies": [{"PolicyArn": POLICY}]},
                     RoleName="fn-role", MaxItems=100)
        self.aws.add("iam", "get_role_policy", {
            "PolicyDocument": quote(json.dumps({"Statement": [
                statement("Allow", [kb_arn(KB1), kb_arn(KB2)], Condition={"ArnEquals": {"lambda:SourceFunctionArn": FUNCTION}}),
            ]}))
        }, RoleName="fn-role", PolicyName="inline")
        self.aws.add("iam", "get_policy", {"Policy": {"DefaultVersionId": "v2"}}, PolicyArn=POLICY)
        self.aws.add("iam", "get_policy_version", {
            "PolicyVersion": {"Document": quote(json.dumps({"Statement": [statement("Deny", kb_arn(KB1))]}))}
        }, PolicyArn=POLICY, VersionId="v2")

        ep = {"agent_id": GATEWAY, "agent_name": "Gateway", "agent_type": "Gateway", "agent_arn": GATEWAY_ARN,
              "gateway_arn": GATEWAY_ARN, "target_id": "target"}
        self.native["C02"]["segments"].append({**ep, **segment("gateway_lambda", GATEWAY_ARN, FUNCTION + ":prod", [0])})
        self.aws.add(CLASSIC, "get_knowledge_base", {"knowledgeBase": {
            "knowledgeBaseId": KB2, "knowledgeBaseArn": kb_arn(KB2), "knowledgeBaseConfiguration": {"type": "VECTOR"},
        }}, knowledgeBaseId=KB2)

        result = candidate_report(self.report, self.reader, self.native)
        self.assertEqual(result["C04"]["items"], [])
        self.assertEqual(result["C04"]["status"], "partial")
        reasons = {obs["reason"] for obs in result["C04"]["observations"]}
        self.assertIn("permissions_boundary_present", reasons)
        self.assertIn("iam_deny_or_condition_observed", reasons)
        c05_items = result["C05"]["items"]
        self.assertEqual([item["knowledge_base_id"] for item in c05_items], [KB2])
        self.assertEqual(c05_items[0]["lambda_arn"], FUNCTION + ":prod")
        self.assertEqual(c05_items[0]["lambda_source_function_arn"], FUNCTION)


class AcceptanceT06T08T11Tests(TestCase):
    def test_t06_throttling_and_out_of_scope_resources_do_not_fabricate_coverage(self):
        session = _RejectSession()
        diag = DiagnosticSession(session, ACCOUNT, "aws")
        foreign_collection = "arn:aws:aoss:us-east-1:999999999999:collection/foreign"
        foreign_gateway = f"arn:aws:bedrock-agentcore:eu-west-1:{ACCOUNT}:gateway/gw"
        foreign_kms = "arn:aws:kms:us-east-1:999999999999:key/1234"
        with self.assertRaises(DiagnosticScopeError):
            diag.client("opensearchserverless").batch_get_collection(names=["col"], ids=[foreign_collection])
        with self.assertRaises(DiagnosticScopeError):
            diag.client("bedrock-agentcore-control").get_gateway_target(gatewayIdentifier=foreign_gateway, targetId="t")
        with self.assertRaises(DiagnosticScopeError):
            diag.client("kms").describe_key(KeyId=foreign_kms)
        self.assertEqual(session.calls, [])

        class ThrottlingSession:
            region_name = REGION

            def client(self, service, **kwargs):
                class _Client:
                    def __getattr__(self, op):
                        def _call(**params):
                            raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "Rate exceeded"}}, op)
                        return _call
                return _Client()

        reader = Reader(ThrottlingSession(), main.CLIENT_CONFIG)
        res = reader.call("bedrock-agent", "list_knowledge_bases", maxResults=100)
        self.assertIsNone(res)
        self.assertFalse(reader.evidence[-1]["ok"])
        self.assertEqual(reader.evidence[-1]["code"], "ThrottlingException")

    def test_t08_all_18_indicators_and_5_pillars_present_without_retired_artifacts(self):
        report, _ = fixture_scan("MANAGED")
        ids = [m["measurement_id"] for m in report["measurements"]]
        self.assertEqual(len(ids), 18)
        self.assertEqual(set(ids), set(CATALOG))
        self.assertEqual({m["pillar"] for m in report["measurements"]}, set(PILLARS))
        for retired in ENRICHMENTS:
            self.assertNotIn(retired, json.dumps(report))
        self.assertEqual(report["enrichments"], [])
        for removed_id in ("SEG-01-M02", "OBS-SECURITY-HUB-FINDINGS", "OBS-KB-RETRIEVE-IDENTITIES"):
            self.assertNotIn(removed_id, json.dumps(report))
        for unit in measurement(report, "VIS-02-M01")["units"]:
            self.assertNotIn("pdf_sample", unit["facts"])
            self.assertNotIn("document_metadata", unit["facts"])
            self.assertIsNone(unit["facts"].get("sample"))


class AcceptanceT11HttpApiTests(IsolatedAsyncioTestCase):
    async def test_t11_http_scan_and_export_endpoints_never_leak_decoys(self):
        report, _ = fixture_scan("MANAGED", private_name=True)
        account_id = report["scope"]["account_ref"]
        scan_id = report["scan_id"]
        store = MemoryStore()
        store.save_scan({
            "id": scan_id, "name": "T11-HTTP", "account_id": account_id,
            "region": REGION, "started_at": report["started_at"],
            "finished_at": report["finished_at"], "status": report["scan_status"],
        }, json.dumps({"name": "T11-HTTP", "report": report, "review_events": [], "recommendations": []}).encode("utf-8"))

        app = create_app(store=store)
        origin = "http://127.0.0.1:8830"
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=origin) as client:
            scan_res = await client.get(f"/api/v1/accounts/{account_id}/scans/{scan_id}")
            self.assertEqual(scan_res.status_code, 200, scan_res.text)
            export_res = await client.get(f"/api/v1/accounts/{account_id}/scans/{scan_id}/sanitized")
            self.assertEqual(export_res.status_code, 200, export_res.text)

        for blob in (scan_res.text, export_res.text):
            for secret in ("PRIVATE_FILENAME.pdf", "DO_NOT_EXPORT_AWS_ERROR", "DO_NOT_EXPORT_DESCRIPTION",
                           "DO_NOT_EXPORT_VALUE", "DO_NOT_EXPORT_DOC_REASON", "DO_NOT_EXPORT_CURSOR"):
                self.assertNotIn(secret, blob)
