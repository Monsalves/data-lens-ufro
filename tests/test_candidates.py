"""E3 tests with controlled AWS control-plane responses."""
from collections import defaultdict, deque
import json
from unittest import TestCase
from urllib.parse import quote

from botocore.exceptions import ClientError

from backend.discovery.candidates import candidate_report
from backend.main import CLIENT_CONFIG, discovery_report
from backend.discovery.relations import CLASSIC, CORE, RelationshipReader, segment
from backend.discovery.iam_candidates import CORE_PRINCIPAL, LAMBDA_PRINCIPAL


REGION = "us-east-1"
ACCOUNT = "123456789012"
CORE_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/test"
POLICY = f"arn:aws:iam::{ACCOUNT}:policy/retrieval"
GATEWAY = "test-gateway-1234567890"
GATEWAY_ARN = f"{CORE_ARN}:gateway/{GATEWAY}"
GATEWAY_URL = "https://example.invalid/mcp"
FUNCTION = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:search"
KB1, KB2, KB3 = "KB00000001", "KB00000002", "KB00000003"


def kb_arn(kb_id):
    return f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{kb_id}"


def statement(effect, resource, **extras):
    return {"Effect": effect, "Action": "bedrock:Retrieve", "Resource": resource, **extras}


class Aws:
    def __init__(self):
        self.replies = defaultdict(deque)

    def add(self, service, operation, reply, **params):
        self.replies[service, operation].append((params, reply))

    def client(self, service, **kwargs):
        class Client:
            def __getattr__(_, operation):
                def call(**actual):
                    queue = self.replies[service, operation]
                    if not queue:
                        raise AssertionError(f"Unexpected call to {service}.{operation}")
                    expected, reply = queue.popleft()
                    if actual != expected:
                        raise AssertionError(f"{operation}: expected {expected}, got {actual}")
                    if isinstance(reply, Exception):
                        raise reply
                    return reply
                return call
        return Client()


def snapshot():
    def section(items):
        return {"status": "complete", "items": items}
    return {"identity": {"account_id": ACCOUNT}, "status": "complete", "region": REGION, "evidence": [],
            "runtimes": section([]), "harnesses": section([]), "agents_classic": section([]),
            "knowledge_bases": section([{"id": kb_id} for kb_id in (KB1, KB2, KB3)])}


class CandidateTests(TestCase):
    def setUp(self):
        self.report = snapshot()
        self.aws = Aws()
        self.reader = RelationshipReader(self.aws, self.report, CLIENT_CONFIG)
        self.native = {"C02": {"status": "complete", "items": [], "segments": []}}
        self.addCleanup(lambda: self.assertFalse([key for key, queue in self.aws.replies.items() if queue]))

    def resolve(self):
        return candidate_report(self.report, self.reader, self.native)

    def agent(self, family):
        resource_id = "app-1234567890"
        arn = f"{CORE_ARN}:{family.lower()}/{resource_id}"
        self.report["runtimes" if family == "Runtime" else "harnesses"]["items"].append({
            "id": resource_id, "arn": arn, "name": "app", "endpoints": [{"name": "DEFAULT"}]})
        if family == "Runtime":
            self.aws.add(CORE, "get_agent_runtime_endpoint", {
                "agentRuntimeArn": arn, "name": "DEFAULT", "liveVersion": "2", "status": "READY",
                "description": "DO_NOT_KEEP"}, agentRuntimeId=resource_id, endpointName="DEFAULT")
        else:
            self.aws.add(CORE, "get_harness_endpoint", {"endpoint": {
                "harnessId": resource_id, "endpointName": "DEFAULT", "liveVersion": "2", "status": "READY"}},
                harnessId=resource_id, endpointName="DEFAULT")
        return arn

    def role(self, name, origin=None, principal=CORE_PRINCIPAL, **changes):
        row = {"Effect": "Allow", "Principal": {"Service": principal}, "Action": "sts:AssumeRole"}
        if origin:
            row["Condition"] = {"ArnEquals": {"aws:SourceArn": origin}, "StringEquals": {"aws:SourceAccount": ACCOUNT}}
        return {"Arn": ROLE.rsplit("/", 1)[0] + "/" + name, "AssumeRolePolicyDocument": {"Statement": [row]}, **changes}

    def listing(self, *roles, paginate=False):
        if paginate:
            self.aws.add("iam", "list_roles", {"Roles": [], "IsTruncated": True, "Marker": "DO_NOT_KEEP"}, MaxItems=100)
        self.aws.add("iam", "list_roles", {"Roles": list(roles), "IsTruncated": False},
                     MaxItems=100, **({"Marker": "DO_NOT_KEEP"} if paginate else {}))

    def policy(self, role, statements, *, attached=False):
        name = role["Arn"].rsplit("/", 1)[1]
        self.aws.add("iam", "get_role", {"Role": role}, RoleName=name)
        if role.get("PermissionsBoundary"):
            return
        self.aws.add("iam", "list_role_policies", {"PolicyNames": [] if attached else ["inline"]}, RoleName=name, MaxItems=100)
        self.aws.add("iam", "list_attached_role_policies", {"AttachedPolicies": [{"PolicyArn": POLICY}] if attached else []},
                     RoleName=name, MaxItems=100)
        doc = quote(json.dumps({"Statement": statements}))
        if attached:
            self.aws.add("iam", "get_policy", {"Policy": {"DefaultVersionId": "v2"}}, PolicyArn=POLICY)
            self.aws.add("iam", "get_policy_version", {"PolicyVersion": {"Document": doc}}, PolicyArn=POLICY, VersionId="v2")
        else:
            self.aws.add("iam", "get_role_policy", {"PolicyDocument": doc}, RoleName=name, PolicyName="inline")

    def kb(self, kb_id):
        self.aws.add(CLASSIC, "get_knowledge_base", {"knowledgeBase": {
            "knowledgeBaseId": kb_id, "knowledgeBaseArn": kb_arn(kb_id), "knowledgeBaseConfiguration": {"type": "VECTOR"},
            "description": "DO_NOT_KEEP"}}, knowledgeBaseId=kb_id)

    def test_runtime_and_harness_exact_trust_multi_kb_and_iam_pagination(self):
        runtime, harness = self.agent("Runtime"), self.agent("Harness")
        first, second = self.role("one", runtime), self.role("two", harness)
        self.listing(first, second, paginate=True)
        self.policy(first, [statement("Allow", [kb_arn(KB1), kb_arn(KB2)])], attached=True)
        self.policy(second, [statement("Allow", kb_arn(KB1))])
        self.kb(KB1)
        self.kb(KB2)
        rows = self.resolve()["C04"]["items"]
        self.assertEqual({(r["agent_type"], r["knowledge_base_id"]) for r in rows},
                         {("Runtime", KB1), ("Runtime", KB2), ("Harness", KB1)})
        self.assertTrue(all(r["discovery_status"] == "SUGGESTED" and "role_arn" not in r for r in rows))
        self.assertTrue(all(len(r["segments"]) == 2 and all(s["evidence_indices"] for s in r["segments"]) for r in rows))
        self.assertNotIn("DO_NOT_KEEP", str((self.reader.cache, self.report)))

    def test_shared_generic_unknown_conditions_wildcards_and_deny_are_unresolved(self):
        runtime, harness = self.agent("Runtime"), self.agent("Harness")
        generic = self.role("generic")
        exact = self.role("exact", runtime)
        shared = self.role("shared", runtime)
        shared["AssumeRolePolicyDocument"]["Statement"] += self.role("another", harness)["AssumeRolePolicyDocument"]["Statement"]
        rag_wildcard = self.role("rag-wildcard", harness)
        self.listing(shared, generic, exact, rag_wildcard)
        self.policy(generic, [statement("Allow", kb_arn(KB1))])
        self.policy(exact, [
            statement("Allow", kb_arn("*")), statement("Allow", kb_arn(KB1)),
            statement("Deny", "*", Action="bedrock:*"),
            statement("Allow", kb_arn(KB2), Condition={"StringEqualsIfExists": {"CUSTOM": "DO_NOT_KEEP"}}),
            statement("Allow", kb_arn(KB3), NotAction="other"), statement("Allow", kb_arn(KB3), NotResource="*"),
        ])
        self.policy(rag_wildcard, [statement("Allow", "*", Action="bedrock:RetrieveAndGenerate")])
        self.assertEqual(self.resolve()["C04"]["items"], [])
        self.assertNotIn("DO_NOT_KEEP", str(self.reader.cache))

    def test_gateway_and_lambda_paths_keep_each_segment_and_qualifier(self):
        runtime = self.agent("Runtime")
        one, two = self.role("one", runtime), self.role("two", principal=LAMBDA_PRINCIPAL)
        self.listing(one, two)
        self.policy(one, [statement("Allow", GATEWAY_ARN, Action="bedrock-agentcore:InvokeGateway"),
                          statement("Allow", FUNCTION + ":prod", Action="lambda:InvokeFunction")])
        self.policy(two, [statement("Allow", kb_arn(KB1), Condition={"ArnEquals": {"lambda:SourceFunctionArn": FUNCTION}})])
        ep = {"agent_id": GATEWAY, "agent_name": "Gateway", "agent_type": "Gateway", "agent_arn": GATEWAY_ARN,
              "gateway_arn": GATEWAY_ARN, "target_id": "target"}
        self.native["C02"]["segments"].append({**ep, **segment("gateway_lambda", GATEWAY_ARN, FUNCTION + ":prod", [0])})
        self.native["C02"]["items"].append({**ep, "knowledge_base": {"arn": kb_arn(KB2)},
            "segments": [segment("gateway_kb", GATEWAY_ARN, kb_arn(KB2), [0])]})
        self.kb(KB1)
        self.kb(KB2)
        report = self.resolve()
        native, = report["C03"]["items"]
        self.assertEqual([s["discovery_status"] for s in native["segments"]], ["SUGGESTED","SUGGESTED","VERIFIED_CONFIG"])
        rows = report["C05"]["items"]
        self.assertEqual({len(r["segments"]) for r in rows}, {3,4,5})
        self.assertTrue(all(r["lambda_arn"] == FUNCTION + ":prod" and r["lambda_source_function_arn"] == FUNCTION for r in rows))
        self.assertTrue(all("lambda_version" not in r for r in rows))

    def test_generic_role_with_exact_runtime_condition_excludes_harness(self):
        runtime, harness = self.agent("Runtime"), self.agent("Harness")
        role = self.role("generic")
        self.listing(role)
        self.policy(role, [statement("Allow", kb_arn(KB1), Condition={"ArnEquals":{"aws:AgentCoreRuntimeSourceArn": runtime}}),
                           statement("Allow", kb_arn(KB2), Condition={"ArnEquals":{"aws:AgentCoreRuntimeSourceArn": harness}})])
        self.kb(KB1)
        row, = self.resolve()["C04"]["items"]
        self.assertEqual(row["agent_arn"], runtime)

    def test_boundary_and_lambda_without_condition_preserve_observation(self):
        runtime = self.agent("Runtime")
        bound = self.role("limited", runtime, PermissionsBoundary={"PermissionsBoundaryArn": POLICY})
        generic = self.role("function", principal=LAMBDA_PRINCIPAL)
        self.listing(bound, generic)
        self.policy(bound, [])
        self.policy(generic, [statement("Allow", kb_arn(KB1))])
        ep = {"agent_id": GATEWAY, "agent_name": "Gateway", "agent_type": "Gateway", "agent_arn": GATEWAY_ARN,
              "gateway_arn": GATEWAY_ARN, "target_id": "target"}
        self.native["C02"]["segments"].append({**ep, **segment("gateway_lambda", GATEWAY_ARN, FUNCTION, [])})
        result = self.resolve()
        self.assertEqual(result["C04"]["status"], "partial")
        self.assertEqual(result["C05"]["items"], [])
        self.assertEqual(result["C05"]["observations"][0]["reason"], "lambda_without_specific_kb_evidence")

    def test_denied_listing_and_token_expiration_preserve_partial_coverage(self):
        self.agent("Runtime")
        self.aws.add("iam","list_roles", {"Roles": [], "IsTruncated":True,"Marker":"cursor"}, MaxItems=100)
        self.aws.add("iam","list_roles", ClientError({"Error":{"Code":"ExpiredToken"}}, "ListRoles"), MaxItems=100, Marker="cursor")
        report = self.resolve()
        self.assertEqual(report["C04"]["status"], "partial")
        self.assertEqual(self.report["evidence"][-1]["category"], "expired")
        self.assertEqual(report["C04"]["items"], [])
