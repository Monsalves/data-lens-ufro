"""B1/T01. Verify the diagnostic guard without AWS credentials or SDK calls."""

import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

from botocore import xform_name
from botocore.session import get_session

from backend.diagnostics.diagnostic_aws import DiagnosticOperationError, DiagnosticScopeError, DiagnosticSession, OPERATION_ACTIONS


ACCOUNT = "123456789012"
REGION = "us-east-1"
PACKAGE = Path(__file__).resolve().parents[1] / "docs" / "iam-v0.3-r1"


class DiagnosticPolicyTests(TestCase):
    def test_policy_matrix_and_sdk_operations_agree(self):
        policy = json.loads((PACKAGE / "DataLensReadOnlyPolicy-v0.3-r1.json").read_text())
        allowed = {action for row in policy["Statement"] if row["Effect"] == "Allow" for action in row["Action"]}
        denied_except = next(row["NotAction"] for row in policy["Statement"] if "NotAction" in row)
        matrix = set()
        for row in (PACKAGE / "DataLens-matriz-IAM-v0.3.md").read_text().splitlines():
            columns = [item.strip().strip("`") for item in row.split("|")]
            if len(columns) > 7 and columns[1].startswith("IAM-") and columns[7] == "Incluido":
                matrix.add((xform_name(columns[3]), columns[4]))
        self.assertEqual(len(OPERATION_ACTIONS), 98)
        self.assertEqual(len(allowed), 97)
        self.assertEqual(allowed, set(denied_except))
        self.assertEqual(matrix, {(method, action) for (_, method), action in OPERATION_ACTIONS.items()})
        self.assertEqual(allowed, set(OPERATION_ACTIONS.values()))
        models = {}
        session = get_session()
        for service, method in OPERATION_ACTIONS:
            if service not in models:
                models[service] = {xform_name(api) for api in session.get_service_model(service).operation_names}
            self.assertIn(method, models[service], service)


class DiagnosticSessionTests(TestCase):
    def setUp(self):
        self.session = Mock(region_name=REGION)
        self.diagnostic = DiagnosticSession(self.session, ACCOUNT)

    def test_excluded_services_and_operations_stop_before_sdk(self):
        for service in ("lambda", "bedrock-runtime", "bedrock-agent-runtime", "securityhub"):
            with self.subTest(service=service), self.assertRaises(DiagnosticOperationError):
                self.diagnostic.client(service)
        for service, operation in (
            ("bedrock-agent", "get_agent_version"), ("bedrock-agentcore-control", "get_harness"),
            ("bedrock-agentcore-control", "get_agent_runtime"), ("s3", "head_object"),
            ("s3", "get_object_tagging"), ("s3", "get_paginator"), ("s3", "put_object"),
            ("s3vectors", "get_vectors"), ("iam", "get_account_authorization_details"),
            ("kms", "decrypt"), ("sts", "assume_role"), ("logs", "get_log_events"),
        ):
            with self.subTest(service=service, operation=operation), self.assertRaises(DiagnosticOperationError):
                getattr(self.diagnostic.client(service), operation)()
        self.session.client.assert_not_called()

    def test_s3_uses_sts_owner_and_does_not_request_per_object_owners(self):
        client = self.diagnostic.client("s3")
        with self.assertRaises(DiagnosticScopeError):
            client.head_bucket(Bucket="external", ExpectedBucketOwner="111111111111")
        with self.assertRaises(DiagnosticOperationError):
            client.list_objects_v2(Bucket="fixture", FetchOwner=True)
        self.session.client.assert_not_called()
        client.list_objects_v2(Bucket="fixture", Prefix="corpus/")
        self.session.client.return_value.list_objects_v2.assert_called_once_with(
            Bucket="fixture", Prefix="corpus/", ExpectedBucketOwner=ACCOUNT,
        )

    def test_vector_presence_scope_and_parameters(self):
        client = self.diagnostic.client("s3vectors", region_name=REGION)
        index = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/fixture/index/fixture"
        params = {"indexArn": index, "maxResults": 1, "returnData": False, "returnMetadata": False}
        for invalid in ({"returnData": True}, {"returnMetadata": True}, {"nextToken": "unused"}, {"maxResults": 2}):
            with self.subTest(invalid=invalid), self.assertRaises(DiagnosticOperationError):
                client.list_vectors(**(params | invalid))
        for foreign in (index.replace(ACCOUNT, "111111111111"), index.replace(REGION, "us-east-2"),
                        index.replace("arn:aws:", "arn:aws-cn:")):
            with self.subTest(foreign=foreign), self.assertRaises(DiagnosticScopeError):
                client.list_vectors(**(params | {"indexArn": foreign}))
        self.session.client.assert_not_called()
        client.list_vectors(**params)
        self.session.client.return_value.list_vectors.assert_called_once_with(**params)

    def test_iam_policy_account_and_s3control_account(self):
        iam = self.diagnostic.client("iam")
        with self.assertRaises(DiagnosticScopeError):
            iam.get_policy(PolicyArn="arn:aws:iam::111111111111:policy/External")
        with self.assertRaises(DiagnosticScopeError):
            self.diagnostic.client("s3control").get_public_access_block(AccountId="111111111111")
        self.session.client.assert_not_called()
        iam.get_policy(PolicyArn="arn:aws:iam::aws:policy/ExamplePolicy")
        self.session.client.return_value.get_policy.assert_called_once()

    def test_client_rejects_non_commercial_regions(self):
        for invalid in ("cn-north-1", "cn-northwest-1", "us-gov-west-1", "us-gov-east-1",
                        "us-iso-east-1", "eusc-de-east-1", "", "not-a-region"):
            with self.subTest(region_name=invalid), self.assertRaises(DiagnosticOperationError):
                self.diagnostic.client("s3", region_name=invalid)
        cn_diagnostic = DiagnosticSession(Mock(region_name="cn-north-1"), ACCOUNT)
        with self.assertRaises(DiagnosticOperationError):
            cn_diagnostic.client("s3")
        self.session.client.assert_not_called()
        for valid in ("us-west-2", "eu-west-1", "sa-east-1"):
            with self.subTest(region_name=valid):
                self.diagnostic.client("s3", region_name=valid).list_buckets if False else self.diagnostic.client("s3", region_name=valid)
                self.diagnostic.client("s3", region_name=valid).head_bucket(Bucket="fixture")
        self.assertEqual(self.session.client.call_count, 3)
