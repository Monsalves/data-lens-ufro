"""E6 gates scopes and executes the v6.1 controls against synthetic AWS metadata."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from botocore.exceptions import ClientError

import backend.main as main
from backend.assessment.aws_reader import Reader
from backend.assessment.engine import CATALOG, MEASUREMENTS, execute, scan_parameters, scan_scope, select_measurements
from backend.discovery.review import ReviewError
from test_topology import ACCOUNT, CALLER, CLASSIC, KB1, REGION, SOURCE, e4_report

BUCKET = "documents-fixture"
BUCKET_ARN = f"arn:aws:s3:::{BUCKET}"
KB_ARN = f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/{KB1}"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/fixture"
CONNECTION = {"status": "connected", "identity": {"account_id": ACCOUNT, "arn": CALLER}, "region": REGION,
              "evidence": [{"service": "sts", "operation": "get_caller_identity", "ok": True}]}


def e5_report(*, explicit=False):
    data = e4_report()
    links = [row["id"] for row in data["review"]["links"]]
    selection = {"knowledge_base_id": KB1, "confirmed_link_ids": links,
                 "selection": "explicit_knowledge_base" if explicit else "confirmed_links"}
    data.update(stage="E5", topology={
        "source_scan_id": data["scan_id"], "selected": [selection],
        "items": [{"knowledge_base_id": KB1, "knowledge_base": {"arn": KB_ARN, "type": "MANAGED"},
                   "evidence_indices": [0], "vector_store": {"type": "MANAGED", "status": "managed"},
                   "data_sources": {"items": [{"id": SOURCE, "type": "S3", "s3": {
                       "bucket_arn": BUCKET_ARN, "bucket_owner_account_id": None,
                       "inclusion_prefixes": ["docs/"], "exclusion_prefixes": [], "additional_filters": False,
                   }}]}}],
    })
    return data


class FixtureSession:
    region_name = REGION

    def __init__(self, *, denied=False, changed=False):
        self.calls = []
        self.denied = denied
        self.changed = changed

    def client(self, service, **kwargs):
        class Client:
            def __getattr__(_, operation):
                return lambda **params: self.answer(service, operation, params)
        return Client()

    def answer(self, service, operation, params):
        self.calls.append((service, operation, params))
        now = datetime.now(timezone.utc)
        prefix = "modified/" if self.changed else "docs/"
        if operation == "get_knowledge_base":
            return {"knowledgeBase": {"knowledgeBaseId": KB1, "knowledgeBaseArn": KB_ARN, "name": "Fixture",
                    "description": "DO_NOT_EXPORT_KB_DESCRIPTION", "roleArn": ROLE, "status": "ACTIVE",
                    "knowledgeBaseConfiguration": {"type": "MANAGED"}}}
        if operation == "get_data_source":
            return {"dataSource": {"knowledgeBaseId": KB1, "dataSourceId": SOURCE, "name": "Source", "status": "AVAILABLE",
                    "description": "DO_NOT_EXPORT_SOURCE_DESCRIPTION", "dataSourceConfiguration": {
                        "type": "S3", "s3Configuration": {"bucketArn": BUCKET_ARN, "inclusionPrefixes": [prefix]},
                    }}}
        if operation == "list_ingestion_jobs":
            return {"ingestionJobSummaries": [
                {"ingestionJobId": "JOB", "status": "COMPLETE", "startedAt": now, "updatedAt": now},
            ]}
        if operation == "list_knowledge_base_documents" and not self.denied:
            return {"documentDetails": [{"status": "INDEXED",
                    "identifier": {"s3": {"uri": f"s3://{BUCKET}/docs/PRIVATE_FILENAME.pdf"}}}]}
        if operation == "list_objects_v2":
            assert params["ExpectedBucketOwner"] == ACCOUNT
            return {"Contents": [{"Key": "docs/PRIVATE_FILENAME.pdf", "LastModified": now}]}
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "DO_NOT_EXPORT_AWS_ERROR"},
                           "ResponseMetadata": {"HTTPStatusCode": 403}}, operation)


class AssessmentTests(TestCase):
    def run_assessment(self, controls=None, *, model=None, opt_in=False, session=None, report=None):
        snapshot = report or e5_report()
        session = session or FixtureSession()
        selection = select_measurements(controls, None, opt_in)
        result = execute(snapshot, scan_scope(snapshot), selection, scan_parameters(model or {}, opt_in),
                         session, CONNECTION, main.CLIENT_CONFIG, {})
        return session, result["assessment"], result

    def test_frozen_catalog_and_optional_selection(self):
        self.assertEqual(CATALOG["version"], "6.1")
        self.assertEqual(len(CATALOG["controls"]), 17)
        self.assertEqual(len({row["pillar"] for row in CATALOG["controls"]}), 5)
        self.assertEqual(len(select_measurements(None, None, False)), 23)
        self.assertEqual(len(select_measurements(None, None, True)), 29)
        self.assertEqual(select_measurements(["CAL-04-M01"], ["calidad"], False), {"CAL-04-M01"})
        with self.assertRaises(ReviewError):
            select_measurements(["SEG-01-M02"], None, True)

    def test_cal04_checks_only_indexing_metadata_and_has_traceable_results(self):
        session, assessment, report = self.run_assessment(["CAL-04"], model={"indexing_target": 0.9})
        self.assertEqual({row["control_id"] for row in assessment["rows"]}, {"CAL-04"})
        self.assertEqual([row["status"] for row in assessment["rows"]], ["Cumple", "Cumple"])
        self.assertEqual({op for _, op, _ in session.calls}, {"get_knowledge_base", "get_data_source",
                         "list_objects_v2", "list_knowledge_base_documents"})
        evidence = [report["evidence"][index] for index in assessment["rows"][0]["evidence_indices"]]
        self.assertIn("list_objects_v2", [row["operation"] for row in evidence])
        self.assertNotIn("PRIVATE_FILENAME", json.dumps(report, default=main.json_metadata))

    def test_full_scope_exercises_each_measurement_without_optional_calls_by_default(self):
        for enabled, size in ((False, 23), (True, 29)):
            with self.subTest(opt_in=enabled):
                session, assessment, report = self.run_assessment(opt_in=enabled)
                self.assertEqual(len({row["measurement_id"] for row in assessment["rows"]}), size)
                self.assertEqual(set(assessment["selected_measurements"]), {row["measurement_id"] for row in assessment["rows"]})
                if not enabled:
                    blocked = {"logs", "backup", "macie2", "cloudwatch"}
                    self.assertFalse(any(svc in blocked for svc, _, _ in session.calls))
                self.assertFalse({"head_object", "get_object_tagging", "get_agent", "get_agent_version",
                                  "get_account_authorization_details"} & {operation for _, operation, _ in session.calls})
                self.assertNotIn("DO_NOT_EXPORT", json.dumps(report, default=main.json_metadata))
                route = next(row for row in assessment["rows"] if row["measurement_id"] == "VIS-03-M01")
                self.assertEqual(route["status"], "Por revisar")

    def test_access_denied_and_changed_prefix_are_not_compliance_results(self):
        _, denied, _ = self.run_assessment(["CAL-04"], session=FixtureSession(denied=True),
                                            model={"indexing_target": 0.9})
        self.assertEqual({row["status"] for row in denied["rows"]}, {"No medido"})
        session, changed, _ = self.run_assessment(["CAL-04"], session=FixtureSession(changed=True))
        self.assertEqual({row["status"] for row in changed["rows"]}, {"No medido"})
        self.assertEqual({op for _, op, _ in session.calls}, {"get_knowledge_base", "get_data_source"})

    def test_direct_kb_and_scope_mismatch_do_not_imply_agent_relation(self):
        snapshot = e5_report(explicit=True)
        _, report, _ = self.run_assessment(["VIS-03"], report=snapshot)
        self.assertEqual(report["rows"][0]["status"], "No aplica")
        self.assertIsNone(report["rows"][0]["link_id"])
        session = FixtureSession()
        other = {**CONNECTION, "identity": {**CONNECTION["identity"], "account_id": "999999999999"}}
        result = execute(snapshot, scan_scope(snapshot), {"VIS-03-M01"}, scan_parameters({}),
                         session, other, main.CLIENT_CONFIG, {})
        self.assertEqual(result["error"]["code"], "AssessmentScopeMismatch")
        self.assertFalse(session.calls)

    def test_cli_measurement_selects_and_serializes_aws_dates(self):
        with TemporaryDirectory() as tmp:
            topo = Path(tmp) / "scope.json"
            topo.write_text(json.dumps(e5_report()), encoding="utf-8")
            result = StringIO()
            with patch.object(main, "connect_session", return_value=(CONNECTION, FixtureSession())), redirect_stdout(result):
                code = main.main(["scan", str(topo), "--legacy", "--control", "VIS-05-M01"])
        self.assertEqual(code, 0)
        row, = json.loads(result.getvalue())["assessment"]["rows"]
        self.assertEqual(row["measurement_id"], "VIS-05-M01")
        self.assertIsInstance(row["raw_evidence"]["jobs"][0]["updated_at"], str)

    def test_reader_rejects_content_operations_and_base_opt_in_api(self):
        reader = Reader(FixtureSession(), main.CLIENT_CONFIG)
        for service, operation in [("s3", "get_object"), ("s3", "head_object"),
                                   (CLASSIC, "start_ingestion_job"), ("bedrock-agent-runtime", "invoke_agent")]:
            with self.assertRaises(ValueError):
                reader.call(service, operation)
        self.assertFalse(reader.session.calls)


class AnswerSession:
    """Synthetic AWS answers keyed by (service, operation); unknown calls are denied."""
    region_name = REGION

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def client(self, service, **kwargs):
        session = self

        class Client:
            def __getattr__(_, operation):
                def answer(**params):
                    session.calls.append((service, operation, params))
                    value = session.answers.get((service, operation))
                    if value is None:
                        raise ClientError({"Error": {"Code": "AccessDenied"}}, operation)
                    if isinstance(value, Exception):
                        raise value
                    return value
                return answer
        return Client()


class ObservationFixtures:
    KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/fixture"
    COLLECTION = f"arn:aws:aoss:{REGION}:{ACCOUNT}:collection/abc123"
    WRITER = f"arn:aws:iam::{ACCOUNT}:role/writer"

    def reader(self, answers=None):
        from backend.assessment.aws_reader import Reader as LocalReader
        session = AnswerSession(answers or {})
        reader = LocalReader(session, main.CLIENT_CONFIG)
        reader.account_id = ACCOUNT
        reader.partition = "aws"
        return session, reader

    def kb(self):
        return {"id": KB1, "arn": KB_ARN, "type": "VECTOR", "detail": {
            "roleArn": ROLE, "knowledgeBaseConfiguration": {"type": "VECTOR", "vectorKnowledgeBaseConfiguration": {
                "embeddingModelArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:inference-profile/us.amazon.titan-embed-text-v2:0",
                "embeddingModelConfiguration": {"bedrockEmbeddingModelConfiguration": {
                    "dimensions": 1024, "embeddingDataType": "FLOAT32"}},
            }}}}

    def source(self):
        return {"id": SOURCE, "bucket_arn": BUCKET_ARN, "prefixes": ["docs/"], "bucket_owner_account_id": "999999999999",
                "server_side_encryption_kms_key_arn": self.KEY, "data_deletion_policy": "RETAIN",
                "detail": {"vectorIngestionConfiguration": {"parsingConfiguration": {
                    "parsingStrategy": "BEDROCK_FOUNDATION_MODEL",
                    "bedrockFoundationModelConfiguration": {
                        "modelArn": "arn:aws:bedrock:us-west-2::foundation-model/anthropic.fixture"},
                }}}}

    @staticmethod
    def by_id(rows):
        return {row["observation_id"]: row for row in rows}


class ObservationTests(ObservationFixtures, TestCase):
    def test_observations_describe_cached_configuration_without_new_calls(self):
        from backend.assessment.observations import collect_observations
        policy = {"Version": "2012-10-17", "Statement": [
            {"Sid": "Partner", "Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::111122223333:root"},
             "Action": ["s3:PutObject"], "Resource": f"{BUCKET_ARN}/docs/*"},
            {"Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": f"{BUCKET_ARN}/*",
             "Condition": {"StringNotEquals": {"aws:SourceVpce": "vpce-1"}}},
        ]}
        trust = {"Statement": [{"Effect": "Allow", "Principal": {"Service": "bedrock.amazonaws.com"},
                                "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT}}}]}
        session, reader = self.reader({
            ("s3", "get_bucket_policy"): {"Policy": json.dumps(policy)},
            ("iam", "get_role"): {"Role": {"Arn": ROLE, "AssumeRolePolicyDocument": trust}},
        })
        reader.call("s3", "get_bucket_policy", region=REGION, Bucket=BUCKET)
        reader.call("iam", "get_role", region=REGION, RoleName="fixture")
        before = len(session.calls)
        rows = self.by_id(collect_observations(reader, self.kb(), self.source(), {"type": "MANAGED"}))
        self.assertEqual(len(session.calls), before)

        write = rows["OBS-SOURCE-WRITE-ACCESS"]
        self.assertTrue(write["available"])
        self.assertEqual(write["facts"]["allow_write_statement_count"], 1)
        grant, = write["facts"]["grants"]
        self.assertEqual(grant["principals"], ["AWS:arn:aws:iam::111122223333:root"])
        self.assertTrue(grant["covers_source_prefix"])
        self.assertEqual(write["facts"]["perimeter_condition_keys"], ["aws:sourcevpce"])
        self.assertEqual({p["id"] for p in write["aws_practices"]}, {"MP-032", "MP-035"})
        self.assertTrue(all(p["url"].startswith("https://") for p in write["aws_practices"]))
        self.assertTrue(write["evidence_refs"])

        self.assertTrue(rows["OBS-SOURCE-OWNER"]["facts"]["cross_account"])
        self.assertTrue(rows["OBS-INGESTION-KMS"]["facts"]["customer_key_declared"])
        self.assertEqual(rows["OBS-SOURCE-DELETION-POLICY"]["facts"]["data_deletion_policy"], "RETAIN")
        models = rows["OBS-PROCESSING-MODELS"]["facts"]
        self.assertTrue(models["uses_inference_profile"])
        self.assertEqual(models["embedding_dimensions"], 1024)
        self.assertEqual(models["model_arn_regions_outside_evaluated_region"], ["us-west-2"])
        self.assertEqual(next(m for m in models["models"] if m["role"] == "embedding")["profile_prefix"], "us")
        self.assertIn("Localidad", rows["OBS-PROCESSING-MODELS"]["sovereignty"])
        trust_facts = rows["OBS-KB-ROLE-TRUST"]["facts"]
        self.assertEqual(trust_facts["trusted_services"], ["bedrock.amazonaws.com"])
        self.assertTrue(trust_facts["has_source_account_condition"])
        self.assertNotIn("OBS-VECTOR-DATA-ACCESS", rows)

    def test_missing_or_failed_queries_are_reported_instead_of_inferred(self):
        from backend.assessment.observations import collect_observations
        session, reader = self.reader()
        reader.call("iam", "get_role", region=REGION, RoleName="fixture")
        rows = self.by_id(collect_observations(reader, self.kb(), self.source(), {"type": "MANAGED"}))
        self.assertEqual(len(session.calls), 1)
        self.assertFalse(rows["OBS-SOURCE-WRITE-ACCESS"]["available"])
        self.assertIn("no se ejecutó", rows["OBS-SOURCE-WRITE-ACCESS"]["reason"])
        self.assertFalse(rows["OBS-KB-ROLE-TRUST"]["available"])
        self.assertIn("AccessDenied", rows["OBS-KB-ROLE-TRUST"]["reason"])

    def test_vector_data_access_separates_index_writers_from_the_kb_role(self):
        from backend.assessment.observations import collect_observations
        from backend.assessment.vector_store import collect_vector
        data_policy = [{"Principal": [ROLE, self.WRITER], "Rules": [
            {"ResourceType": "index", "Resource": ["index/coll/idx"], "Permission": ["aoss:ReadDocument", "aoss:WriteDocument"]},
            {"ResourceType": "collection", "Resource": ["collection/other"], "Permission": ["aoss:CreateCollectionItems"]},
        ]}]
        session, reader = self.reader({
            ("opensearchserverless", "batch_get_collection"): {"collectionDetails": [{"name": "coll", "status": "ACTIVE"}]},
            ("opensearchserverless", "list_security_policies"): {"securityPolicySummaries": []},
            ("opensearchserverless", "list_access_policies"): {"accessPolicySummaries": [{"name": "data"}]},
            ("opensearchserverless", "get_access_policy"): {"accessPolicyDetail": {"policy": json.dumps(data_policy)}},
            ("opensearchserverless", "get_index"): {"indexSchema": {}},
        })
        kb = self.kb()
        kb["detail"]["storageConfiguration"] = {"type": "OPENSEARCH_SERVERLESS", "opensearchServerlessConfiguration": {
            "collectionArn": self.COLLECTION, "vectorIndexName": "idx"}}
        vector = collect_vector(reader, kb, {"_selected": {"SEG-03-M02"}})
        self.assertEqual(vector["data_policies"][0]["matched_permissions"], ["aoss:ReadDocument", "aoss:WriteDocument"])
        before = len(session.calls)
        rows = self.by_id(collect_observations(reader, kb, self.source(), vector))
        self.assertEqual(len(session.calls), before)
        facts = rows["OBS-VECTOR-DATA-ACCESS"]["facts"]
        self.assertEqual(facts["principal_count"], 2)
        self.assertEqual(facts["writers_other_than_kb_role"], 1)
        self.assertTrue(next(p for p in facts["principals"] if p["principal"] == ROLE)["knowledge_base_role"])

    def test_full_scan_reports_linked_observations_with_evidence(self):
        session, assessment, report = AssessmentTests().run_assessment()
        rows = {row["observation_id"]: row for row in assessment["observations"]}
        self.assertTrue({"OBS-INGESTION-KMS", "OBS-PROCESSING-MODELS", "OBS-SOURCE-DELETION-POLICY",
                         "OBS-SOURCE-OWNER", "OBS-SOURCE-WRITE-ACCESS", "OBS-KB-ROLE-TRUST"} <= rows.keys())
        for row in assessment["observations"]:
            self.assertEqual(row["knowledge_base_id"], KB1)
            self.assertTrue(row["aws_practices"])
            self.assertTrue(all(0 <= index < len(report["evidence"]) for index in row["evidence_indices"]))
        self.assertNotIn("DO_NOT_EXPORT", json.dumps(report, default=main.json_metadata))
        _, partial, _ = AssessmentTests().run_assessment(["CAL-04"])
        write = next(row for row in partial["observations"] if row["observation_id"] == "OBS-SOURCE-WRITE-ACCESS")
        self.assertFalse(write["available"])


class EvidenceExtensionTests(ObservationFixtures, TestCase):
    TRAIL = f"arn:aws:cloudtrail:{REGION}:{ACCOUNT}:trail/main"

    def test_metadata_files_and_tag_keys_come_from_cached_listings(self):
        from backend.assessment.observations import collect_observations
        session, reader = self.reader({
            ("s3", "list_objects_v2"): {"Contents": [{"Key": "docs/a.pdf"}, {"Key": "docs/a.pdf.metadata.json"},
                                                     {"Key": "docs/b.pdf"}, {"Key": "docs/c.pdf.metadata.json"}]},
            ("s3", "get_bucket_tagging"): {"TagSet": [{"Key": "owner", "Value": "TAG_VALUE_SECRET"},
                                                      {"Key": "residency", "Value": "TAG_VALUE_SECRET"}]},
            ("bedrock-agent", "list_tags_for_resource"): {"tags": {"env": "TAG_VALUE_SECRET"}},
        })
        reader.call("s3", "list_objects_v2", Bucket=BUCKET, Prefix="docs/")
        reader.call("s3", "get_bucket_tagging", Bucket=BUCKET)
        reader.call("bedrock-agent", "list_tags_for_resource", resourceArn=KB_ARN)
        before = len(session.calls)
        rows = self.by_id(collect_observations(reader, self.kb(), self.source(), {"type": "MANAGED"}))
        self.assertEqual(len(session.calls), before)
        files = rows["OBS-DOCUMENT-METADATA-FILES"]["facts"]
        self.assertEqual((files["pdf_count"], files["pdf_with_metadata_file"], files["orphan_metadata_files"]), (2, 1, 1))
        self.assertEqual(files["metadata_file_percent"], 50.0)
        tags = {row["resource_type"]: row for row in rows["OBS-RESOURCE-TAG-KEYS"]["facts"]["resources"]}
        self.assertEqual(tags["s3-bucket"]["tag_keys"][0], "owner")
        self.assertEqual(len(tags["s3-bucket"]["tag_keys"]), 2)
        self.assertTrue(tags["s3-bucket"]["tag_keys"][1].startswith("tag-"))
        self.assertEqual(len(tags["knowledge-base"]["tag_keys"]), 1)
        self.assertTrue(tags["knowledge-base"]["tag_keys"][0].startswith("tag-"))
        serialized = json.dumps(rows)
        self.assertNotIn("TAG_VALUE_SECRET", serialized)
        self.assertNotIn("residency", serialized)
        self.assertNotIn('"env"', serialized)
        self.assertNotIn("OBS-SECURITY-HUB-FINDINGS", rows)

    def test_vector_data_events_follow_cached_trail_selectors(self):
        from backend.assessment.observations import collect_observations
        selectors = {"AdvancedEventSelectors": [{"FieldSelectors": [
            {"Field": "eventCategory", "Equals": ["Data"]},
            {"Field": "resources.type", "Equals": ["AWS::AOSS::Collection"]},
            {"Field": "resources.ARN", "StartsWith": [self.COLLECTION]},
        ]}]}
        session, reader = self.reader({
            ("cloudtrail", "describe_trails"): {"trailList": [{"TrailARN": self.TRAIL, "HomeRegion": REGION}]},
            ("cloudtrail", "get_event_selectors"): selectors,
            ("cloudtrail", "get_trail_status"): {"IsLogging": True},
        })
        reader.call("cloudtrail", "describe_trails", region=REGION, includeShadowTrails=True)
        reader.call("cloudtrail", "get_trail_status", region=REGION, Name=self.TRAIL)
        reader.call("cloudtrail", "get_event_selectors", region=REGION, TrailName=self.TRAIL)
        vector = {"type": "OPENSEARCH_SERVERLESS", "arn": self.COLLECTION, "region": REGION, "data_policies": []}
        rows = self.by_id(collect_observations(reader, self.kb(), self.source(), vector))
        events = rows["OBS-VECTOR-DATA-EVENTS"]["facts"]
        self.assertTrue(events["configured_on_active_trail"])
        self.assertEqual(events["trails_with_vector_data_events"][0]["resource_types"], ["AWS::AOSS::Collection"])

    def test_wildcard_statements_detail_for_seg04(self):
        from backend.assessment.account_rules import _wildcard_statements
        rows = _wildcard_statements([
            ("inline:kb", {"Effect": "Allow", "Action": ["s3:*", "s3:GetObject"], "Resource": "*"}),
            ("inline:kb", {"Effect": "Allow", "Action": "bedrock:Retrieve", "Resource": KB_ARN}),
            ("arn:aws:iam::aws:policy/Fixture", {"Effect": "Allow", "NotAction": "iam:*", "Resource": KB_ARN,
                                                 "Condition": {"Bool": {"aws:SecureTransport": "true"}}}),
        ])
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["wildcard_actions"], rows[0]["wildcard_resources"]), (["s3:*"], ["*"]))
        self.assertTrue(rows[1]["not_action"] and rows[1]["has_condition"])

    def test_full_scope_reads_malware_protection(self):
        from backend.assessment.observations import collect_observations
        plan = {"Arn": "arn:aws:guardduty:us-east-1:123456789012:malware-protection-plan/p1", "Status": "ACTIVE",
                "ProtectedResource": {"S3Bucket": {"BucketName": BUCKET, "ObjectPrefixes": ["docs/"]}},
                "Actions": {"Tagging": {"Status": "ENABLED"}}}
        session, reader = self.reader({
            ("guardduty", "list_malware_protection_plans"): {"MalwareProtectionPlans": [{"MalwareProtectionPlanId": "p1"}]},
            ("guardduty", "get_malware_protection_plan"): plan,
        })
        rows = self.by_id(collect_observations(reader, self.kb(), self.source(), {"type": "MANAGED"}, full_scope=True))
        malware = rows["OBS-MALWARE-PROTECTION"]["facts"]
        self.assertTrue(malware["source_bucket_protected"])
        self.assertTrue(malware["source_bucket_plans"][0]["covers_source_prefixes"])

    def test_full_scan_calls_new_services_only_without_filters(self):
        session, _, _ = AssessmentTests().run_assessment()
        services = {svc for svc, _, _ in session.calls}
        self.assertIn("guardduty", services)
        self.assertNotIn("securityhub", services)
        session, _, _ = AssessmentTests().run_assessment(["SEG-01"])
        self.assertFalse({"securityhub", "guardduty"} & {svc for svc, _, _ in session.calls})


class RetrievalAccessTests(ObservationFixtures, TestCase):
    CONSUMER = "arn:aws:iam::222233334444:role/consumer"

    def managed_kb(self):
        kb = self.kb()
        kb["type"] = "MANAGED"
        return kb

    def test_resource_policy_lists_external_accounts_and_identity_conditions(self):
        from backend.assessment.observations import collect_observations
        policy = {"Statement": [
            {"Effect": "Allow", "Principal": {"AWS": self.CONSUMER},
             "Action": ["bedrock:Retrieve", "bedrock:GetDocumentContent"], "Resource": KB_ARN},
            {"Effect": "Deny", "Principal": {"AWS": "*"}, "Action": ["bedrock:Retrieve"], "Resource": KB_ARN,
             "Condition": {"StringNotEquals": {"aws:IdentityStoreArn": "arn:aws:identitystore::1:identitystore/d-1"}}},
        ]}
        _, reader = self.reader({("bedrock-agent", "get_resource_policy"): {"policy": json.dumps(policy)}})
        rows = self.by_id(collect_observations(reader, self.managed_kb(), None, {"type": "MANAGED"}, full_scope=True))
        facts = rows["OBS-KB-RESOURCE-POLICY"]["facts"]
        self.assertTrue(facts["policy_present"])
        self.assertEqual(facts["external_accounts"], ["222233334444"])
        self.assertEqual(facts["identity_source_conditions"], ["aws:identitystorearn"])
        self.assertEqual({p["id"] for p in rows["OBS-KB-RESOURCE-POLICY"]["aws_practices"]}, {"MP-031", "MP-028"})

    def test_resource_policy_absence_and_vector_kb(self):
        from backend.assessment.observations import collect_observations
        missing = ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "GetResourcePolicy")
        _, reader = self.reader({("bedrock-agent", "get_resource_policy"): missing})
        rows = self.by_id(collect_observations(reader, self.managed_kb(), None, {"type": "MANAGED"}, full_scope=True))
        self.assertFalse(rows["OBS-KB-RESOURCE-POLICY"]["facts"]["policy_present"])
        session, reader = self.reader()
        rows = self.by_id(collect_observations(reader, self.kb(), None, {"type": "MANAGED"}, full_scope=True))
        self.assertFalse(rows["OBS-KB-RESOURCE-POLICY"]["facts"]["resource_policy_supported"])
        self.assertNotIn("get_resource_policy", [op for _, op, _ in session.calls])

    def test_full_scope_excludes_retired_observations_even_with_opt_in(self):
        from backend.assessment.observations import collect_observations

        session, reader = self.reader()
        reader.opt_in = True
        rows = self.by_id(collect_observations(reader, self.managed_kb(), None, {"type": "MANAGED"}, full_scope=True))
        self.assertFalse({"OBS-SECURITY-HUB-FINDINGS", "OBS-KB-RETRIEVE-IDENTITIES"} & rows.keys())
        self.assertFalse(any(service == "securityhub" or operation == "get_account_authorization_details"
                             for service, operation, _ in session.calls))

    def test_managed_processing_parses_file_size_limit_and_legacy_requires_aws_partition(self):
        from backend.assessment.engine import _safe_managed_processing
        parsed = _safe_managed_processing({"dataSourceConfiguration": {"managedKnowledgeBaseConnectorConfiguration": {
            "connectorParameters": {"filterConfiguration": {"maxFileSizeInMegaBytes": "12.5"}},
        }}})
        self.assertEqual(parsed["max_file_size_mb"], 12.5)
        self.assertFalse(parsed["managed_filters_unresolved"])

        unresolved = _safe_managed_processing({"dataSourceConfiguration": {"managedKnowledgeBaseConnectorConfiguration": {
            "connectorParameters": {"filterConfiguration": {"maxFileSizeInMegaBytes": "0"}},
        }}})
        self.assertTrue(unresolved["managed_file_size_limit_unresolved"])
        self.assertTrue(unresolved["managed_filters_unresolved"])

        snapshot = e5_report()
        snapshot["identity"]["arn"] = f"arn:aws-cn:iam::{ACCOUNT}:user/test"
        conn = {**CONNECTION, "identity": {**CONNECTION["identity"], "arn": f"arn:aws-cn:iam::{ACCOUNT}:user/test"}}
        session = FixtureSession()
        result = execute(snapshot, scan_scope(snapshot), {"VIS-03-M01"}, scan_parameters({}),
                         session, conn, main.CLIENT_CONFIG, {})
        self.assertEqual(result["error"]["code"], "AssessmentScopeMismatch")
        self.assertFalse(session.calls)

    def test_s3_vectors_observation_uses_cached_vector_bucket_arn(self):
        from backend.assessment.observations import collect_observations
        from backend.assessment.vector_store import collect_vector
        bucket_arn = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/vec-bkt"
        index_arn = f"{bucket_arn}/index/vec-idx"
        policy = {"Statement": [{"Effect": "Allow", "Principal": {"AWS": ROLE},
                                 "Action": ["s3vectors:PutVectors"], "Resource": f"{bucket_arn}/*"}]}
        session, reader = self.reader({
            ("s3vectors", "get_index"): {"index": {"indexName": "vec-idx", "dimension": 1024, "dataType": "float32"}},
            ("s3vectors", "get_vector_bucket"): {"vectorBucket": {"vectorBucketArn": bucket_arn}},
            ("s3vectors", "get_vector_bucket_policy"): {"policy": json.dumps(policy)},
        })
        kb = self.kb()
        kb["detail"]["storageConfiguration"] = {"type": "S3_VECTORS", "s3VectorsConfiguration": {"indexArn": index_arn}}
        vector = collect_vector(reader, kb, {"_selected": {"SEG-03-M02"}})
        vector["bucket_policy"] = None
        before = len(session.calls)
        rows = self.by_id(collect_observations(reader, kb, self.source(), vector))
        self.assertEqual(len(session.calls), before)
        access = rows["OBS-VECTOR-DATA-ACCESS"]
        self.assertTrue(access["available"])
        self.assertEqual(access["facts"]["allow_write_statement_count"], 1)
        policy_calls = [params for _, op, params in session.calls if op == "get_vector_bucket_policy"]
        self.assertEqual(policy_calls, [{"vectorBucketArn": bucket_arn}])
