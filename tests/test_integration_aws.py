"""Integration adapter tests with a simulated AWS session."""

from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from botocore.exceptions import ClientError

from backend.infrastructure.integration_aws import OperationError, Operations
from test_assessment import CONNECTION, FixtureSession
from test_topology import ACCOUNT, CALLER, KB1, KB2, REGION, e4_report


class IntegrationSession(FixtureSession):
    def __init__(self, *, account=ACCOUNT, arn=CALLER, region=REGION, error=None):
        super().__init__()
        self.account, self.arn, self.region_name, self.error = account, arn, region, error

    def get_available_partitions(self):
        return ["aws"]

    def get_available_regions(self, service, partition_name):
        return [self.region_name]

    def answer(self, service, operation, params):
        if operation == "get_caller_identity":
            self.calls.append((service, operation, params))
            return {"Account": self.account, "Arn": self.arn}
        if self.error:
            self.calls.append((service, operation, params))
            raise ClientError({"Error": {"Code": self.error, "Message": "PRIVATE_AWS_MESSAGE"}}, operation)
        if operation == "get_knowledge_base":
            kb_id = params["knowledgeBaseId"]
            self.calls.append((service, operation, params))
            return {"knowledgeBase": {
                "knowledgeBaseId": kb_id,
                "knowledgeBaseArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{kb_id}",
                "name": kb_id, "status": "ACTIVE", "knowledgeBaseConfiguration": {"type": "MANAGED"},
            }}
        if operation == "list_data_sources":
            self.calls.append((service, operation, params))
            return {"dataSourceSummaries": []}
        if operation == "list_knowledge_bases":
            self.calls.append((service, operation, params))
            return {"knowledgeBaseSummaries": [{"knowledgeBaseId": KB1, "name": KB1, "status": "ACTIVE"}]}
        return super().answer(service, operation, params)


class IntegrationAwsTests(TestCase):
    def setUp(self):
        self.operations = Operations()

    def test_local_profiles_use_sdk_config_without_resolving_credentials(self):
        with TemporaryDirectory() as directory:
            config = Path(directory) / "config"
            credentials = Path(directory) / "credentials"
            config.write_text("[profile sso-qa]\nsso_session=qa\nregion=us-east-1\n"
                              "[sso-session qa]\nsso_start_url=https://qa.invalid/start\n", encoding="utf-8")
            credentials.write_text("[default]\naws_access_key_id=QA_ONLY\naws_secret_access_key=QA_ONLY\n"
                                   "[temporary]\naws_session_token=QA_ONLY\n", encoding="utf-8")
            with patch.dict(environ, {
                "AWS_CONFIG_FILE": str(config), "AWS_SHARED_CREDENTIALS_FILE": str(credentials),
                "AWS_PROFILE": "other", "AWS_EC2_METADATA_DISABLED": "true",
            }, clear=True), patch('backend.main.create_session') as factory:
                self.assertEqual(self.operations.local_profiles(), ["default", "sso-qa", "temporary"])
                factory.assert_not_called()

    def test_discovery_preserves_partial_results_and_uses_explicit_profile(self):
        session = IntegrationSession()
        with patch('backend.main.create_session', return_value=session) as connect:
            result = self.operations.discover("fixture", REGION, CONNECTION)
        settings, = connect.call_args.args
        self.assertEqual((settings.profile, settings.region, settings.credential_source), ("fixture", REGION, "profile"))
        self.assertEqual(result["stage"], "E3")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["knowledge_bases"]["items"][0]["id"], KB1)
        self.assertNotIn("DO_NOT_EXPORT_AWS_ERROR", str(result))

    def test_discovery_rejects_account_region_and_partition_changes_before_inventory(self):
        for session, region in (
            (IntegrationSession(account="999999999999", arn=CALLER.replace(ACCOUNT, "999999999999")), REGION),
            (IntegrationSession(region="us-west-2"), "us-west-2"),
            (IntegrationSession(arn=CALLER.replace("arn:aws:", "arn:aws-cn:")), REGION),
        ):
            with self.subTest(arn=session.arn, region=region), patch('backend.main.create_session', return_value=session):
                with self.assertRaises(OperationError) as error:
                    self.operations.discover("fixture", region, CONNECTION)
                self.assertEqual(error.exception.code, "AwsScopeMismatch")
                self.assertEqual([operation for _, operation, _ in session.calls], ["get_caller_identity"])

    def test_expired_token_stops_discovery_without_disclosing_aws_message(self):
        session = IntegrationSession(error="ExpiredToken")
        with patch('backend.main.create_session', return_value=session), self.assertRaises(OperationError) as error:
            self.operations.discover("fixture", REGION, CONNECTION)
        self.assertEqual(error.exception.status, 401)
        self.assertNotIn("PRIVATE_AWS_MESSAGE", str(error.exception))
        self.assertEqual(len(session.calls), 2)

    def test_invalid_or_rejected_selections_do_not_connect(self):
        snapshot = e4_report()
        link_id = snapshot["review"]["links"][0]["id"]
        reviewed = self.operations.review(snapshot, [{"action": "reject", "link_id": link_id, "reason": "Fixture"}])
        with patch('backend.main.create_session') as connect:
            for bases, links in (([], []), (["BAD"], []), ([], [link_id])):
                with self.subTest(bases=bases, links=links), self.assertRaises(OperationError) as error:
                    self.operations.resolve(reviewed, "fixture", REGION, CONNECTION, bases, links)
                self.assertEqual(error.exception.code, "InvalidSelection")
        connect.assert_not_called()

    def test_evaluation_preserves_mixed_rag_and_standalone_cases(self):
        snapshot = e4_report()
        link_id = snapshot["review"]["links"][0]["id"]
        session = IntegrationSession()
        progress = []
        with patch('backend.main.create_session', return_value=session):
            topology = self.operations.resolve(snapshot, "fixture", REGION, CONNECTION, [KB2], [link_id])
            report = self.operations.evaluate(topology, "fixture", REGION, CONNECTION, [KB2], [link_id], 30, False, progress.append)
        self.assertEqual(topology["status"], "complete")
        selection = {item["knowledge_base_id"]: item for item in topology["topology"]["selected"]}
        self.assertEqual(selection[KB1]["confirmed_link_ids"], [link_id])
        self.assertEqual(selection[KB2]["confirmed_link_ids"], [])
        self.assertEqual(progress, ["identity", "evaluation"])
        self.assertEqual(len(report["measurements"]), 18)
        self.assertEqual(report["scan_status"], "partial")
        resources = {row["resource_id"]: row for row in report["resources"]}
        cases = {resources[key]["type"]: resources[key] for key in report["scope"]["selected_cases"]}
        self.assertEqual(cases["knowledge_base"]["name"], KB2)
        self.assertIn("agent_endpoint", cases)
        links = [row for row in report["relationships"] if row["relation_type"] == "references_knowledge_base"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["certainty"], "configured")
        self.assertEqual(resources[links[0]["to_resource_id"]]["name"], KB1)
        self.assertNotIn("DO_NOT_EXPORT_AWS_ERROR", str(report))

    def test_t11_decoy_values_never_leak_into_cache_evidence_storage_export_logs_or_prompt(self):
        import json
        import logging
        from backend.assessment.aws_reader import Reader
        from backend.assessment.e6_sanitize import sanitize_report
        from backend.storage.integration_storage import MemoryStore
        from backend.recommendations.mcp_e6_adapter import prepare_e6_input
        from test_e6_evidence import fixture_scan

        decoys = {
            "kb_desc": "DECOY_KB_FREE_TEXT_DESCRIPTION",
            "ds_desc": "DECOY_DS_FREE_TEXT_DESCRIPTION",
            "parse_prompt": "DECOY_PARSING_PROMPT_INSTRUCTIONS",
            "transform_secret": "DECOY_CUSTOM_TRANSFORM_LAMBDA_SECRET",
            "pattern_secret": "DECOY_INCLUSION_REGEX_SECRET",
            "job_failure": "DECOY_INGESTION_FAILURE_FREE_TEXT",
            "doc_key": "DECOY_CONFIDENTIAL_CLIENT_DOSSIER.pdf",
            "doc_reason": "DECOY_DOCUMENT_STATUS_REASON",
            "doc_token": "DECOY_DOC_NEXT_TOKEN",
            "s3_key": "DECOY_SECRET_S3_OBJECT_KEY.pdf",
            "s3_owner": "DECOY_S3_OWNER_DISPLAY_NAME",
            "s3_token": "DECOY_S3_CONTINUATION_TOKEN",
            "tag_val": "DECOY_SENSITIVE_TAG_VALUE",
            "tag_key": "DECOY_PRIVATE_TAG_KEY_NAME",
            "policy_sid": "DECOY_POLICY_SID_NAME",
            "policy_cond": "DECOY_POLICY_CONDITION_SECRET",
            "aws_key": "AKIAIOSFODNN7EXAMPLE",
            "macie_id": "DECOY_RAW_MACIE_FINDING_ID",
            "macie_title": "DECOY_MACIE_FINDING_TITLE",
            "macie_custom": "DECOY_CUSTOM_IDENTIFIER_NAME",
            "vec_key": "DECOY_VECTOR_KEY_NAME",
            "vec_token": "DECOY_VECTOR_NEXT_TOKEN",
            "kms_ctx": "DECOY_KMS_ENCRYPTION_CONTEXT",
            "gd_msg": "DECOY_GUARDDUTY_STATUS_MESSAGE",
            "trail_err": "DECOY_CLOUDTRAIL_DELIVERY_ERROR",
            "aws_err": "DECOY_RAW_AWS_ERROR_MESSAGE",
            "param_secret": "DECOY_PARAM_SECRET_VALUE",
        }

        class DecoySession:
            region_name = REGION

            def client(self, service, **kwargs):
                class _Client:
                    def __getattr__(self, op):
                        def _call(**params):
                            route = (service, op)
                            if route == ("bedrock-agent", "get_knowledge_base"):
                                return {"knowledgeBase": {
                                    "knowledgeBaseId": KB1, "name": "kb", "status": "ACTIVE",
                                    "description": decoys["kb_desc"],
                                    "secretPrompt": decoys["parse_prompt"],
                                }}
                            if route == ("bedrock-agent", "get_data_source"):
                                return {"dataSource": {
                                    "dataSourceId": "DS1", "knowledgeBaseId": KB1, "name": "ds", "status": "AVAILABLE",
                                    "description": decoys["ds_desc"],
                                    "dataSourceConfiguration": {
                                        "type": "S3",
                                        "managedKnowledgeBaseConnectorConfiguration": {
                                            "connectorParameters": {
                                                "filterConfiguration": {"inclusionPatterns": [decoys["pattern_secret"]]},
                                            }
                                        },
                                    },
                                    "vectorIngestionConfiguration": {
                                        "parsingConfiguration": {
                                            "parsingStrategy": "BEDROCK_FOUNDATION_MODEL",
                                            "bedrockFoundationModelConfiguration": {
                                                "modelArn": "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-3-sonnet",
                                                "parsingModality": "MULTIMODAL",
                                                "parsingPrompt": {"parsingPromptText": decoys["parse_prompt"]},
                                            },
                                        },
                                        "customTransformationConfiguration": {
                                            "transformations": [{"transformationFunction": {"lambdaConfiguration": {"lambdaArn": decoys["transform_secret"]}}}],
                                            "intermediateStorage": {"s3Location": {"uri": f"s3://b/{decoys['transform_secret']}"}},
                                        },
                                    },
                                }}
                            if route == ("bedrock-agent", "list_ingestion_jobs"):
                                return {"ingestionJobSummaries": [{
                                    "ingestionJobId": "J1", "dataSourceId": "DS1", "knowledgeBaseId": KB1,
                                    "status": "FAILED", "failureReasons": [decoys["job_failure"]],
                                }]}
                            if route == ("bedrock-agent", "list_knowledge_base_documents"):
                                return {
                                    "documentDetails": [{
                                        "knowledgeBaseId": KB1, "dataSourceId": "DS1", "status": "INDEXED",
                                        "statusReason": decoys["doc_reason"],
                                        "identifier": {"s3": {"uri": f"s3://bucket-a/private/{decoys['doc_key']}"}},
                                    }],
                                    "nextToken": decoys["doc_token"],
                                }
                            if route == ("s3", "list_objects_v2"):
                                return {
                                    "Contents": [{
                                        "Key": f"private/{decoys['s3_key']}", "Size": 42,
                                        "Owner": {"DisplayName": decoys["s3_owner"]},
                                    }],
                                    "NextContinuationToken": decoys["s3_token"],
                                    "IsTruncated": True,
                                }
                            if route == ("s3", "get_bucket_tagging"):
                                return {"TagSet": [
                                    {"Key": "Owner", "Value": decoys["tag_val"]},
                                    {"Key": decoys["tag_key"], "Value": decoys["tag_val"]},
                                ]}
                            if route == ("s3", "get_bucket_policy"):
                                return {"Policy": json.dumps({
                                    "Version": "2012-10-17",
                                    "Statement": [{
                                        "Sid": decoys["policy_sid"],
                                        "Effect": "Deny",
                                        "Principal": "*",
                                        "Action": "s3:*",
                                        "Resource": "arn:aws:s3:::bucket-a/*",
                                        "Condition": {
                                            "StringEquals": {
                                                "aws:RequestTag/secret": decoys["policy_cond"],
                                                "aws:PrincipalTag/key": decoys["aws_key"],
                                            }
                                        },
                                    }],
                                })}
                            if route == ("macie2", "list_findings"):
                                return {"findingIds": [decoys["macie_id"]]}
                            if route == ("macie2", "get_findings"):
                                return {"findings": [{
                                    "id": decoys["macie_id"],
                                    "title": decoys["macie_title"],
                                    "description": decoys["macie_title"],
                                    "category": "CLASSIFICATION",
                                    "type": "SensitiveData:S3Object/Personal",
                                    "severity": {"description": "High"},
                                    "resourcesAffected": {
                                        "s3Bucket": {"name": "bucket-a"},
                                        "s3Object": {"key": f"private/{decoys['s3_key']}", "versionId": "v1-secret"},
                                    },
                                    "classificationDetails": {"result": {
                                        "sensitiveData": [{"detections": [{"type": "EMAIL_ADDRESS", "count": 2}]}],
                                        "customDataIdentifiers": {"detections": [{"name": decoys["macie_custom"], "count": 1}]},
                                    }},
                                }]}
                            if route == ("s3vectors", "list_vectors"):
                                return {
                                    "vectors": [{"key": decoys["vec_key"], "data": {"float32": [0.1]}, "metadata": {"x": decoys["tag_val"]}}],
                                    "nextToken": decoys["vec_token"],
                                }
                            if route == ("kms", "list_grants"):
                                return {"Grants": [{
                                    "GrantId": "g1", "GranteePrincipal": f"arn:aws:iam::{ACCOUNT}:role/r",
                                    "Operations": ["Decrypt"],
                                    "Constraints": {"EncryptionContextEquals": {"secret": decoys["kms_ctx"]}},
                                }]}
                            if route == ("guardduty", "get_malware_protection_plan"):
                                return {
                                    "Arn": f"arn:aws:guardduty:{REGION}:{ACCOUNT}:malware-protection-plan/p1",
                                    "Status": "ACTIVE",
                                    "StatusReasons": [{"Code": decoys["gd_msg"], "Message": decoys["gd_msg"]}],
                                }
                            if route == ("cloudtrail", "get_trail_status"):
                                return {"IsLogging": True, "LatestDeliveryError": decoys["trail_err"]}
                            if route == ("s3", "get_bucket_acl"):
                                raise ClientError({"Error": {"Code": "AccessDenied", "Message": decoys["aws_err"]}}, op)
                            raise AssertionError(f"Unexpected call: {route}")
                        return _call
                return _Client()

        records = []

        class _Capture(logging.Handler):
            def emit(self, record):
                records.append(self.format(record))

        handler = _Capture()
        root_logger = logging.getLogger()
        root_logger.addHandler(handler)
        try:
            reader = Reader(DecoySession(), None)
            reader.opt_in = True
            # Prohibited operations remain rejected locally even with opt_in=True.
            for svc, op in (
                ("s3", "head_object"), ("s3", "get_object_tagging"),
                ("iam", "get_account_authorization_details"), ("securityhub", "get_findings"),
                ("bedrock-agent", "get_agent"), ("bedrock-agent", "get_agent_version"),
            ):
                with self.assertRaises(ValueError):
                    reader.call(svc, op)

            reader.call("bedrock-agent", "get_knowledge_base", knowledgeBaseId=KB1)
            reader.call("bedrock-agent", "get_data_source", knowledgeBaseId=KB1, dataSourceId="DS1")
            reader.call("bedrock-agent", "list_ingestion_jobs", knowledgeBaseId=KB1, dataSourceId="DS1")
            reader.call("bedrock-agent", "list_knowledge_base_documents", knowledgeBaseId=KB1, dataSourceId="DS1")
            reader.call("s3", "list_objects_v2", Bucket="bucket-a", Prefix=f"secret_access_key={decoys['param_secret']}")
            reader.call("s3", "get_bucket_tagging", Bucket="bucket-a")
            reader.call("s3", "get_bucket_policy", Bucket="bucket-a")
            finding_ids = reader.call("macie2", "list_findings")["findingIds"]
            reader.call("macie2", "get_findings", findingIds=finding_ids)
            reader.call("s3vectors", "list_vectors", indexArn=f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/b/index/i",
                        maxResults=1, returnData=False, returnMetadata=False)
            reader.call("kms", "list_grants", KeyId="k1")
            reader.call("guardduty", "get_malware_protection_plan", MalwareProtectionPlanId="p1")
            reader.call("cloudtrail", "get_trail_status", Name="t1")
            reader.call("s3", "get_bucket_acl", Bucket="bucket-a")
        finally:
            root_logger.removeHandler(handler)

        cache_blob = json.dumps(list(reader._cache.values()), default=str)
        evidence_blob = json.dumps(reader.evidence, default=str)
        log_blob = "\n".join(records)
        for label, decoy in decoys.items():
            with self.subTest(surface="cache/evidence/logs", decoy=label):
                self.assertNotIn(decoy, cache_blob)
                self.assertNotIn(decoy, evidence_blob)
                self.assertNotIn(decoy, log_blob)

        # Also verify full E6 report -> MemoryStore persistence -> sanitize_report export -> recommendations prompt.
        report, _ = fixture_scan("MANAGED", private_name=True)
        store = MemoryStore()
        summary = {
            "id": report["scan_id"], "name": "T11", "account_id": report["scope"]["account_ref"],
            "region": REGION, "started_at": report["started_at"], "finished_at": report["finished_at"],
            "status": report["scan_status"],
        }
        payload = json.dumps({"name": "T11", "report": report, "review_events": [], "recommendations": []},
                             ensure_ascii=False).encode("utf-8")
        store.save_scan(summary, payload)
        persisted = store.get_scan(report["scope"]["account_ref"], report["scan_id"]).decode("utf-8")
        exported = json.dumps(sanitize_report(report), ensure_ascii=False)
        prompt = json.dumps(prepare_e6_input(report).payload, ensure_ascii=False)
        for private in ("PRIVATE_FILENAME.pdf", "DO_NOT_EXPORT_AWS_ERROR"):
            self.assertNotIn(private, persisted)
            self.assertNotIn(private, exported)
            self.assertNotIn(private, prompt)

    def test_t12_diagnostic_session_blocks_bedrock_runtime_and_recommend_requires_separate_identity(self):
        from backend.diagnostics.diagnostic_aws import DiagnosticOperationError, DiagnosticSession
        from backend.infrastructure.integration_aws import InferenceSettings

        diag = DiagnosticSession(IntegrationSession(), ACCOUNT, "aws")
        with self.assertRaises(DiagnosticOperationError):
            diag.client("bedrock-runtime", region_name=REGION)

        with patch('backend.main.create_session') as create:
            with self.assertRaises(OperationError) as disabled:
                self.operations.recommend(None, ACCOUNT, "model-1", "sys", "usr")
            self.assertEqual((disabled.exception.status, disabled.exception.code), (503, "RecommendationsDisabled"))
            create.assert_not_called()

        same_account = IntegrationSession(account=ACCOUNT, arn=CALLER, region=REGION)
        with patch('backend.main.create_session', return_value=same_account):
            with self.assertRaises(OperationError) as conflict:
                self.operations.recommend(InferenceSettings("inf-same", REGION), ACCOUNT, "model-1", "sys", "usr")
            self.assertEqual((conflict.exception.status, conflict.exception.code), (409, "InferenceAccountConflict"))
            self.assertEqual([op for _, op, _ in same_account.calls], ["get_caller_identity"])

        class _InferenceSession(IntegrationSession):
            def __init__(self):
                super().__init__(account="333333333333", arn="arn:aws:iam::333333333333:role/DataLensInference", region=REGION)

            def answer(self, service, operation, params):
                if (service, operation) == ("bedrock-runtime", "converse"):
                    self.calls.append((service, operation, params))
                    return {
                        "stopReason": "end_turn",
                        "usage": {"inputTokens": 12, "outputTokens": 5},
                        "output": {"message": {"role": "assistant", "content": [{"text": '{"recommendations":[]}'}]}},
                    }
                return super().answer(service, operation, params)

        inf_session = _InferenceSession()
        with patch('backend.main.create_session', return_value=inf_session) as create:
            text, usage = self.operations.recommend(InferenceSettings("inf-prod", REGION), ACCOUNT, "model-1", "sys", "usr")
        self.assertEqual(text, '{"recommendations":[]}')
        self.assertEqual(usage, {"input_tokens": 12, "output_tokens": 5})
        self.assertEqual(create.call_args.args[0].profile, "inf-prod")
        self.assertEqual([op for _, op, _ in inf_session.calls], ["get_caller_identity", "converse"])
